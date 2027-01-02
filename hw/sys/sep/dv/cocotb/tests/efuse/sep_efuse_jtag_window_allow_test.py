# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""At TEST_DEV, JTAG reaches the three eFuse windows and the shim window; no JTAG write
outside the page and the shim window lands on the shim register.

``sep_efuse_jtag_axil_el2_cpu_mux_test`` senses PROD, where the JTAG port
may reach the MMR token block and must be refused (SLVERR) on
the shadow map and on ``EFUSE_PROGRAM_CTRL``. This leaf senses TEST_DEV,
which is not a restricted lifecycle state, and reads a register of each of the
three windows: OKAY here and a refusal there is the per-window gate
(CHK-JTAG-WINDOW-ALLOW).

A JTAG read and a JTAG write of the first word and the first 8-byte-aligned word past
the registers of each window, and of the last two words of the page, answer as the SEP map states for that word
(CHK-JTAG-PAGE-UNBACKED; ``hw/sys/sep/regs/gen/adoc/memory_map.adoc``, row SEP eFuse
Wrapper Address Map; ``hw/sys/sep/doc/otp_fuse_controller.adoc:158-160``: JTAG and AXI
reach the same internal space).

A JTAG read and a JTAG write of ``EFUSE_BANK_INIT_TIME``, the shim window, answer OKAY
(CHK-JTAG-SHIM-ALLOW), the positive control of the restricted-state deny in
``sep_efuse_jtag_access_rand_test``, and the JTAG read-back after the write returns the
written value (CTRL-JTAG-SHIM-WRITE), so a JTAG write that reaches the shim register
shows at the read-back. The first JTAG read, before any write to the shim, returns the
RDL reset value (CHK-JTAG-SHIM-ALLOW-DATA;
``hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl:18``, placed in the SEP map by
``hw/sys/sep/doc/memory_map.adoc:164-170``). The leaf writes the RDL reset value back.

Only the ``EFUSE_SHIM_SIZE`` bytes of the shim window reach the shim
(``hw/sys/sep/doc/memory_map.adoc:164-168``; ``hw/ip/efuse/doc/interface.adoc:56-59``:
the wrapper merges JTAG accesses to the shim window). JTAG writes of the complement of
the shim register value to the page words above and to addresses outside the page and
the shim window leave the JTAG read-back of ``EFUSE_BANK_INIT_TIME`` unchanged
(CHK-JTAG-OUTSIDE-NO-SHIM). The shim decodes address bits [2:0], so a write that reached
it at an 8-byte-aligned one of these addresses would land on that register. The first
word above the shim window is not 8-byte aligned and the shim has no register there, so
only the response and the read data below show a window that is too wide.
Each JTAG read outside the page and the shim window answers SLVERR with read data
``0xBADCAB1E`` and each JTAG write there answers SLVERR (CHK-JTAG-OUTSIDE-RESP;
``hw/sys/sep/doc/otp_fuse_controller.adoc:46-50``: the wrapper answers any other JTAG
access with SLVERR and ``0xBADCAB1E``).

Window-switch pairs: the leaf issues pipelined JTAG read pairs whose two reads sit in
different windows: interface control then shadow map, shadow map then interface control,
and shadow map then token block. The pair kinds are shuffled; the round count per kind, the
interface register, the shadow word and the token word and its value come from the seed.

  * CTRL-REGSEL-PAIR: for every pair, the AR handshakes on the JTAG port are the pair's two
    addresses in order, the second at most ``_REGSEL_MAX_GAP`` clocks after the first, so
    both reads are in flight together. Per pair kind, the observed AR handshakes number two
    per pair and at least ``_REGSEL_MIN_ROUNDS`` pairs.
  * CTRL-REGSEL-SHADOW-REACH: the shadow-map response tap (``efuse_shadow_apb_pready_o``)
    rises inside the pairs of each kind exactly once per pair (each pair has one shadow-map
    read), so every shadow-map read reached the shadow map.
  * INFO-REGSEL-TIMING: per pair, the clocks of the two AR handshakes, of the two R
    handshakes and of the tap rise. No frontdoor signal shows that the two APB transfers
    are back to back; the FSM coverage of the controller's window select is that evidence.
  * CTRL-REGSEL-TOKEN-WRITE and CTRL-REGSEL-IFACE-WRITE: every JTAG write that stages a value
    for the pairs (the eight token words, the two timeout registers) and every restore write
    of a timeout register answers OKAY.
  * CHK-REGSEL-READ: every read of every pair returns OKAY and its stated value: an interface
    register the value the leaf wrote to it, a drawn cycle count with the enable bit 0
    (``sw = rw``, ``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:161-193``), a token word the value
    the leaf wrote to it (``sw = rw``, ``hw/ip/efuse/regs/efuse_mmr.rdl:11-18``), and a shadow
    word the sensed image word (``hw/sys/sep/doc/otp_fuse_controller.adoc:77-79``). The
    shadow draw takes only non-zero words whose value no other staged, token or timeout word
    holds. Each token word differs from 0, from ``0xBADCAB1E``, from every staged word and from
    every other token word. Each timeout value differs, under the register mask, from all of
    these, from the other timeout value and from the RDL reset. So a read that returns the
    value of another of these registers fails the compare.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge
from env.sep_decode_resp import expected_unbacked, sep_map_row
from env.sep_fabric_common import RESP_SLVERR
from env.sep_lcc_golden import LC_TEST_DEV
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import RESP_OKAY, OcahAxiPipelineOp
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, sym

_EFUSE_SHADOW_BASE = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REG_MAP_BASE_ADDR")
_EFUSE_IFACE_PROGRAM = sym("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_CTRL_REG_ADDR")
_EFUSE_MMR_MATCH = sym("SEP_EFUSE_WRAP_EFUSE_MMR_RMA_SIP_TOKEN_MATCH_REG_ADDR")
_WINDOW_ROWS = tuple(
    sep_map_row(sym(f"SEP_EFUSE_WRAP_{w}_REG_MAP_BASE_ADDR"))
    for w in ("EFUSE_INTERFACE_CTRL", "EFUSE_MMR", "SEP_EFUSE_MAP")
)
_PAGE_LO = _WINDOW_ROWS[0].base
_PAGE_HI = _WINDOW_ROWS[-1].end + 1
# The first word and the first 8-byte-aligned word past the registers of each window,
# and the last two words of the page. A JTAG write that reached the shim at an
# 8-byte-aligned word would land on the shim register.
_PAGE_UNBACKED = tuple(
    dict.fromkeys(
        (
            *(a for r in _WINDOW_ROWS for a in (r.past_from, (r.past_from + 7) & ~7)),
            _PAGE_HI - 8,
            _PAGE_HI - 4,
        )
    )
)
_SHIM = RegBlock("SEP_EXTERNAL_EFUSE_SHIM_CTRL")
_SHIM_REG = "EFUSE_BANK_INIT_TIME"
_SHIM_ADDR = _SHIM.addr(_SHIM_REG)
_SHIM_RESET = _SHIM.reset(_SHIM_REG)
# A value other than the reset value and 0, inside the field.
_SHIM_WDATA = (_SHIM_RESET << 1) & _SHIM.mask_all(_SHIM_REG)
_SHIM_HI = _SHIM_ADDR + sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_SIZE")
# Addresses outside the page and the shim window: below the page, the first above it, the
# first word and the first 8-byte-aligned word above the shim window, and the last
# 8-byte-aligned word of the 32-bit space.
_OUTSIDE = (_PAGE_LO - 8, _PAGE_HI, _SHIM_HI, (_SHIM_HI + 7) & ~7, (1 << 32) - 8)
_M32 = 0xFFFF_FFFF
_MAX_SENSE_CYCLES = 20_000
# The wrapper answers a JTAG access outside the page and the shim window with
# RESP_SLVERR and this read data (hw/sys/sep/doc/otp_fuse_controller.adoc:46-50).
_DENY_RDATA = 0xBADCAB1E

_IFACE = RegBlock("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL")
_MMR = RegBlock("SEP_EFUSE_WRAP_EFUSE_MMR")
# Interface registers that the leaf writes with drawn distinct cycle counts, enable bit 0,
# and the width of each cycle-count field.
_REGSEL_IFACE_CYCLES_BITS = {
    "EFUSE_READ_REQ_TIMEOUT": _IFACE.field_width(
        "EFUSE_READ_REQ_TIMEOUT", "read_req_timeout_cycles"
    ),
    "EFUSE_PROGRAM_REQ_TIMEOUT": _IFACE.field_width(
        "EFUSE_PROGRAM_REQ_TIMEOUT", "program_req_timeout_cycles"
    ),
}
_REGSEL_IFACE_REGS = tuple(_REGSEL_IFACE_CYCLES_BITS)
# Token words the leaf writes before it reads them.
_REGSEL_TOKEN_REGS = tuple(f"RMA_CHIPLET_TOKEN_I_{i}_" for i in range(8))
_REGSEL_PAIRS = (("iface", "shadow"), ("shadow", "iface"), ("shadow", "token"))
_REGSEL_MIN_ROUNDS = 4
_REGSEL_MAX_ROUNDS = 8
# The AXI-Lite to APB bridge spends a setup clock and at least one access clock on each
# transfer, and both reads cross the same two-deep request registers, so a second AR one
# clock behind the first is waiting at the bridge when the first transfer ends.
_REGSEL_MAX_GAP = 1
_REGSEL_PAIR_TIMEOUT_CYCLES = 2_000
# Separates this stream from the image stream, which takes the same run seed.
_REGSEL_SALT = 0x5245_4753


@pyuvm.test()
class sep_efuse_jtag_window_allow_test(sep_base_test):
    """TEST_DEV JTAG reads of the three eFuse windows and a JTAG read and write of the
    shim window return OKAY; the page words past the registers answer as the map states;
    JTAG writes outside the shim window leave the shim register unchanged.

    The LSU scoreboard counts CPU-master transactions. This leaf's
    transactions are on the JTAG AXI-Lite port, so that scoreboard is not
    built. The CHK lines are the verdict.
    """

    build_env = False
    # The TEST_DEV image must be sensed before the windows are read; the shared
    # backdoor compare of the sensed shadow is the proof of that step.
    required_evidence = (
        "CHK-SENSE-BACKDOOR",
        "CHK-JTAG-WINDOW-ALLOW",
        "CHK-JTAG-PAGE-UNBACKED",
        "CHK-JTAG-SHIM-ALLOW",
        "CHK-JTAG-SHIM-ALLOW-DATA",
        "CHK-JTAG-OUTSIDE-NO-SHIM",
        "CHK-JTAG-OUTSIDE-RESP",
        "CHK-REGSEL-READ",
    )

    async def _allow(self, label: str, addr: int) -> None:
        code, rdata = await self.jtag_axil_op(write=False, addr=addr)
        assert code == RESP_OKAY, (
            f"CHK-JTAG-WINDOW-ALLOW FAIL: JTAG {label} @0x{addr:08x} in "
            f"TEST_DEV must be OKAY; got resp={code} rdata=0x{rdata:08x}"
        )
        self.logger.info(
            "CHK-JTAG-WINDOW-ALLOW PASS: JTAG %s @0x%08x OKAY in TEST_DEV (rdata=0x%08x)",
            label,
            addr,
            rdata,
        )

    async def _shim_allow(self) -> None:
        """CHK-JTAG-SHIM-ALLOW: the JTAG read and the JTAG write of ``_SHIM_ADDR`` answer
        OKAY; CHK-JTAG-SHIM-ALLOW-DATA requires the first read to return the RDL reset
        value; CTRL-JTAG-SHIM-WRITE requires the JTAG read-back after the write to return
        the written value. INFO-JTAG-SHIM-ALLOW-DATA logs the read data, the read-back and
        the response codes of the read-back and of the restore write."""
        rd_code, rdata = await self.jtag_axil_op(write=False, addr=_SHIM_ADDR)
        wr_code, _ = await self.jtag_axil_op(write=True, addr=_SHIM_ADDR, wdata=_SHIM_WDATA)
        back_code, back = await self.jtag_axil_op(write=False, addr=_SHIM_ADDR)
        restore_code, _ = await self.jtag_axil_op(write=True, addr=_SHIM_ADDR, wdata=_SHIM_RESET)
        self.logger.info(
            "INFO-JTAG-SHIM-ALLOW-DATA addr=0x%08x rdata=0x%08x (chk=CHK-JTAG-SHIM-ALLOW-DATA) "
            "wdata=0x%08x readback=0x%08x (chk=CTRL-JTAG-SHIM-WRITE) readback_resp=%d "
            "restore=0x%08x restore_resp=%d",
            _SHIM_ADDR,
            rdata,
            _SHIM_WDATA,
            back,
            back_code,
            _SHIM_RESET,
            restore_code,
        )
        assert rd_code == RESP_OKAY and wr_code == RESP_OKAY, (
            f"CHK-JTAG-SHIM-ALLOW FAIL: JTAG read and write of the shim window "
            f"@0x{_SHIM_ADDR:08x} in TEST_DEV must be OKAY; got rd_resp={rd_code} "
            f"wr_resp={wr_code}"
        )
        self.logger.info(
            "CHK-JTAG-SHIM-ALLOW PASS: JTAG read and write @0x%08x OKAY in TEST_DEV "
            "(rd_resp=%d wr_resp=%d)",
            _SHIM_ADDR,
            rd_code,
            wr_code,
        )
        assert rdata == _SHIM_RESET, (
            f"CHK-JTAG-SHIM-ALLOW-DATA FAIL: first JTAG read @0x{_SHIM_ADDR:08x} must return "
            f"the RDL reset 0x{_SHIM_RESET:08x}; got 0x{rdata:08x}"
        )
        self.logger.info(
            "CHK-JTAG-SHIM-ALLOW-DATA PASS: first JTAG read @0x%08x returns the RDL reset 0x%08x",
            _SHIM_ADDR,
            rdata,
        )
        assert back_code == RESP_OKAY and back == _SHIM_WDATA, (
            f"CTRL-JTAG-SHIM-WRITE FAIL: JTAG read-back @0x{_SHIM_ADDR:08x} must return the "
            f"written 0x{_SHIM_WDATA:08x}; got resp={back_code} data=0x{back:08x}"
        )
        self.logger.info(
            "CTRL-JTAG-SHIM-WRITE PASS: JTAG read-back @0x%08x returns the written 0x%08x",
            _SHIM_ADDR,
            back,
        )

    async def _page_unbacked(self, wdata: int) -> None:
        """CHK-JTAG-PAGE-UNBACKED: per word of ``_PAGE_UNBACKED``, the JTAG read response
        and data and the JTAG write response of the SEP map."""
        for addr in _PAGE_UNBACKED:
            rd, wr = expected_unbacked(addr, "r"), expected_unbacked(addr, "w")
            rd_code, rdata = await self.jtag_axil_op(write=False, addr=addr)
            wr_code, _ = await self.jtag_axil_op(write=True, addr=addr, wdata=wdata)
            line = (
                f"addr=0x{addr:08x} row={rd.row} rd_resp={rd_code} rdata=0x{rdata:08x} "
                f"wr_resp={wr_code} exp_rd_resp={rd.resp} exp_rdata=0x{rd.rdata:08x} "
                f"exp_wr_resp={wr.resp}"
            )
            assert (rd_code, rdata, wr_code) == (rd.resp, rd.rdata, wr.resp), (
                f"CHK-JTAG-PAGE-UNBACKED FAIL: {line}"
            )
            self.logger.info("CHK-JTAG-PAGE-UNBACKED PASS: %s", line)

    async def _outside_no_shim(self) -> None:
        """CHK-JTAG-OUTSIDE-NO-SHIM: JTAG writes of the complement of the shim register
        value to the unbacked page words and to ``_OUTSIDE`` leave the JTAG read-back of
        the shim register unchanged. CHK-JTAG-OUTSIDE-RESP: each read of ``_OUTSIDE``
        answers SLVERR with ``_DENY_RDATA`` and each write there answers SLVERR."""
        before_code, before = await self.jtag_axil_op(write=False, addr=_SHIM_ADDR)
        wdata = ~before & _M32
        await self._page_unbacked(wdata)
        bad = []
        for addr in _OUTSIDE:
            rd_code, rdata = await self.jtag_axil_op(write=False, addr=addr)
            wr_code, _ = await self.jtag_axil_op(write=True, addr=addr, wdata=wdata)
            resp = (
                f"addr=0x{addr:08x} rd_resp={rd_code} rdata=0x{rdata:08x} wr_resp={wr_code} "
                f"exp_resp={RESP_SLVERR} exp_rdata=0x{_DENY_RDATA:08x}"
            )
            if (rd_code, rdata, wr_code) == (RESP_SLVERR, _DENY_RDATA, RESP_SLVERR):
                self.logger.info("CHK-JTAG-OUTSIDE-RESP PASS: %s", resp)
            else:
                bad.append(resp)
        after_code, after = await self.jtag_axil_op(write=False, addr=_SHIM_ADDR)
        line = (
            f"reg=0x{_SHIM_ADDR:08x} before=0x{before:08x} before_resp={before_code} "
            f"after=0x{after:08x} after_resp={after_code} wdata=0x{wdata:08x} "
            f"writes={len(_PAGE_UNBACKED) + len(_OUTSIDE)}"
        )
        assert before_code == RESP_OKAY and after_code == RESP_OKAY and after == before, (
            f"CHK-JTAG-OUTSIDE-NO-SHIM FAIL: {line}"
        )
        self.logger.info("CHK-JTAG-OUTSIDE-NO-SHIM PASS: %s", line)
        assert not bad, f"CHK-JTAG-OUTSIDE-RESP FAIL: {len(bad)} address(es): " + "; ".join(bad)

    async def _regsel_write(self, tag: str, name: str, addr: int, value: int) -> None:
        """One JTAG write that must answer OKAY; any other response fails ``tag``."""
        code, _ = await self.jtag_axil_op(write=True, addr=addr, wdata=value)
        assert code == RESP_OKAY, (
            f"{tag} FAIL: JTAG {name} @0x{addr:08x} write 0x{value:08x} resp={code}, expected OKAY"
        )

    async def _regsel_pairs(self, image) -> None:
        """Pipelined JTAG read pairs, each pair across two eFuse windows, graded per read."""
        dut = cocotb.top
        rng = SepSeededRng(self.random_seed() ^ _REGSEL_SALT)

        staged = [w for name in image.check_fields() for w in image.expected_field(name)]
        values = [v for _, v in staged]
        shadow_words = [(a, v) for a, v in staged if v != 0 and values.count(v) == 1]
        assert shadow_words, "SETUP FAIL reason=no_unique_shadow_word"
        used = {0, _DENY_RDATA, *values}
        tokens = {}
        for name in _REGSEL_TOKEN_REGS:
            value = rng.getrandbits(32)
            while value in used:
                value = rng.getrandbits(32)
            used.add(value)
            await self._regsel_write("CTRL-REGSEL-TOKEN-WRITE", name, _MMR.addr(name), value)
            tokens[name] = value
        self.logger.info(
            "CTRL-REGSEL-TOKEN-WRITE PASS: okay=%d of %d", len(tokens), len(_REGSEL_TOKEN_REGS)
        )
        iface = {}
        for name in _REGSEL_IFACE_REGS:
            bits = _REGSEL_IFACE_CYCLES_BITS[name]
            taken = {_IFACE.reset(name), *(v & _IFACE.mask(name) for v in used)}
            value = rng.getrandbits(bits)
            while value in taken:
                value = rng.getrandbits(bits)
            used.add(value)
            await self._regsel_write("CTRL-REGSEL-IFACE-WRITE", name, _IFACE.addr(name), value)
            iface[name] = value
        self.logger.info(
            "CTRL-REGSEL-IFACE-WRITE PASS: phase=stage okay=%d of %d %s",
            len(iface),
            len(_REGSEL_IFACE_REGS),
            " ".join(f"{n}=0x{v:08x}" for n, v in iface.items()),
        )

        def draw(window: str) -> tuple[str, int, int, int]:
            """(label, address, expected, mask) of one read of ``window``."""
            if window == "shadow":
                addr, expected = rng.choice(shadow_words)
                return f"shadow@0x{addr:08x}", addr, expected, _M32
            if window == "iface":
                name = rng.choice(_REGSEL_IFACE_REGS)
                return name, _IFACE.addr(name), iface[name], _IFACE.mask(name)
            name = rng.choice(_REGSEL_TOKEN_REGS)
            return name, _MMR.addr(name), tokens[name], _M32

        ar_log: list[tuple[int, int]] = []
        r_log: list[int] = []
        tap_log: list[int] = []

        async def _monitor() -> None:
            cycle = 0
            prev = 0
            while True:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                cycle += 1
                if self.rd(dut.j_axi_arvalid) and self.rd(dut.j_axi_arready):
                    ar_log.append((cycle, self.rd_known(dut.j_axi_araddr)))
                if self.rd(dut.j_axi_rvalid) and self.rd(dut.j_axi_rready):
                    r_log.append(cycle)
                ready = self.rd(dut.efuse_shadow_apb_pready_o)
                if ready and not prev:
                    tap_log.append(cycle)
                prev = ready

        kinds = [
            kind
            for kind in _REGSEL_PAIRS
            for _ in range(rng.randrange(_REGSEL_MIN_ROUNDS, _REGSEL_MAX_ROUNDS + 1))
        ]
        rng.shuffle(kinds)
        jtag = self.jtag_axil_master()
        issued = dict.fromkeys(_REGSEL_PAIRS, 0)
        seen_ar = dict.fromkeys(_REGSEL_PAIRS, 0)
        seen_tap = dict.fromkeys(_REGSEL_PAIRS, 0)
        mon = cocotb.start_soon(_monitor())
        try:
            for first, second in kinds:
                windows = (first, second)
                reads = tuple(draw(w) for w in windows)
                mark, r_mark, tap_mark = len(ar_log), len(r_log), len(tap_log)
                result = await jtag.pipeline_result(
                    (
                        OcahAxiPipelineOp.read(reads[0][1]),
                        OcahAxiPipelineOp.read(reads[1][1]),
                    ),
                    check_response=False,
                    timeout_cycles=_REGSEL_PAIR_TIMEOUT_CYCLES,
                )
                issued[(first, second)] += 1
                seen = ar_log[mark:]
                taps = tap_log[tap_mark:]
                self.logger.info(
                    "INFO-REGSEL-TIMING pair=%s->%s ar=%s r=%s tap=%s",
                    first,
                    second,
                    [c for c, _ in seen],
                    r_log[r_mark:],
                    taps,
                )
                seen_ar[(first, second)] += len(seen)
                seen_tap[(first, second)] += len(taps)
                assert [a for _, a in seen] == [reads[0][1], reads[1][1]], (
                    f"CTRL-REGSEL-PAIR FAIL: {first}->{second} AR handshakes "
                    f"{[(c, hex(a)) for c, a in seen]}, expected one each at "
                    f"0x{reads[0][1]:08x} then 0x{reads[1][1]:08x}"
                )
                gap = seen[1][0] - seen[0][0]
                assert 1 <= gap <= _REGSEL_MAX_GAP, (
                    f"CTRL-REGSEL-PAIR FAIL: {first}->{second} second AR {gap} clocks after the "
                    f"first, expected 1..{_REGSEL_MAX_GAP}"
                )
                for window, (label, _, expected, mask), res in zip(windows, reads, result.results):
                    assert res.resp == RESP_OKAY and (res.data & mask) == (expected & mask), (
                        f"CHK-REGSEL-READ FAIL: window={window} {label} in pair "
                        f"{first}->{second} resp={res.resp} rdata=0x{res.data:08x}, expected "
                        f"OKAY and 0x{expected & mask:08x} under mask 0x{mask:08x}"
                    )
                self.logger.info(
                    "CHK-REGSEL-READ PASS: pair=%s->%s gap=%d %s=0x%08x %s=0x%08x",
                    first,
                    second,
                    gap,
                    reads[0][0],
                    result.results[0].data,
                    reads[1][0],
                    result.results[1].data,
                )
        finally:
            mon.cancel()

        for name in _REGSEL_IFACE_REGS:
            reset = _IFACE.reset(name)
            await self._regsel_write("CTRL-REGSEL-IFACE-WRITE", name, _IFACE.addr(name), reset)
        self.logger.info(
            "CTRL-REGSEL-IFACE-WRITE PASS: phase=restore okay=%d of %d",
            len(_REGSEL_IFACE_REGS),
            len(_REGSEL_IFACE_REGS),
        )

        for kind in _REGSEL_PAIRS:
            pairs = issued[kind]
            assert pairs >= _REGSEL_MIN_ROUNDS and seen_ar[kind] == 2 * pairs, (
                f"CTRL-REGSEL-PAIR FAIL: {kind[0]}->{kind[1]} saw {seen_ar[kind]} AR handshakes "
                f"for {pairs} pairs, expected two per pair and at least {_REGSEL_MIN_ROUNDS} pairs"
            )
            self.logger.info(
                "CTRL-REGSEL-PAIR PASS: %s->%s %d AR handshakes for %d pairs, each second AR "
                "within %d clock",
                kind[0],
                kind[1],
                seen_ar[kind],
                pairs,
                _REGSEL_MAX_GAP,
            )
            assert seen_tap[kind] == pairs, (
                f"CTRL-REGSEL-SHADOW-REACH FAIL: {kind[0]}->{kind[1]} shadow response tap rose "
                f"{seen_tap[kind]} times, expected {pairs} (one per shadow-map read)"
            )
            self.logger.info(
                "CTRL-REGSEL-SHADOW-REACH PASS: %s->%s shadow response tap rose %d times for %d "
                "shadow-map reads",
                kind[0],
                kind[1],
                seen_tap[kind],
                pairs,
            )

    async def run_scenario(self) -> None:
        image = self.select_efuse_image(lc_raw=LC_TEST_DEV)
        assert image.lc_raw() == LC_TEST_DEV, (
            f"test bug: image LC_STATE is not TEST_DEV (0x{image.lc_raw():x}); "
            "a restricted image would refuse these windows"
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        await self._allow("shadow", _EFUSE_SHADOW_BASE)
        await self._allow("EFUSE_PROGRAM_CTRL", _EFUSE_IFACE_PROGRAM)
        await self._allow("RMA_SIP_TOKEN_MATCH", _EFUSE_MMR_MATCH)
        await self._regsel_pairs(image)
        await self._shim_allow()
        await self._outside_no_shim()
