# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Live local-master alias-remap offset on a real CPU-LSU beat.

RANDCFG. Distinct from the CPU high-alias window
(``sep_cpu_ifu_lsu_alias_remap_matrix_test``). Scope is the sixteen
programmable remap regions ahead of the system-peripherals routing
(``hw/sys/sep/doc/fabric.adoc``, "Address Remapping"). CSR R/W stays on
``sep_fabric_remap_filter_csr_bank_test``. This vehicle programs one
region and proves the offset in both directions: an aliased write moves
the identity ``CLOCK_GATE_CTRL`` readback from a parked value to the
marker, and an aliased read follows a later identity-only write.

CHK-VALID-GATE covers the enable. ``fabric.adoc`` ("Address Remapping")
states that an invalid remap entry behaves as a transparent pass-through,
so a window whose bounds and offset are programmed with the valid bit
clear must leave the beat at the address the master issued. Programming
the window and clearing only the enable is what separates a working gate
from an address that was never in range. Before the region is programmed
the source word gets a seeded sentinel, read back on CTRL-VALID-GATE-SRC,
and the gated read must return it. The PR-OUT tap shows that the
gated read puts no AR on the outbound port, and that a read of an
SMU-aperture word behind an enabled outbound filter pair, in the same tap
window after the gated read, puts exactly one AR at that address on the port
(CTRL-VALID-GATE-LOCAL).

The cacheable flag that ``fabric.adoc`` lists per region is not checked
here: this bench has no observable on the outbound cache bits.

INFO-DBG-AR logs ``ext_debug_bus_o[207:192]`` after reads in two regions with
the write held, and after a write in the second region, without a verdict: no
document or RDL defines what the debug bus carries in that lane.

no_cpu, +skip_fuse_sense: the remapper does not depend on sense.
"""

from __future__ import annotations

import cocotb
import pyuvm
from env.sep_fabric_tap import SepFabricTap
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from seq_lib.sep_fabric_csr_bank_seq import (
    FILTER_START_ADDR,
    FILTER_STRIDE,
    OUTFILT_BASE,
    OUTFILT_ENTRIES,
)
from seq_lib.sep_fabric_filter_bank_seq import SMU_PAGE, SMU_PAGE_WORD, SepFilterBank
from seq_lib.sep_fabric_local_alias_seq import (
    N_REGIONS,
    PAGE,
    SepLocalAlias,
    SepLocalAliasCfg,
    alias_probe_seq,
)

DBG_LANE_LSB = 192
DBG_LANE_MSB = 207
# Salt of the sentinel stream, so the sentinel draw moves no SepLocalAliasCfg draw.
_SRC_SALT = 0x5A1C_0008


def out_pair(addr: int) -> tuple[int, int]:
    """The first two outbound filter entries whose registers do not hold ``addr``.

    They are opened over the SMU page for the PR-OUT liveness read; the gated
    read of ``addr`` must see the value the source page held before.
    """
    free = [i for i in range(OUTFILT_ENTRIES) if (addr - OUTFILT_BASE) // FILTER_STRIDE != i]
    return free[0], free[1]


@pyuvm.test()
class sep_fabric_local_alias_datapath_test(sep_base_test):
    """Programmed region translates a live beat by the programmed offset."""

    async def run_scenario(self) -> None:
        cfg = SepLocalAliasCfg(self.random_seed())
        self.logger.info("local-alias datapath: %s", cfg.summary())
        await self.bring_up_no_cpu()

        alias = SepLocalAlias(self)
        src_pre = await self._stage_source(alias, cfg)
        await alias._wr(cfg.expect_addr, cfg.marker)
        identity = alias_probe_seq(cfg.expect_addr)
        await self.start_seq(identity)
        assert identity.resp_ok, f"identity dest 0x{cfg.expect_addr:08x} resp not OKAY"
        dest_data = identity.rdata & 0xFFFF_FFFF
        assert dest_data == cfg.marker, (
            f"CLOCK_GATE_CTRL wrote 0x{cfg.marker:08x} read 0x{dest_data:08x}"
        )
        assert src_pre != dest_data, (
            f"CHK-OFFSET FAIL: source 0x{cfg.access_addr:08x}=0x{src_pre:08x} "
            f"already equals dest 0x{cfg.expect_addr:08x} -- vacuous"
        )
        await self._park(alias, cfg)

        await alias.program(cfg)

        await alias._wr(cfg.access_addr, cfg.marker)

        await self._check_landed(cfg)

        hit = alias_probe_seq(cfg.access_addr)
        await self.start_seq(hit)
        assert hit.resp_ok, f"remapped 0x{cfg.access_addr:08x} resp not OKAY"
        got = hit.rdata & 0xFFFF_FFFF
        assert got == dest_data, (
            f"CHK-OFFSET FAIL: access 0x{cfg.access_addr:08x} read "
            f"0x{got:08x} != dest 0x{cfg.expect_addr:08x} "
            f"identity 0x{dest_data:08x}"
        )
        # The aliased read must follow CLOCK_GATE_CTRL when only the identity
        # address changes. A read that lands on the source page or on any
        # other register does not see this identity write.
        await alias._wr(cfg.expect_addr, cfg.parked)
        follow = alias_probe_seq(cfg.access_addr)
        await self.start_seq(follow)
        assert follow.resp_ok, f"remapped 0x{cfg.access_addr:08x} resp not OKAY"
        follow_data = follow.rdata & 0xFFFF_FFFF
        assert follow_data == cfg.parked, (
            f"CHK-OFFSET FAIL: after identity CLOCK_GATE_CTRL was set to "
            f"0x{cfg.parked:08x}, access 0x{cfg.access_addr:08x} read "
            f"0x{follow_data:08x} -- the aliased read does not track CLOCK_GATE_CTRL"
        )
        self.logger.info(
            "CHK-OFFSET PASS: remapped beat -> 0x%08x (aliased read 0x%08x then "
            "0x%08x tracks identity CLOCK_GATE_CTRL across an identity-only write)",
            cfg.expect_addr,
            got,
            follow_data,
        )
        # Restore the marker so the gated leg below compares against a
        # destination value that differs from the source's own value.
        await alias._wr(cfg.expect_addr, cfg.marker)
        restored = alias_probe_seq(cfg.expect_addr)
        await self.start_seq(restored)
        restore = (
            f"addr=0x{cfg.expect_addr:08x} wrote=0x{cfg.marker:08x} "
            f"read=0x{restored.rdata & 0xFFFF_FFFF:08x} resp_ok={int(restored.resp_ok)}"
        )
        # Same text as SepChkLog.ctrl(): CHK-VALID-GATE needs the destination
        # at the marker, which differs from src_pre, so a missing restore fails
        # the leaf.
        if (restored.rdata & 0xFFFF_FFFF) != cfg.marker:
            self.logger.error("CTRL-MISSING VALID-GATE-RESTORE: %s", restore)
            raise AssertionError(f"CTRL-MISSING VALID-GATE-RESTORE: {restore}")
        self.logger.info("CTRL-VALID-GATE-RESTORE seen: %s", restore)
        # Same window, enable cleared: the beat must stay where it was issued.
        # src_pre is the seeded sentinel staged in the source word
        # (CTRL-VALID-GATE-SRC), and the vacuity guard above proved it differs
        # from the marker the destination now holds, so this compare fails if
        # the remap ignores the valid bit or sends the beat to another word.
        await alias.program(cfg, valid=False)
        outf = SepFilterBank(self, "out")
        pair = out_pair(cfg.access_addr)
        await outf.program_pair(pair, SMU_PAGE, SMU_PAGE + 0xFFF)
        out = SepFabricTap("PR-OUT").start()
        out_mark = out.mark()
        gated = alias_probe_seq(cfg.access_addr)
        await self.start_seq(gated)
        out_ars = out.since(out_mark, "ar")
        live_mark = out.mark()
        live = alias_probe_seq(SMU_PAGE_WORD)
        await self.start_seq(live)
        live_ars = out.since(live_mark, "ar")
        await out.stop()
        for idx in pair:
            await outf.restore_reset(idx)
        local = (
            f"addr=0x{cfg.access_addr:08x} pr_out_ar={len(out_ars)} "
            f"[{' '.join(b.fmt() for b in out_ars)}] "
            f"live_addr=0x{SMU_PAGE_WORD:x} live_ar={len(live_ars)} "
            f"[{' '.join(b.fmt() for b in live_ars)}]"
        )
        # Same text as SepChkLog.ctrl(): the outbound responder also answers OKAY
        # with zero, so CHK-VALID-GATE needs the gated read to stay off the
        # outbound port. An AR on PR-OUT fails the leaf. The liveness read in the
        # same window must show its one AR there, so an absence cannot come from
        # a tap that records nothing.
        if out_ars or len(live_ars) != 1 or live_ars[0].addr != SMU_PAGE_WORD:
            self.logger.error("CTRL-MISSING VALID-GATE-LOCAL: %s", local)
            raise AssertionError(f"CTRL-MISSING VALID-GATE-LOCAL: {local}")
        self.logger.info("CTRL-VALID-GATE-LOCAL seen: %s", local)
        assert gated.resp_ok, (
            f"CHK-VALID-GATE FAIL: 0x{cfg.access_addr:08x} resp not OKAY with "
            f"the region programmed and valid clear"
        )
        gated_data = gated.rdata & 0xFFFF_FFFF
        assert gated_data != dest_data, (
            f"CHK-VALID-GATE FAIL: access 0x{cfg.access_addr:08x} read "
            f"0x{gated_data:08x}, the remapped destination value, with "
            f"region {cfg.region} valid clear -- the enable does not gate"
        )
        assert gated_data == src_pre, (
            f"CHK-VALID-GATE FAIL: access 0x{cfg.access_addr:08x} read "
            f"0x{gated_data:08x} != 0x{src_pre:08x} read before the region "
            f"was programmed -- the beat did not pass through unchanged"
        )
        self.logger.info(
            "CHK-VALID-GATE PASS: region %d programmed with valid clear leaves "
            "0x%08x reading 0x%08x, its own value, not the remapped 0x%08x",
            cfg.region,
            cfg.access_addr,
            gated_data,
            dest_data,
        )

        await self._info_dbg_ar(alias, cfg)

        self.logger.info(
            "local-alias config: region=%d of %d src=0x%08x dest=0x%08x seed %d",
            cfg.region,
            N_REGIONS,
            cfg.access_addr,
            cfg.expect_addr,
            cfg.seed,
        )

    async def _stage_source(self, alias: SepLocalAlias, cfg: SepLocalAliasCfg) -> int:
        """Write a seeded sentinel to the source word and read it back (CTRL-VALID-GATE-SRC).

        The source word is the START_ADDR lo word of filter entry 0, which stays
        disabled. The sentinel is a multiple of 8 above 7, so START lies above
        END (reset 7) in another 8-byte granule and the read-back is the
        programmed value (``hw/ip/axi_filter/regs/filter_ctrl.rdl:100-102``).
        CHK-VALID-GATE then needs the gated read to return this sentinel, which
        no other reset-zero word returns.
        """
        if (cfg.access_addr & (PAGE - 1)) != FILTER_START_ADDR:
            raise RuntimeError(
                f"source 0x{cfg.access_addr:08x} is not the START_ADDR lo word of entry 0"
            )
        rng = SepSeededRng(self.random_seed() ^ _SRC_SALT)
        sentinel = cfg.marker
        while sentinel in (cfg.marker, cfg.parked):
            sentinel = rng.randrange(1, 1 << 29) << 3
        await alias._wr(cfg.access_addr, sentinel)
        pre = alias_probe_seq(cfg.access_addr)
        await self.start_seq(pre)
        got = pre.rdata & 0xFFFF_FFFF
        src = (
            f"addr=0x{cfg.access_addr:08x} wrote=0x{sentinel:08x} read=0x{got:08x} "
            f"resp_ok={int(pre.resp_ok)} marker=0x{cfg.marker:08x} parked=0x{cfg.parked:08x}"
        )
        # Same text as SepChkLog.ctrl(): CHK-VALID-GATE grades the gated read
        # against this sentinel, so a missing stage fails the leaf. The
        # sentinel must also differ from both CLOCK_GATE_CTRL values.
        if not (pre.resp_ok and got == sentinel) or got in (cfg.marker, cfg.parked):
            self.logger.error("CTRL-MISSING VALID-GATE-SRC: %s", src)
            raise AssertionError(f"CTRL-MISSING VALID-GATE-SRC: {src}")
        self.logger.info("CTRL-VALID-GATE-SRC seen: %s", src)
        return got

    async def _park(self, alias: SepLocalAlias, cfg: SepLocalAliasCfg) -> None:
        """Park CLOCK_GATE_CTRL at a value other than the marker (CTRL-OFFSET-PARK).

        An aliased write of the marker must then change it, which only a write
        that lands on CLOCK_GATE_CTRL can do.
        """
        await alias._wr(cfg.expect_addr, cfg.parked)
        parked = alias_probe_seq(cfg.expect_addr)
        await self.start_seq(parked)
        park = (
            f"addr=0x{cfg.expect_addr:08x} wrote=0x{cfg.parked:08x} "
            f"read=0x{parked.rdata & 0xFFFF_FFFF:08x} resp_ok={int(parked.resp_ok)}"
        )
        # Same text as SepChkLog.ctrl(): CHK-OFFSET-WRITE needs CLOCK_GATE_CTRL
        # parked away from the marker, so a missing park fails the leaf.
        if not (parked.resp_ok and (parked.rdata & 0xFFFF_FFFF) == cfg.parked):
            self.logger.error("CTRL-MISSING OFFSET-PARK: %s", park)
            raise AssertionError(f"CTRL-MISSING OFFSET-PARK: {park}")
        self.logger.info("CTRL-OFFSET-PARK seen: %s", park)

    async def _check_landed(self, cfg: SepLocalAliasCfg) -> None:
        """CHK-OFFSET-WRITE: the aliased marker write moved identity CLOCK_GATE_CTRL."""
        landed = alias_probe_seq(cfg.expect_addr)
        await self.start_seq(landed)
        assert landed.resp_ok, f"identity dest 0x{cfg.expect_addr:08x} resp not OKAY"
        landed_data = landed.rdata & 0xFFFF_FFFF
        assert landed_data == cfg.marker, (
            f"CHK-OFFSET-WRITE FAIL: aliased write of 0x{cfg.marker:08x} to "
            f"0x{cfg.access_addr:08x} left identity CLOCK_GATE_CTRL "
            f"0x{cfg.expect_addr:08x} at 0x{landed_data:08x} (parked 0x{cfg.parked:08x}) "
            "-- the write landed somewhere else"
        )
        self.logger.info(
            "CHK-OFFSET-WRITE PASS: aliased write to 0x%08x moved identity "
            "CLOCK_GATE_CTRL 0x%08x from 0x%08x to 0x%08x",
            cfg.access_addr,
            cfg.expect_addr,
            cfg.parked,
            landed_data,
        )

    def _lane(self) -> str:
        """``ext_debug_bus_o[207:192]`` as a bit string, X and Z kept."""
        v = cocotb.top.ext_debug_bus_o.value
        bits = getattr(v, "binstr", None) or str(v)
        return bits[len(bits) - DBG_LANE_MSB - 1 : len(bits) - DBG_LANE_LSB]

    async def _info_dbg_ar(self, alias: SepLocalAlias, cfg: SepLocalAliasCfg) -> None:
        """INFO-DBG-AR: the lane after reads in two regions and after a write."""
        sib = SepLocalAliasCfg(cfg.seed, sibling_of=cfg)
        self.logger.info("local-alias debug: second window %s", sib.summary())
        await alias.program(cfg)
        sib_pre = alias_probe_seq(sib.access_addr)
        await self.start_seq(sib_pre)
        sib_own = (
            f"region={sib.region} addr=0x{sib.access_addr:08x} "
            f"read=0x{sib_pre.rdata & 0xFFFF_FFFF:08x} marker=0x{cfg.marker:08x} "
            f"resp_ok={int(sib_pre.resp_ok)}"
        )
        # Same text as SepChkLog.ctrl(): the second-region CHK-OFFSET needs the
        # source page's own value to differ from the marker, so a missing
        # precondition fails the leaf.
        if not (sib_pre.resp_ok and (sib_pre.rdata & 0xFFFF_FFFF) != cfg.marker):
            self.logger.error("CTRL-MISSING OFFSET-SIB-OWN: %s", sib_own)
            raise AssertionError(f"CTRL-MISSING OFFSET-SIB-OWN: {sib_own}")
        self.logger.info("CTRL-OFFSET-SIB-OWN seen: %s", sib_own)
        await alias.program(sib)
        # One write in region cfg.region, then reads in two different regions
        # with no write in between. The write must move CLOCK_GATE_CTRL from
        # the parked value, which a write that passes through to the source
        # page does not do.
        await self._park(alias, cfg)
        await alias._wr(cfg.access_addr, cfg.marker)
        await self._check_landed(cfg)
        lanes = []
        for c in (cfg, sib):
            rd = alias_probe_seq(c.access_addr)
            await self.start_seq(rd)
            assert rd.resp_ok, f"CHK-OFFSET FAIL: remapped 0x{c.access_addr:08x} resp not OKAY"
            assert (rd.rdata & 0xFFFF_FFFF) == cfg.marker, (
                f"CHK-OFFSET FAIL: region {c.region} read 0x{rd.rdata & 0xFFFF_FFFF:08x} "
                f"!= marker 0x{cfg.marker:08x} -- the read did not hit its window"
            )
            self.logger.info(
                "CHK-OFFSET PASS: region %d read 0x%08x returns marker 0x%08x of "
                "CLOCK_GATE_CTRL 0x%08x",
                c.region,
                c.access_addr,
                rd.rdata & 0xFFFF_FFFF,
                c.expect_addr,
            )
            lanes.append(self._lane())
        # The second-region read must follow CLOCK_GATE_CTRL when only the
        # identity address changes, as the first region's CHK-OFFSET does: a
        # read that lands on another word reading the marker does not see it.
        await alias._wr(cfg.expect_addr, cfg.parked)
        follow = alias_probe_seq(sib.access_addr)
        await self.start_seq(follow)
        assert follow.resp_ok, f"CHK-OFFSET FAIL: remapped 0x{sib.access_addr:08x} resp not OKAY"
        follow_data = follow.rdata & 0xFFFF_FFFF
        assert follow_data == cfg.parked, (
            f"CHK-OFFSET FAIL: after identity CLOCK_GATE_CTRL was set to 0x{cfg.parked:08x}, "
            f"region {sib.region} read 0x{sib.access_addr:08x} returned 0x{follow_data:08x} "
            f"-- the aliased read does not track CLOCK_GATE_CTRL"
        )
        self.logger.info(
            "CHK-OFFSET PASS: region %d read 0x%08x tracks identity CLOCK_GATE_CTRL 0x%08x "
            "across an identity-only write (0x%08x then 0x%08x)",
            sib.region,
            sib.access_addr,
            sib.expect_addr,
            cfg.marker,
            follow_data,
        )
        await alias._wr(sib.access_addr, cfg.marker)
        rd = alias_probe_seq(sib.access_addr)
        await self.start_seq(rd)
        assert rd.resp_ok, f"CHK-OFFSET FAIL: remapped 0x{sib.access_addr:08x} resp not OKAY"
        self.logger.info(
            "INFO-DBG-AR: write region=%d read region=%d lane=%s read region=%d lane=%s "
            "write region=%d read region=%d lane=%s",
            cfg.region,
            cfg.region,
            lanes[0],
            sib.region,
            lanes[1],
            sib.region,
            sib.region,
            self._lane(),
        )
