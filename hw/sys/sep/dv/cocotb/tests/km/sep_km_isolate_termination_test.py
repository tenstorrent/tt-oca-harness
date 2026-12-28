# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A Key Manager store or load on an isolated key path ends with SLVERR; the KM reset waits for all six paths.

no_cpu host-AXI test with a KM-CPU firmware image
(``+km_rom_hex=km_rom_iso.parhex``). The SEP host port reaches the
``host_*`` AXI-Lite paths and never the ``km_*`` ones: the Key Manager masters
those, so only code running on the KM CPU can present a transaction to them.

Contract (hw/sys/sep/doc/crypto.adoc:96-97, hw/sys/sep/doc/reset_controller.adoc):

  * :142-144 new transactions on an isolated path complete with SLVERR and
    read data 0x1501A7ED in each 32-bit word;
  * :146 a domain's reset asserts once all of its paths report isolated;
  * :147 the release reopens the paths;
  * :157 the Key Manager domain isolates all five key paths and the eFuse path.

The ROM is an access server: per inbound mailbox word it stores 0 to, or
loads from, the KM bus address in the word and publishes the IRQ_STATUS AXI
error bits read before and after the access. It stores KM SRAM word1 on
every leg: the loaded word for a load, 0x5A5AA5A5 for a store
(``km_fw/km_rom_iso.S``). The host draws the destination order from the seed
and, per destination (AES, KMAC, OTBN, HMAC, ABR key aperture), runs these legs.
Every store goes to KEY_SHARE0 word 0 and every graded load to KEY_CTRL, which
is sw = rw (``<dest>_wrapper_key.rdl``). No TT text states the
response of a read of a write-only KEY_SHARE word, so the live leg also loads
KEY_SHARE0 word 0 and logs its response (``OBS-KM-KEYSHARE-RD``) and its data
(``INFO-KM-KEYSHARE-RD``; CHK-BANK-SHARES of ``sep_km_key_bank_register_rand_test``
grades that the share words read 0 after non-zero writes):

  * CHK-KM-LOAD-LIVE-<DEST>   engine released: a load gets one R handshake on
                              the key isolate stage, OKAY, path not isolated,
                              IRQ_STATUS error bits 0 and data equal to the
                              KEY_CTRL reset from the generated register
                              header (no leg sets key_valid).
                              It is the control of CHK-KM-ISO-LOAD.
                              CTRL-KM-LOAD-LIVE-WORD1-<DEST> requires word1 to
                              hold 0x5A5AA5A5 after the live store leg, so the
                              data 0 is the loaded word and not a value an
                              earlier leg left.
  * CHK-KM-ISO-LOAD-<DEST>    engine held in reset, key path isolated: a load
                              gets one R handshake with SLVERR while the stage
                              reports isolated; IRQ_STATUS AXI_SLVERR = 1 and
                              AXI_DECERR = 0, and the loaded word is
                              0x1501A7ED.

  * CHK-KM-PATH-LIVE-<DEST>   engine released: one B handshake on the key
                              isolate stage, OKAY, path not isolated;
                              IRQ_STATUS error bits 0.
  * CHK-KM-ISO-TERM-<DEST>    engine held in reset, key path isolated (tap 1
                              for the whole leg): one B handshake on the stage
                              with SLVERR while the stage reports isolated;
                              IRQ_STATUS AXI_SLVERR = 1 and AXI_DECERR = 0.
                              Run twice: the second run is the graded FCOV
                              instance and starts only after the first passed.
  * CHK-KM-ISO-REOPEN-<DEST>  engine released again: as the live leg.

  * CTRL-KM-ISO-ENGINE-RST-<DEST>  the engine is in reset for the isolated legs:
                              its gated reset reads 0 after the key path reports
                              isolated (:146), and 0 again after the isolated load.

Every leg first requires both error bits clear after the ROM's W1C, so the
bits a leg reports belong to that leg's store. The live and reopen legs are
the controls that make the isolated leg discriminating: same instruction, same
address, same image, differing only in whether the host holds the engine in
reset.

Last leg, CHK-KM-RST-ORDER: with every engine released and the ROM parked on a
jump loop, the host writes the Key Manager SW_RESET_N bit to 0. The KM gated
reset must fall, and on the clock it falls the isolate-complete vector of the
six Key Manager paths must be all ones. The request vector of those six paths
must read 0 before the write and must have reached all ones (the request reached
the sequencer).

The leaf needs ``+sep_shard``. Without it the drain legs follow the destination legs
with no Key Manager reset between them, so the boot marker that the drain legs wait
for is gone and the leaf fails.

Drain legs (shard 2, ``+sep_shard=2``; env/sep_shard.py). The destinations are
the five key paths in the seeded order and the eFuse path (EFUSE) at a seeded
place among them. Per destination, the ROM runs its load loop on that key
path's KEY_CTRL, or on EFUSE_READ_ADDR for the eFuse path (sw = rw,
efuse_interface_ctrl.rdl), so a load on that path is in flight on most clocks,
and the host writes the
Key Manager SW_RESET_N bit to 0. The contract is reset_controller.adoc:139-146:
each isolate unit drains its accepted transactions, then reports isolated, and
the domain's reset asserts once all of its paths report isolated.

  * CTRL-KM-DRAIN-STIM-<DEST>   the stimulus reached the drain state: a load
                                was accepted on the stage (AR handshake) before
                                the Key Manager isolate request rose, and its R
                                handshake came after. Before the first
                                destination the host measures the
                                write-to-request latency on one Key Manager
                                reset with the ROM parked at its mailbox, so no
                                load is in flight. Each attempt then times the
                                write from that latency and the loop period and
                                AR-to-R window measured on the running loop,
                                with a seeded phase inside the window. It also
                                requires clocks on which the other five paths
                                report isolated and this one does not: at least
                                two on the eFuse path; on a key path at least
                                one, and at least two when the window is wider
                                than two clocks. A miss retries, up to four
                                attempts. A miss on every attempt fails here
                                as CTRL-MISSING, as stimulus.
  * CHK-KM-ISO-DRAIN-<DEST>     that load ends with exactly one R handshake,
                                OKAY, while the stage still reports not
                                isolated; the stage reports isolated only after
                                it. The R handshakes on the stage are counted
                                from that AR up to the next AR on the stage, or
                                up to the KM gated reset fall (``r_count``). An R
                                handshake while the stage reports isolated ends
                                a new load, so it must be SLVERR; the line
                                prints how many there were, which may be 0.
  * INFO-KM-ISO-DRAIN-ORDER-<DEST>  the clocks at which the other five Key
                                Manager paths reported isolated, relative to
                                the drained stage. The spec states no order of
                                the isolated reports across the domain's paths,
                                so no CHK grades it; the reach condition above
                                needs the other five first.
  * CHK-KM-RST-ORDER-DRAIN-<DEST>  the Key Manager gated reset falls after that
                                R handshake, with all six paths isolated, and
                                the request reached all six. A reset that ignores
                                the state of one path alone is detected on the
                                eFuse path only: a key path is the only open path
                                for one clock.

Both drain checks grade every attempt that has a load in flight at the request,
the retried ones included. On an attempt with no load in flight there is no
drained load to grade, so they grade the rest: the SLVERR of each R handshake
on the isolated stage, and all six paths requested and isolated when the reset
falls.

After each leg the host releases the Key Manager and waits for the ROM's boot
marker. INFO-KM-DRAIN-TERM lists the later R handshakes on the stage.

Negative control ``+sep_neg_km_drain``: the host writes SW_RESET_N on the AXI
master itself, so the write-to-request latency is fixed, and the parked
measurement uses the same write. Attempt k aims the request k - 1 clocks past
AR + min window + 1 of the loop, so the attempts walk every
residue of the loop period and one lands between an R handshake and the next
AR. The run stops at the first attempt that lands; if none of the period
attempts (at most 32) lands, it fails with ``CTRL-MISSING KM-DRAIN-NEG-<DEST>``. On a landed
attempt both checks compare the same values and fail: the last load accepted
before the request had its R handshake before it.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep, RisingEdge, with_timeout
from env.sep_axi_agent import SepAxiOp
from env.sep_fabric_common import RESP_NAME
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_km_img_h import AXI_DECERR, AXI_SLVERR
from env.sep_reset_taps import ISO_BENCH
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_crypto_reset_iso_seq import (
    RESP_OKAY,
    RESP_SLVERR,
    RST_KM,
    SW_RESET_N,
    SepCryptoResetIso,
)
from seq_lib.sep_km_iso_rom import (
    BOOT_MARK,
    DESTS,
    EFUSE_PATH,
    LOOP_MARK,
    LOOP_SEL,
    PARK_MARK,
    PARK_WORD,
    STORE_MARK,
    KmDest,
    KmLoadPath,
    await_iso_word,
    post_iso_word,
)
from seq_lib.sep_km_iso_rom import (
    MAX_KM_CYCLES as _MAX_KM_CYCLES,
)
from seq_lib.sep_km_mem_smoke_seq import sep_km_release_seq

TEST = "sep_km_isolate_termination_test"

# Read data of a new transaction on an isolated path (reset_controller.adoc:142-144).
ISO_READ_DATA = 0x1501_A7ED
AXI_ERR_BITS = AXI_SLVERR | AXI_DECERR

# The KM SRAM word the ROM stores a load result to (km_sram_probe_o bits 63:32).
_LOAD_MASK = 0xFFFF_FFFF << 32

_MAX_ISO_CYCLES = 2_000

# Drain legs: attempts per destination, AR handshakes measured before the
# write, and the salt of the phase stream.
_DRAIN_ATTEMPTS = 4
_DRAIN_WARM_AR = 4
_DRAIN_SALT = 0x0D7A_1A5E
_NEG_DRAIN = "sep_neg_km_drain"
# Ceiling on the control's attempts per destination: one attempt per residue
# of the loop period. Each attempt is a KM reset and reboot, so the ceiling keeps the
# control inside the leaf timeout.
_NEG_DRAIN_MAX_ATTEMPTS = 32

# Bench isolate stages of the Key Manager domain (reset_controller.adoc:157,
# "All five key paths and the eFuse path").
KM_DOMAIN_PATHS = ("km_otbn", "km_aes", "km_hmac", "km_kmac", "km_abr", "km_efuse")
KM_DOMAIN_MASK = sum(1 << ISO_BENCH.index(p) for p in KM_DOMAIN_PATHS)
KM_STAGES = tuple(ISO_BENCH.index(p) for p in KM_DOMAIN_PATHS)
_DRAIN_NAMES = ("AES", "KMAC", "OTBN", "HMAC", "ABR", "EFUSE")


def _resp_name(code: int) -> str:
    return RESP_NAME.get(code, f"0x{code:x}")


class _KmBusTap:
    """Per-clock read of the Key Manager isolate stage taps (read only).

    Records each B handshake on a Key Manager stage with its response code and
    the stage's isolate-complete bit on that clock, and counts per stage the
    clocks the isolate-complete bit is 0 and the clocks any tap is unknown.
    """

    def __init__(self, test: sep_base_test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cycle = 0
        self.b_events: list[tuple[int, int, int, int]] = []  # cycle, stage, bresp, iso
        self.r_events: list[tuple[int, int, int, int]] = []  # cycle, stage, rresp, iso
        self.iso_low = {st: 0 for st in KM_STAGES}
        self.xz = 0
        self._task = None

    def start(self) -> None:
        self._task = cocotb.start_soon(self._run())

    def stop(self) -> None:
        if self._task is not None:
            self._task.kill()
            self._task = None

    def mark(self) -> tuple[int, int, dict[int, int], int, int]:
        return self.cycle, len(self.b_events), dict(self.iso_low), self.xz, len(self.r_events)

    async def _run(self) -> None:
        dut = self.dut
        while True:
            await RisingEdge(dut.clk_i)
            self.cycle += 1
            try:
                hs = self.test.rd(dut.iso_slv_b_hs_probe_o)
                bresp = self.test.rd(dut.iso_slv_bresp_probe_o)
                rhs = self.test.rd(dut.iso_slv_r_hs_probe_o)
                rresp = self.test.rd(dut.iso_slv_rresp_probe_o)
                iso = self.test.rd(dut.crypto_isolated_probe_o)
            except AssertionError:
                self.xz += 1
                continue
            for st in KM_STAGES:
                if not (iso >> st) & 1:
                    self.iso_low[st] += 1
                if (hs >> st) & 1:
                    self.b_events.append((self.cycle, st, (bresp >> (2 * st)) & 3, (iso >> st) & 1))
                if (rhs >> st) & 1:
                    self.r_events.append((self.cycle, st, (rresp >> (2 * st)) & 3, (iso >> st) & 1))


class _DrainTrace:
    """Per-clock read of one Key Manager stage and the domain vectors (read only).

    Records the AR and R handshakes of ``stage`` and, for the six Key Manager
    paths, the first clock each request and isolate-complete bit reads 1, the
    clock the Key Manager gated reset falls, the isolate-complete vector on
    that clock, and the number of clocks after the request on which ``stage``
    is the only path not isolated.
    """

    def __init__(self, test: sep_base_test, stage: int) -> None:
        self.test = test
        self.dut = cocotb.top
        self.stage = stage
        self.cycle = 0
        self.ar: list[int] = []
        self.r: list[tuple[int, int, int]] = []  # cycle, rresp, iso of the stage
        self.req_rise: int | None = None
        self.req_seen = 0
        self.iso_rise: dict[int, int] = {}
        self.only_open = 0
        self.fall: int | None = None
        self.iso_at_fall: int | None = None
        self.xz = 0
        self._task = cocotb.start_soon(self._run())

    def stop(self) -> None:
        self._task.kill()

    async def _run(self) -> None:
        dut = self.dut
        st = self.stage
        while True:
            await RisingEdge(dut.clk_i)
            self.cycle += 1
            try:
                ar = self.test.rd(dut.iso_slv_ar_hs_probe_o)
                rhs = self.test.rd(dut.iso_slv_r_hs_probe_o)
                rresp = self.test.rd(dut.iso_slv_rresp_probe_o)
                iso = self.test.rd(dut.crypto_isolated_probe_o) & KM_DOMAIN_MASK
                req = self.test.rd(dut.crypto_isolate_req_probe_o) & KM_DOMAIN_MASK
                rst = self.test.rd(dut.km_gated_rst_n_probe_o)
            except AssertionError:
                self.xz += 1
                continue
            if (ar >> st) & 1:
                self.ar.append(self.cycle)
            if (rhs >> st) & 1:
                self.r.append((self.cycle, (rresp >> (2 * st)) & 3, (iso >> st) & 1))
            if req and self.req_rise is None:
                self.req_rise = self.cycle
            self.req_seen |= req
            for s in KM_STAGES:
                if (iso >> s) & 1 and s not in self.iso_rise:
                    self.iso_rise[s] = self.cycle
            if self.req_rise is not None and iso == KM_DOMAIN_MASK & ~(1 << st):
                self.only_open += 1
            if rst == 0 and self.fall is None:
                self.fall = self.cycle
                self.iso_at_fall = iso

    def candidate(self) -> tuple[int, tuple[int | None, int | None, int | None]] | None:
        """The last load accepted (AR) before the request, and its R handshake
        (three None when the trace ends with no R)."""
        if self.req_rise is None:
            return None
        before = [c for c in self.ar if c < self.req_rise]
        if not before:
            return None
        after = [e for e in self.r if e[0] > before[-1]]
        return before[-1], after[0] if after else (None, None, None)

    def r_count(self) -> int:
        """R handshakes on the stage after the candidate AR, up to and including
        the clock of the next AR on the stage, or of the KM gated reset fall
        when no AR follows."""
        cand = self.candidate()
        if cand is None:
            return 0
        ar = cand[0]
        end = next((c for c in self.ar if c > ar), self.fall)
        return sum(1 for c, _, _ in self.r if c > ar and (end is None or c <= end))

    def bad_term(self) -> list[tuple[int, str]]:
        """R handshakes other than SLVERR while the stage reports isolated
        (reset_controller.adoc:142-144)."""
        return [(c, _resp_name(resp)) for c, resp, iso in self.r if iso and resp != RESP_SLVERR]

    def isolated_r_count(self) -> int:
        """R handshakes on the stage while it reports isolated."""
        return sum(1 for _, _, iso in self.r if iso)

    def drained(self) -> bool:
        """The last load accepted before the request had no R handshake up to it."""
        cand = self.candidate()
        return cand is not None and (cand[1][0] is None or cand[1][0] > self.req_rise)


@pyuvm.test()
class sep_km_isolate_termination_test(sep_base_test):
    """A KM master store to an isolated key path ends with SLVERR; KM reset waits for six paths."""

    required_evidence = (
        "CHK-KM-PATH-LIVE-AES",
        "CHK-KM-LOAD-LIVE-AES",
        "CHK-KM-ISO-LOAD-AES",
        "CHK-KM-ISO-TERM-AES",
        "CHK-KM-ISO-REOPEN-AES",
        "CHK-KM-PATH-LIVE-KMAC",
        "CHK-KM-LOAD-LIVE-KMAC",
        "CHK-KM-ISO-LOAD-KMAC",
        "CHK-KM-ISO-TERM-KMAC",
        "CHK-KM-ISO-REOPEN-KMAC",
        "CHK-KM-PATH-LIVE-OTBN",
        "CHK-KM-LOAD-LIVE-OTBN",
        "CHK-KM-ISO-LOAD-OTBN",
        "CHK-KM-ISO-TERM-OTBN",
        "CHK-KM-ISO-REOPEN-OTBN",
        "CHK-KM-PATH-LIVE-HMAC",
        "CHK-KM-LOAD-LIVE-HMAC",
        "CHK-KM-ISO-LOAD-HMAC",
        "CHK-KM-ISO-TERM-HMAC",
        "CHK-KM-ISO-REOPEN-HMAC",
        "CHK-KM-PATH-LIVE-ABR",
        "CHK-KM-LOAD-LIVE-ABR",
        "CHK-KM-ISO-LOAD-ABR",
        "CHK-KM-ISO-TERM-ABR",
        "CHK-KM-ISO-REOPEN-ABR",
        "CHK-KM-RST-ORDER",
    )
    drain_evidence = tuple(
        f"{chk}-{name}"
        for name in _DRAIN_NAMES
        for chk in ("CHK-KM-ISO-DRAIN", "CHK-KM-RST-ORDER-DRAIN")
    )
    # The evidence summary counts CHK records only, so the drain legs check
    # these stimulus controls themselves after the last destination.
    drain_stim_evidence = tuple(f"CTRL-KM-DRAIN-STIM-{name}" for name in _DRAIN_NAMES)

    def _grade(self, ok: bool, chk: str, detail: str) -> None:
        """Log one PASS/FAIL line; on FAIL log it, close the graded window, then raise."""
        if ok:
            self.logger.info("%s PASS: %s", chk, detail)
            return
        self.logger.error("%s FAIL: %s", chk, detail)
        close_graded_window(self.logger)
        raise AssertionError(f"{chk} FAIL: {detail}")

    async def _post_mbox(self, tag: str, word: int) -> None:
        await post_iso_word(self, tag, word)

    async def _set_reset(self, rst_bit: int, held: bool, tag: str) -> int:
        """Hold or release one domain by read-modify-write of SW_RESET_N.

        Not ``SepCryptoResetIso.assert_reset``: that writes the register's
        reset default with one bit cleared, and the default holds the Key
        Manager. Here the KM is running firmware, so clobbering its bit would
        reset the CPU whose transaction is the subject. Every other bit must
        read back unchanged.
        """
        live = await self.rst.read_back()
        bit = 1 << rst_bit
        want = ((live & ~bit) if held else (live | bit)) & 0xFFFF_FFFF
        seq = SepAxiAccessSeq(
            f"km_iso_rst_{tag}",
            op=SepAxiOp.WRITE,
            addr=SW_RESET_N,
            wdata=want,
            size=2,
        )
        await self.start_seq(seq)
        assert seq.resp_ok, f"SW_RESET_N write not OKAY ({tag})"
        got = await self.rst.read_back()
        assert got == want, (
            f"SW_RESET_N readback 0x{got:08x} != requested 0x{want:08x} ({tag}); "
            f"before the write 0x{live:08x}"
        )
        return got

    async def _await_word(self, seq_no: int, what: str) -> int:
        return await await_iso_word(self, seq_no, what, _MAX_KM_CYCLES)

    async def _await_bit(self, sig, want: int, what: str) -> int:
        """Wait up to _MAX_ISO_CYCLES clocks for a 1-bit tap to read ``want``."""
        for waited in range(_MAX_ISO_CYCLES + 1):
            if self.rd(sig, allow_unknown=True) == want and self.rd(sig) == want:
                return waited
            await ClockCycles(cocotb.top.clk_i, 1)
        raise AssertionError(f"{what}: tap did not read {want} within {_MAX_ISO_CYCLES} clocks")

    async def _store_leg(
        self, dest: KmDest, tag: str, load: bool = False, addr: int | None = None
    ) -> tuple[int, int, list, int, int]:
        """Release the ROM into one store to KEY_SHARE0 or one load from KEY_CTRL.

        ``addr`` overrides the address.

        Returns (pre bits, post bits, B events of a store or R events of a load
        on the stage, isolated-0 clocks on the stage, unknown-tap clocks) for
        this leg only.
        """
        self.leg_no = (self.leg_no + 1) & 0xFF
        _, n0, low0, xz0, r0 = self.tap.mark()
        if addr is None:
            addr = dest.load_addr if load else dest.key_addr
        await self._post_mbox(f"{dest.name}_{tag}", addr | int(load))
        word = await self._await_word(self.leg_no, f"{dest.name} {tag}")
        _, n1, low1, xz1, r1 = self.tap.mark()
        src = self.tap.r_events[r0:r1] if load else self.tap.b_events[n0:n1]
        events = [e for e in src if e[1] == dest.stage]
        pre = (word >> 8) & 0xFF
        post = word & 0xFF
        self.logger.info(
            "INFO-KM-ISO-LEG: dest=%s leg=%s seq=%d word0=0x%08x pre=0x%02x post=0x%02x %s=%s",
            dest.name,
            tag,
            self.leg_no,
            word,
            pre,
            post,
            "r_events" if load else "b_events",
            [(c, _resp_name(r), i) for c, _, r, i in events],
        )
        return pre, post, events, low1[dest.stage] - low0[dest.stage], xz1 - xz0

    def _grade_open(
        self, chk: str, dest: KmDest, leg, engine_rst: int, data: int | None = None
    ) -> None:
        """One handshake (B of a store, R of a load), OKAY, stage not isolated;
        IRQ_STATUS error bits 0. ``engine_rst``: the engine reset read before the legs."""
        pre, post, events, _, xz = leg
        hs = "b_hs" if data is None else "r_hs"
        resp = [(_resp_name(r), i) for _, _, r, i in events]
        ok = (
            (data is None or data == dest.load_reset)
            and pre == 0
            and post == 0
            and xz == 0
            and len(events) == 1
            and events[0][2] == RESP_OKAY
            and events[0][3] == 0
        )
        self._grade(
            ok,
            f"{chk}-{dest.name.upper()}",
            f"addr=0x{dest.key_addr if data is None else dest.load_addr:08x} stage={dest.stage} "
            f"pre=0x{pre:02x} post=0x{post:02x} "
            f"(want 0x00, 0x00) {hs}={len(events)} (want 1) resp,iso={resp} "
            f"(want [('OKAY', 0)]) unknown_clocks={xz} engine_rst_n={engine_rst}"
            + ("" if data is None else f" data=0x{data:08x} (want 0x{dest.load_reset:08x})"),
        )

    def _grade_iso(
        self,
        dest: KmDest,
        leg,
        expect: int,
        chk: str = "CHK-KM-ISO-TERM",
        hs: str = "b_hs",
        data: int | None = None,
    ) -> None:
        """One handshake (B of a store, R of a load, named by ``hs``), SLVERR, stage
        isolated for the whole leg; AXI_SLVERR only; a load returns ISO_READ_DATA."""
        pre, post, events, low, xz = leg
        want_resp = RESP_SLVERR
        resp = [(_resp_name(r), i) for _, _, r, i in events]
        ok = (
            (data is None or data == ISO_READ_DATA)
            and pre == 0
            and post == expect
            and xz == 0
            and low == 0
            and len(events) == 1
            and events[0][2] == want_resp
            and events[0][3] == 1
        )
        self._grade(
            ok,
            f"{chk}-{dest.name.upper()}",
            f"addr=0x{dest.load_addr if hs == 'r_hs' else dest.key_addr:08x} stage={dest.stage} "
            f"pre=0x{pre:02x} post=0x{post:02x} "
            f"AXI_SLVERR={int(bool(post & AXI_SLVERR))} AXI_DECERR={int(bool(post & AXI_DECERR))} "
            f"(want post=0x{expect:02x}) {hs}={len(events)} (want 1) resp,iso={resp} "
            f"(want [('{_resp_name(want_resp)}', 1)]) isolated_low_clocks={low} (want 0) "
            f"unknown_clocks={xz}"
            + ("" if data is None else f" data=0x{data:08x} (want 0x{ISO_READ_DATA:08x})"),
        )

    async def _dest_legs(self, dest: KmDest) -> None:
        dut = cocotb.top
        gated = getattr(dut, dest.gated_rst_port)
        km_iso = getattr(dut, dest.km_iso_port)
        engine_rst = self.rd(gated)
        assert engine_rst == 1 and self.rd(km_iso) == 0, (
            f"CHK-KM-PATH-LIVE-{dest.name.upper()} FAIL (precondition): "
            f"engine reset {engine_rst} / km path isolated {self.rd(km_iso)} "
            "before the live leg, want released (1) and open (0)"
        )

        live = await self._store_leg(dest, "live")
        self._grade_open("CHK-KM-PATH-LIVE", dest, live, engine_rst)
        store_word1 = self.rd_known(dut.km_sram_probe_o, _LOAD_MASK) >> 32
        live_load = await self._store_leg(dest, "live_load", load=True)
        # The live load grades its data, so an unknown loaded word fails it.
        data = self.rd_known(dut.km_sram_probe_o, _LOAD_MASK) >> 32
        self._grade(
            store_word1 == STORE_MARK,
            f"CTRL-KM-LOAD-LIVE-WORD1-{dest.name.upper()}",
            f"KM SRAM word1=0x{store_word1:08x} after the live store leg "
            f"(want 0x{STORE_MARK:08x}), 0x{data:08x} after the live load",
        )
        self._grade_open("CHK-KM-LOAD-LIVE", dest, live_load, engine_rst, data=data)
        pre, post, events, _, xz = await self._store_leg(
            dest, "live_share_load", load=True, addr=dest.key_addr
        )
        share = self.rd_known(dut.km_sram_probe_o, _LOAD_MASK) >> 32
        self.logger.info(
            "INFO-KM-KEYSHARE-RD dest=%s addr=0x%08x data=0x%08x chk=CHK-BANK-SHARES",
            dest.name,
            dest.key_addr,
            share,
        )
        self.logger.info(
            "OBS-KM-KEYSHARE-RD dest=%s addr=0x%08x resp,iso=%s r_hs=%d pre=0x%02x post=0x%02x "
            "unknown_clocks=%d; question: which response does a read of a write-only KEY_SHARE "
            "word return?",
            dest.name,
            dest.key_addr,
            [(_resp_name(r), i) for _, _, r, i in events],
            len(events),
            pre,
            post,
            xz,
        )

        # Park, then wait for the key path to report isolated before the store,
        # so a pass cannot come from a store that raced the coordinator.
        await self._set_reset(dest.rst_bit, held=True, tag=f"{dest.name}_park")
        waited = await self._await_bit(km_iso, 1, f"{dest.name} km path isolated")
        self.logger.info(
            "INFO-KM-ISO-PARK: dest=%s km path isolated %d clocks after the SW_RESET_N readback",
            dest.name,
            waited,
        )
        # The host path isolates too, so the engine reset can fall after km_iso rises.
        engine_chk = f"CTRL-KM-ISO-ENGINE-RST-{dest.name.upper()}"
        for rst_wait in range(_MAX_ISO_CYCLES + 1):
            if self.rd(gated) == 0:
                break
            await ClockCycles(dut.clk_i, 1)
        else:
            self._grade(
                False,
                engine_chk,
                f"{dest.gated_rst_port} did not read 0 within {_MAX_ISO_CYCLES} clocks after "
                "the KM path isolated",
            )

        # First isolated store: graded with the window closed.
        self._grade_iso(dest, await self._store_leg(dest, "isolated"), AXI_SLVERR)

        # Second isolated store: the graded FCOV instance, after the first passed.
        open_graded_window(TEST, self.logger)
        self._grade_iso(dest, await self._store_leg(dest, "isolated_fcov"), AXI_SLVERR)
        close_graded_window(self.logger)

        iso_load = await self._store_leg(dest, "isolated_load", load=True)
        # The isolated load grades its data, so an unknown loaded word fails it.
        self._grade_iso(
            dest,
            iso_load,
            AXI_SLVERR,
            chk="CHK-KM-ISO-LOAD",
            hs="r_hs",
            data=self.rd_known(dut.km_sram_probe_o, _LOAD_MASK) >> 32,
        )
        rst_after = self.rd(gated)
        self._grade(
            rst_after == 0,
            engine_chk,
            f"{dest.gated_rst_port}=0 {rst_wait} clocks after the KM path isolated, "
            f"{rst_after} after the isolated load (want 0, 0)",
        )

        await self._set_reset(dest.rst_bit, held=False, tag=f"{dest.name}_release")
        await self._await_bit(gated, 1, f"{dest.name} engine reset released")
        engine_rst = self.rd(gated)
        await self._await_bit(km_iso, 0, f"{dest.name} km path reopened")
        reopen = await self._store_leg(dest, "reopen")
        self._grade_open("CHK-KM-ISO-REOPEN", dest, reopen, engine_rst)

    async def _km_reset_leg(self) -> None:
        """CHK-KM-RST-ORDER: the KM gated reset falls only with all six KM paths isolated."""
        dut = cocotb.top
        # Park the ROM on its jump loop, so no KM data access is in flight at
        # the reset.
        self.leg_no = (self.leg_no + 1) & 0xFF
        await self._post_mbox("park", PARK_WORD)
        word = await self._await_word(self.leg_no, "park")
        assert word & 0xFF == PARK_MARK, f"KM image park marker FAIL: word0=0x{word:08x}"

        engines = {d.name: self.rd(getattr(dut, d.gated_rst_port)) for d in DESTS}
        km_rst0 = self.rd(dut.km_gated_rst_n_probe_o)
        iso0 = self.rd(dut.crypto_isolated_probe_o) & KM_DOMAIN_MASK
        req0 = self.rd(dut.crypto_isolate_req_probe_o) & KM_DOMAIN_MASK
        assert km_rst0 == 1 and iso0 == 0 and req0 == 0 and all(engines.values()), (
            f"CHK-KM-RST-ORDER FAIL (precondition): km_gated_rst_n={km_rst0} "
            f"KM paths isolated=0x{iso0:04x} KM isolate requests=0x{req0:04x} (want 0) "
            f"engines released={engines}"
        )

        trace: dict[str, int | None] = {"fall": None, "iso_at_fall": None, "req_seen": 0}
        trace["all_isolated"] = None
        done = {"stop": False}

        async def _watch() -> None:
            cyc = 0
            while not done["stop"]:
                await RisingEdge(dut.clk_i)
                cyc += 1
                rst = self.rd(dut.km_gated_rst_n_probe_o)
                iso = self.rd(dut.crypto_isolated_probe_o) & KM_DOMAIN_MASK
                req = self.rd(dut.crypto_isolate_req_probe_o) & KM_DOMAIN_MASK
                trace["req_seen"] |= req
                if trace["all_isolated"] is None and iso == KM_DOMAIN_MASK:
                    trace["all_isolated"] = cyc
                if rst == 0:
                    trace["fall"] = cyc
                    trace["iso_at_fall"] = iso
                    return

        open_graded_window(TEST, self.logger)
        watcher = cocotb.start_soon(_watch())
        await self._set_reset(RST_KM, held=True, tag="km_park")
        for _ in range(_MAX_ISO_CYCLES):
            if trace["fall"] is not None:
                break
            await ClockCycles(dut.clk_i, 1)
        done["stop"] = True
        if trace["fall"] is None:
            watcher.kill()
            self._grade(
                False,
                "CHK-KM-RST-ORDER",
                f"km_gated_rst_n never fell within {_MAX_ISO_CYCLES} clocks of the KM "
                f"SW_RESET_N write; KM isolate requests seen=0x{trace['req_seen']:04x} "
                f"(want 0x{KM_DOMAIN_MASK:04x})",
            )
        ok = trace["iso_at_fall"] == KM_DOMAIN_MASK and trace["req_seen"] == KM_DOMAIN_MASK
        self._grade(
            ok,
            "CHK-KM-RST-ORDER",
            f"km_gated_rst_n fell at clock {trace['fall']} with KM paths isolated="
            f"0x{trace['iso_at_fall']:04x} (want 0x{KM_DOMAIN_MASK:04x}, stages "
            f"{', '.join(KM_DOMAIN_PATHS)}); all six isolated from clock "
            f"{trace['all_isolated']}; before the write KM paths isolated=0x{iso0:04x} "
            f"(want 0x0000), engine resets={engines} (want 1), KM isolate requests=0x{req0:04x} "
            f"(want 0x0000), seen after it=0x{trace['req_seen']:04x} "
            f"(want 0x{KM_DOMAIN_MASK:04x})",
        )
        close_graded_window(self.logger)

    async def _write_sw_reset(self, want: int, tag: str) -> None:
        seq = SepAxiAccessSeq(
            f"km_iso_rst_{tag}", op=SepAxiOp.WRITE, addr=SW_RESET_N, wdata=want, size=2
        )
        await self.start_seq(seq)
        assert seq.resp_ok, f"SW_RESET_N write not OKAY ({tag})"

    async def _drain_write(self, want: int, tag: str, neg: bool) -> None:
        """Write SW_RESET_N for a drain leg; with ``neg`` on the AXI master itself."""
        if neg:
            ev = self.env.axi_agent.driver.axi.init_write(
                address=SW_RESET_N, data=want.to_bytes(4, "little"), size=2
            )
            await with_timeout(ev.wait(), 10_000, "ns")
            code = worst_resp(getattr(ev.data, "resp", None))
            assert code == RESP_OKAY, f"SW_RESET_N write returned resp={code}, expected OKAY"
        else:
            await self._write_sw_reset(want, tag)

    async def _drain_reset(
        self, trace: _DrainTrace, want: int, tag: str, neg: bool
    ) -> tuple[int, int]:
        """Write SW_RESET_N now, wait for the KM gated reset to fall, release it
        and wait for the ROM's boot marker.

        Returns the clock of the write and the write-to-request latency (0 when
        no request rose).
        """
        dut = cocotb.top
        # The trace task and this one resume on the same clock edge in either
        # order; past that edge's time step the trace has counted it.
        await NextTimeStep()
        issued = trace.cycle
        await self._drain_write(want, tag, neg)
        for _ in range(_MAX_ISO_CYCLES):
            if trace.fall is not None:
                break
            await RisingEdge(dut.clk_i)
        trace.stop()
        assert trace.fall is not None, (
            f"drain {tag}: km_gated_rst_n never fell within {_MAX_ISO_CYCLES} clocks of the "
            f"SW_RESET_N write; KM isolate requests seen=0x{trace.req_seen:04x}"
        )
        got = await self.rst.read_back()
        assert got == want, f"SW_RESET_N readback 0x{got:08x} != requested 0x{want:08x}"
        measured = 0 if trace.req_rise is None else trace.req_rise - issued

        await self._set_reset(RST_KM, held=False, tag=f"{tag}_release")
        await self._await_bit(dut.km_gated_rst_n_probe_o, 1, "KM gated reset released")
        for d in DESTS:
            await self._await_bit(getattr(dut, d.km_iso_port), 0, f"{d.name} km path reopened")
        self.leg_no = 0
        boot = await self._await_word(0, "boot after the KM reset")
        assert boot & 0xFF == BOOT_MARK, (
            f"KM image boot marker FAIL: word0=0x{boot:08x} (want low byte 0x{BOOT_MARK:02x})"
        )
        return issued, measured

    async def _drain_latency(self, neg: bool) -> int:
        """Clocks from the SW_RESET_N write to the KM isolate request, measured
        on one Key Manager reset with the ROM parked at its mailbox."""
        dut = cocotb.top
        boot = await self._await_word(0, "boot before the latency reset")
        assert boot & 0xFF == BOOT_MARK, (
            f"KM image boot marker FAIL: word0=0x{boot:08x} (want low byte 0x{BOOT_MARK:02x})"
        )
        engines = {d.name: self.rd(getattr(dut, d.gated_rst_port)) for d in DESTS}
        km_rst0 = self.rd(dut.km_gated_rst_n_probe_o)
        iso0 = self.rd(dut.crypto_isolated_probe_o) & KM_DOMAIN_MASK
        assert km_rst0 == 1 and iso0 == 0 and all(engines.values()), (
            f"drain latency precondition: km_gated_rst_n={km_rst0} "
            f"KM paths isolated=0x{iso0:04x} engines released={engines}"
        )
        # One load leg leaves word0 at sequence 1, so the sequence-0 boot marker
        # that _drain_reset waits for can only come from the boot after this reset.
        await self._store_leg(DESTS[0], "latency_stale", load=True)
        live = await self.rst.read_back()
        want = live & ~(1 << RST_KM) & 0xFFFF_FFFF
        trace = _DrainTrace(self, DESTS[0].stage)
        await RisingEdge(dut.clk_i)
        _, lat = await self._drain_reset(trace, want, "latency", neg)
        assert lat > 0, (
            f"drain latency: no KM isolate request rose after the SW_RESET_N write "
            f"(request at clock {trace.req_rise})"
        )
        self.logger.info("INFO-KM-DRAIN-LATENCY: write-to-request latency=%d clocks", lat)
        return lat

    async def _drain_attempt(
        self, dest: KmLoadPath, attempt: int, rng: SepSeededRng, lat: int, neg: bool
    ) -> tuple[_DrainTrace, int, int, int, int, int]:
        """One Key Manager reset with the ROM in its load loop on ``dest``.

        Returns the trace, the clock of the SW_RESET_N write, the drawn phase,
        the loop period, the AR-to-R window and the write-to-request latency of
        this reset (0 when no request rose). With ``neg`` the write goes out
        on the AXI master itself and ``phase`` is ``attempt - 1``: one residue
        of the loop period per attempt.
        """
        dut = cocotb.top
        engines = {d.name: self.rd(getattr(dut, d.gated_rst_port)) for d in DESTS}
        km_rst0 = self.rd(dut.km_gated_rst_n_probe_o)
        iso0 = self.rd(dut.crypto_isolated_probe_o) & KM_DOMAIN_MASK
        assert km_rst0 == 1 and iso0 == 0 and all(engines.values()), (
            f"drain {dest.name} attempt {attempt} precondition: km_gated_rst_n={km_rst0} "
            f"KM paths isolated=0x{iso0:04x} engines released={engines}"
        )
        live = await self.rst.read_back()
        want = live & ~(1 << RST_KM) & 0xFFFF_FFFF

        trace = _DrainTrace(self, dest.stage)
        self.leg_no = (self.leg_no + 1) & 0xFF
        await self._post_mbox(f"{dest.name}_drain{attempt}", dest.load_addr | LOOP_SEL)
        got = await self._await_word(self.leg_no, f"{dest.name} drain {attempt}")
        assert got & 0xFF == LOOP_MARK, (
            f"KM image marker FAIL: word0=0x{got:08x} (want low byte 0x{LOOP_MARK:02x})"
        )

        start = len(trace.ar)
        for _ in range(_MAX_ISO_CYCLES):
            if len(trace.ar) - start > _DRAIN_WARM_AR and trace.r and trace.r[-1][0] > trace.ar[-2]:
                break
            await RisingEdge(dut.clk_i)
        ars = trace.ar[start:]
        assert len(ars) > _DRAIN_WARM_AR, (
            f"drain {dest.name}: {len(ars)} AR handshakes on stage {dest.stage} within "
            f"{_MAX_ISO_CYCLES} clocks of the loop marker; the load loop is not running"
        )
        period = min(b - a for a, b in zip(ars, ars[1:]))
        rs = [next((c for c, _, _ in trace.r if c > a), None) for a in ars[:-1]]
        assert None not in rs, (
            f"drain {dest.name}: AR handshakes {ars} on stage {dest.stage} without their R "
            f"handshakes {[c for c, _, _ in trace.r]}"
        )
        window = min(r - a for a, r in zip(ars, rs))
        if neg:
            # Walk the request one clock per attempt from AR + min window + 1,
            # across a whole loop period.
            phase = (attempt - 1) % period
            target = ars[-1] + window + 1 + phase
        else:
            # Aim the request at an AR handshake + 1 + phase, inside the window
            # and, where the window allows it, two clocks or more before the R.
            phase = rng.randrange(max(1, window - 2))
            target = ars[-1] + 1 + phase
        while target - lat <= trace.cycle + 2:
            target += period
        issue = target - lat
        while trace.cycle < issue:
            await RisingEdge(dut.clk_i)
        issued, measured = await self._drain_reset(trace, want, f"{dest.name}_drain{attempt}", neg)
        return trace, issued, phase, period, window, measured

    async def _drain_legs(self, key_order: list[KmDest]) -> None:
        neg = _NEG_DRAIN in cocotb.plusargs
        if neg:
            self.logger.info(
                "INFO-NEG-CONTROL: +%s aims the KM reset write after an R handshake of the "
                "load loop, before the next AR; CHK-KM-ISO-DRAIN and CHK-KM-RST-ORDER-DRAIN "
                "must fail",
                _NEG_DRAIN,
            )
        rng = SepSeededRng(self.random_seed() ^ _DRAIN_SALT)
        order: list[KmLoadPath] = list(key_order)
        order.insert(rng.randrange(len(order) + 1), EFUSE_PATH)
        self.logger.info("INFO-KM-DRAIN-ORDER: order=%s", [d.name for d in order])
        lat = await self._drain_latency(neg)
        stim_passed: list[str] = []
        for dest in order:
            name = dest.name.upper()
            limit = _DRAIN_ATTEMPTS
            attempt = 0
            while attempt < limit:
                attempt += 1
                trace, issued, phase, period, window, measured = await self._drain_attempt(
                    dest, attempt, rng, lat, neg
                )
                if measured:
                    lat = measured
                if neg and attempt == 1:
                    limit = min(period, _NEG_DRAIN_MAX_ATTEMPTS)
                drained = trace.drained()
                # The Key Manager reset falls one clock after the last path it
                # waits for. A reset that does not wait for this path falls with
                # it still open only when it is the only open path for two clocks.
                # A key path with a two-clock AR-to-R window leaves one. The eFuse
                # path always needs two: its leg is the one that detects such a reset.
                want_open = 2 if dest == EFUSE_PATH or window > 2 else 1
                self.logger.info(
                    "INFO-KM-DRAIN-ATTEMPT: dest=%s attempt=%d write_clock=%d phase=%d "
                    "period=%d window=%d latency=%d req_rise=%s load=%s drained=%s "
                    "only_open_clocks=%d (want >= %d)",
                    dest.name,
                    attempt,
                    issued,
                    phase,
                    period,
                    window,
                    measured,
                    trace.req_rise,
                    trace.candidate(),
                    drained,
                    trace.only_open,
                    want_open,
                )
                if neg:
                    landed = trace.candidate() is not None and not drained
                else:
                    if drained:
                        self._grade_drain(dest, trace)
                    else:
                        self._grade_undrained(name, attempt, trace)
                    landed = drained and trace.only_open >= want_open
                if landed:
                    break
            cand = trace.candidate()
            stim = (
                f"attempt {attempt} phase={phase} period={period} window={window} "
                f"latency={lat}: last AR before the isolate request at clock "
                f"{cand[0] if cand else None}, request at clock {trace.req_rise}, its R at "
                f"clock {cand[1][0] if cand else None}; clocks as the only KM path not isolated="
                f"{trace.only_open} (want >= {want_open})"
            )
            if neg and not landed:
                self.logger.error(
                    "CTRL-MISSING KM-DRAIN-NEG-%s: not reached after %d attempts: %s",
                    name,
                    attempt,
                    stim,
                )
                close_graded_window(self.logger)
                raise AssertionError(f"CTRL-MISSING KM-DRAIN-NEG-{name}: {stim}")
            if neg:
                self.logger.info("INFO-NEG-CONTROL dest=%s: %s", dest.name, stim)
                self._grade_drain(dest, trace)
            else:
                self._grade(
                    landed,
                    f"CTRL-KM-DRAIN-STIM-{name}",
                    stim
                    if landed
                    else f"CTRL-MISSING drain state not reached after {_DRAIN_ATTEMPTS} "
                    f"attempts: {stim}",
                )
                stim_passed.append(f"CTRL-KM-DRAIN-STIM-{name}")
        if neg:
            return
        missing = [c for c in self.drain_stim_evidence if c not in stim_passed]
        self._grade(
            not missing,
            "CTRL-KM-DRAIN-STIM",
            f"stimulus controls graded PASS={stim_passed} missing={missing} (want none)",
        )

    def _grade_undrained(self, name: str, attempt: int, trace: _DrainTrace) -> None:
        """Both drain checks on an attempt with no load open at the request."""
        self._grade(
            trace.xz == 0 and not trace.bad_term(),
            f"CHK-KM-ISO-DRAIN-{name}",
            f"attempt {attempt}, no load open at the request: {trace.isolated_r_count()} R "
            f"handshakes while isolated, not SLVERR={trace.bad_term()} (want none); "
            f"unknown_clocks={trace.xz}",
        )
        at_fall = "none" if trace.iso_at_fall is None else f"0x{trace.iso_at_fall:04x}"
        self._grade(
            trace.iso_at_fall == KM_DOMAIN_MASK and trace.req_seen == KM_DOMAIN_MASK,
            f"CHK-KM-RST-ORDER-DRAIN-{name}",
            f"attempt {attempt}, no load open at the request: km_gated_rst_n fell at clock "
            f"{trace.fall} with KM paths isolated={at_fall} (want 0x{KM_DOMAIN_MASK:04x}); "
            f"KM isolate requests seen=0x{trace.req_seen:04x} (want 0x{KM_DOMAIN_MASK:04x})",
        )

    def _grade_drain(self, dest: KmLoadPath, trace: _DrainTrace) -> None:
        """Grade both drain checks on the last load accepted before the request.

        Both lines are logged before a failure ends the leaf.
        """
        name = dest.name.upper()
        st = dest.stage
        req = trace.req_rise
        cand = trace.candidate()
        ar, (r_cyc, rresp, r_iso) = cand if cand else (None, (None, None, None))
        x_rise = trace.iso_rise.get(st)
        r_count = trace.r_count()
        others = {p: trace.iso_rise.get(s) for p, s in zip(KM_DOMAIN_PATHS, KM_STAGES) if s != st}
        open_load = trace.drained()
        last = x_rise is not None and all(c is not None and c < x_rise for c in others.values())
        ok_drain = (
            open_load
            and trace.xz == 0
            and r_count == 1
            and rresp == RESP_OKAY
            and r_iso == 0
            and x_rise is not None
            and x_rise > r_cyc
            and not trace.bad_term()
        )
        ok_order = (
            open_load
            and r_cyc is not None
            and trace.fall > r_cyc
            and trace.iso_at_fall == KM_DOMAIN_MASK
            and trace.req_seen == KM_DOMAIN_MASK
        )
        lines = (
            (
                ok_drain,
                f"CHK-KM-ISO-DRAIN-{name}",
                f"stage {st}: AR at clock {ar} before the KM isolate request at clock {req}; "
                f"its R at clock {r_cyc} (want > {req}) resp="
                f"{None if rresp is None else _resp_name(rresp)} (want OKAY) isolated={r_iso} "
                f"(want 0); r_count={r_count} (want 1); stage isolated at clock {x_rise} "
                f"(want > {r_cyc}); {trace.isolated_r_count()} R handshakes while isolated, not "
                f"SLVERR={trace.bad_term()} (want none); "
                f"open_at_request={open_load}; unknown_clocks={trace.xz}",
            ),
            (
                ok_order,
                f"CHK-KM-RST-ORDER-DRAIN-{name}",
                f"km_gated_rst_n fell at clock {trace.fall} (want > the R at {r_cyc}, itself > "
                f"request at {req}) with KM paths isolated=0x{trace.iso_at_fall:04x} (want "
                f"0x{KM_DOMAIN_MASK:04x}); KM isolate requests seen=0x{trace.req_seen:04x} "
                f"(want 0x{KM_DOMAIN_MASK:04x})",
            ),
        )
        for ok, chk, detail in lines:
            if ok:
                self.logger.info("%s PASS: %s", chk, detail)
            else:
                self.logger.error("%s FAIL: %s", chk, detail)
        # reset_controller.adoc:139-146 states no request timing across the
        # domain's paths and no time by which an idle path reports isolated, so
        # the order of the isolated reports is a reach condition of the
        # stimulus (CTRL-KM-DRAIN-STIM), not a graded design rule.
        self.logger.info(
            "INFO-KM-ISO-DRAIN-ORDER-%s: stage %d isolated at clock %s chk=CHK-KM-ISO-DRAIN-%s; "
            "other KM paths isolated at %s; isolated_last=%s; the spec states no order of the "
            "isolated reports across the domain's paths",
            name,
            st,
            x_rise,
            name,
            others,
            int(last),
        )
        self.logger.info(
            "INFO-KM-DRAIN-TERM: dest=%s later R handshakes on stage %d (clock, resp, iso)=%s",
            dest.name,
            st,
            [(c, _resp_name(r), i) for c, r, i in trace.r if r_cyc is not None and c > r_cyc],
        )
        failed = [chk for ok, chk, _ in lines if not ok]
        if failed:
            close_graded_window(self.logger)
            raise AssertionError(f"{', '.join(failed)} FAIL")

    async def run_scenario(self) -> None:
        base = self.required_evidence
        self.required_evidence = base + self.drain_evidence
        shard = sep_shard(self, {1: base, 2: self.drain_evidence})
        await self.bring_up_no_cpu()
        await self.start_seq(sep_km_release_seq("km_iso_release"))
        self.rst = SepCryptoResetIso(self)
        self.leg_no = 0

        order = list(DESTS)
        SepSeededRng(self.random_seed()).shuffle(order)
        self.logger.info(
            "INFO-KM-ISO-ORDER: seed=%d order=%s",
            self.random_seed(),
            [d.name for d in order],
        )

        self.tap = _KmBusTap(self)
        self.tap.start()
        failed = True
        try:
            if shard in (None, 1):
                for dest in order:
                    await self._dest_legs(dest)
            if shard in (None, 2):
                await self._drain_legs(order)
            if shard in (None, 1):
                await self._km_reset_leg()
            failed = False
        finally:
            if failed:
                # A failure may resume from ReadOnly, where no value can be written.
                await NextTimeStep()
            self.tap.stop()
            close_graded_window(self.logger)
