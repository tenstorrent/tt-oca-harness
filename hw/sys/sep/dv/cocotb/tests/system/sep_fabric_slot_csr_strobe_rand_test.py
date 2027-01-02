# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Byte strobes, access sizes, back-pressure and locks on every fabric slot.

RANDOMIZED. Covers all 96 slots of the System-block fabric banks on the
CPU-LSU AXI master: 16 alias-remap regions, 16 AP and 16 STEE output-remap
regions, 32 outbound and 16 inbound filter entries. Each slot is its own
register block behind its own AXI-Lite port. The expected value of every
register comes from the generated register-header field metadata (access, reset,
write-once-set); see ``seq_lib.sep_fabric_slot_csr_strobe_seq``.

Checkers:
  CHK-SLOT-RESET   every register reads its RDL reset value, as a 64-bit
                   access and as one 32-bit word.
  CHK-SLOT-STROBE  per register, one 64-bit write, one write per byte lane and
                   two 16/32-bit writes, in seeded order with seeded data and
                   seeded fill on every inactive lane. Each write lands on
                   exactly its enabled lanes of writable fields; read-only and
                   reserved bits keep their RDL value; a filter START/END pair
                   in one granule reads back widened to it. The fill is
                   counted on the s_axi pins and at the W port of each slot
                   register block (tb_top.sv fabric_slot_w_*): the two counts
                   match, and every slot's block saw fill. Before its plan,
                   each FILTER_CONFIG takes a 64-bit write that sets every
                   writable bit except locked, then a write of 0 to lane 2 alone with 1 on
                   every inactive lane: only lane 2 clears.
  CHK-SLOT-PIPE    per slot, a write and a read issued together on s_axi: once
                   with BREADY and RREADY held, once with W ahead of AW. On the
                   s_axi pins, both are accepted and unanswered in one cycle;
                   the held B and R wait on READY; W leads AW. Both answer
                   OKAY, the read returns the half the write did not strobe,
                   and the write lands. Overlap at the slot's own port is not
                   claimed: the AXI-Lite demux in front of each slot holds one
                   transaction per direction and forwards W only after its AW.
  CHK-SLOT-COLLIDE per slot, a primer read (then, separately, a primer write)
                   and a write of one register's low word with a read of its
                   high word issued 0, +1, -1, ... +/-12 clocks apart, until
                   the slot register block's ARREADY (after the primer read)
                   or WREADY (after the primer write) has been low
                   (tb_top.sv fabric_slot_*_stall_seen_o). Every primer and
                   pair answers OKAY, the read returns the model value of the
                   half the write does not strobe, and the register then reads
                   its model value. CTRL-SLOT-COLLIDE: both flags were 0 before
                   the sweep, and every slot set both.
  CHK-SLOT-LOCK    every filter entry is locked by a write that strobes
                   FILTER_CONFIG.locked; then seeded writes to FILTER_CONFIG,
                   START_ADDR and END_ADDR, one more write to START_ADDR and
                   one to END_ADDR, each chosen to move the entry if it were
                   taken, and a write of 0 to the lock bit, leave the entry
                   unchanged. Each of those writes completes SLVERR
                   (hw/ip/axi_filter/regs/filter_ctrl.rdl:79-84 locked). Each
                   refused register write is framed by a whole-register read
                   before it, and a read of exactly its written lanes and a
                   whole read of every register of the entry after it, all
                   equal to the model; every entry has one passing refused
                   START_ADDR and one END_ADDR write.
  CHK-SLOT-HOLE    per filter entry, a read, a 32-bit write and a read of a
                   drawn half of the unused word after END_ADDR, once before
                   the lock and once after it. Unlocked: every access answers
                   the filter row's Hole in Extent cell
                   (hw/sys/sep/regs/gen/adoc/memory_map.adoc:70-71, OKAY, read
                   data 0x0). Locked: the write answers SLVERR
                   (hw/ip/axi_filter/doc/index.adoc:158-162) and the reads the
                   same cell. Every register of the entry then reads its model
                   value, so a write that aliased onto a register fails.
  CHK-SLOT-FINAL   every register of every slot still holds its model value.
  CHK-SLOT-COLDRST after CHK-SLOT-FINAL, with every filter entry locked and at
                   least one register away from reset, an rst_ni pulse holds
                   sep_reset_n low; then every register of every slot reads its
                   RDL reset, as a 64-bit access and as one 32-bit word, and
                   every lock reads 0. sep_reset_n resets the system
                   peripherals (hw/sys/sep/doc/clk_rst.adoc:58), and the slots
                   are system CSR registers.

Logged, not graded: after the cold-reset leg, a read and a write of drawn writable
registers of the alias and output-remap slots carry a drawn AxPROT and an
AxCACHE other than the VIP default 0b0011, on a seeded stream of their own so
the sweep draws keep their values. No specification states an AxPROT or AxCACHE
rule at these registers. CTRL-SLOT-PROT: the s_axi handshake of each access
carried the drawn AxPROT and AxCACHE. INFO-SLOT-PROT: the response of each access
and the value a read with the default attributes returns after the write.

Logged, not graded: last, two inbound entries admit the slot registers to the
SMN-inbound master (m_axi). On every slot, one writable register takes an 8-byte
read and then a write of the read data, once with AxPROT 0b110 and once with
0b011; then every other filter entry is locked over s_axi and its FILTER_CONFIG
takes the same accesses. No specification states an AxPROT[0] or AxPROT[2] rule
at these registers. CTRL-SLOT-SIPROT: each m_axi handshake carried its AxPROT,
each access answered in the bounded wait, and each write to an unlocked slot made
one W beat at the slot register-block ports. INFO-SLOT-SIPROT: each response and
read datum. CHK-SLOT-SILOCK (graded): the FILTER_CONFIG of each locked entry reads
back its model value after the two m_axi writes of that value with the lowest
writable bit inverted, and each of those writes answers SLVERR
(hw/ip/axi_filter/regs/filter_ctrl.rdl:79-84 locked).

FCOV: owner window of this leaf (sep_filter_match_cg.cp_locked_range_write)
opens for one refused START_ADDR, END_ADDR or unused-word write and the reads
after it at a time, after the read before it matched the model. The held
cell samples on the pass label slot_lock_pass, raised only after the read-back
of the written lanes and the whole read of every register of the entry passed;
the window closes at the first mismatch, which drops it; see
seq_lib.sep_fabric_slot_csr_strobe_seq. After the first recorded mismatch no
window opens again.

Lock-race leaf (+sep_slot_leg=lockrace) runs only this leg, on a fresh
bring-up with every slot at reset:
  CHK-SLOT-LOCKRACE on the SMN-inbound master (m_axi), through two drawn
                   inbound entries that admit the filter registers. Per
                   filter entry other than the two admitting entries, a write
                   to END_ADDR that changes the entry completes OKAY and
                   lands. Then a 32-bit write that sets FILTER_CONFIG.locked
                   and, on the same AXI ID, a write of the FILTER_CONFIG low
                   word that moves group_id (the locked lane not strobed) and
                   a write that would move START_ADDR: the
                   lock write's W is held a drawn number of cycles, and the
                   m_axi pins show both later AWs accepted before it. The lock
                   write completes OKAY. The writes carry AWCACHE 0b0000
                   (Device), and Device writes with one ID to one subordinate
                   keep their issue order whatever their addresses (Arm IHI
                   0022E, A4.3.2, A6.2, A6.4 and Table A6-1), so both later
                   writes are subsequent to it: each completes SLVERR
                   and the entry is unchanged
                   (hw/ip/axi_filter/regs/filter_ctrl.rdl:80-84 locked;
                   hw/ip/axi_filter/doc/index.adoc:155-162). Every register
                   of the entry then reads its model value.

no_cpu / +skip_fuse_sense.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_fcov_gate import close_graded_window, set_open_value_leg_pass
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_fabric_slot_csr_strobe_seq import (
    RANGE_REGS,
    RESP_DECERR,
    RESP_NAME,
    RESP_OKAY,
    RESP_SLVERR,
    Access,
    SepFabricSlotCsrStrobe,
)

TEST = "sep_fabric_slot_csr_strobe_rand_test"
# Seeded stream of the drawn-attribute accesses.
_PROT_SALT = 0x5107_9907
PROT_REGS = 4
# AxCACHE the VIP drives when a sequence names none (env/sep_axi_agent.py).
VIP_CACHE = 0b0011
# AxPROT pairs of the SMN-inbound accesses: bit 1 at the allow_ns of the
# admitting entries, bits 0 and 2 each 0 in one access and 1 in the other.
SI_PROTS = (0b110, 0b011)
# The two inbound entries that admit the slot registers to m_axi.
SI_ADMIT_SLOTS = (14, 15)
# +sep_slot_leg value that selects the lock-race leaf.
LOCKRACE_LEG = "lockrace"
SWEEP_EVIDENCE = (
    "CHK-SLOT-RESET",
    "CHK-SLOT-STROBE",
    "CHK-SLOT-PIPE",
    "CHK-SLOT-COLLIDE",
    "CHK-SLOT-LOCK",
    "CHK-SLOT-HOLE",
    "CHK-SLOT-FINAL",
    "CHK-SLOT-COLDRST",
    "CHK-SLOT-SILOCK",
)


async def _capture_si_prot(channel: str) -> int:
    """AxPROT of the next ``channel`` handshake on the m_axi pins."""
    dut = cocotb.top
    valid = getattr(dut, f"m_axi_{channel}valid")
    ready = getattr(dut, f"m_axi_{channel}ready")
    prot = getattr(dut, f"m_axi_{channel}prot")
    while True:
        await RisingEdge(dut.clk_i)
        if valid.value == 1 and ready.value == 1:
            return int(prot.value)


async def _capture_attrs(channel: str) -> tuple[int, int]:
    """(AxPROT, AxCACHE) of the next ``channel`` handshake on the s_axi pins."""
    dut = cocotb.top
    valid = getattr(dut, f"s_axi_{channel}valid")
    ready = getattr(dut, f"s_axi_{channel}ready")
    prot = getattr(dut, f"s_axi_{channel}prot")
    cache = getattr(dut, f"s_axi_{channel}cache")
    while True:
        await RisingEdge(dut.clk_i)
        if valid.value == 1 and ready.value == 1:
            return int(prot.value), int(cache.value)


@pyuvm.test()
class sep_fabric_slot_csr_strobe_rand_test(sep_base_test):
    """Strobe, size, pipeline and lock sweep over every fabric remap/filter slot.

    RANDOMIZED (SepSeededRng): slot and register order, access offsets and
    sizes, write data, inactive-lane fill, response-channel hold lengths, the
    W-ahead-of-AW gap, and the lock-race entries, writes and W hold. The
    strobe, lock, pipeline, cold-reset and lock-race contracts are fixed.
    """

    @property
    def required_evidence(self) -> tuple[str, ...]:
        if self._leg() == LOCKRACE_LEG:
            return ("CHK-SLOT-LOCKRACE",)
        return SWEEP_EVIDENCE

    @staticmethod
    def _leg() -> str:
        return cocotb.plusargs.get("sep_slot_leg", "")

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        await self.bring_up_no_cpu()
        sweep = SepFabricSlotCsrStrobe(self, seed)
        sweep.graded_owner = TEST
        n_regs = len(sweep.regs)
        self.logger.info(
            "slot sweep seed=%d: %d slots, %d registers",
            seed,
            len(sweep.slots),
            n_regs,
        )
        try:
            if self._leg() == LOCKRACE_LEG:
                await self._lock_race_leg(sweep)
            else:
                await self._run(sweep, n_regs)
        finally:
            close_graded_window(self.logger)
            sweep.restore_w_channel()

    def _slot_fill_verdict(self, sweep: SepFabricSlotCsrStrobe, st) -> None:
        """The fill seen on s_axi reaches the W port of every slot register block."""
        b_beats, b_fill, b_seen = sweep.slot_probe_before
        a_beats, a_fill, a_seen = sweep.slot_probe_after
        assert sweep.slot_probe_width == len(sweep.slots), (
            f"CHK-SLOT-STROBE FAIL: fabric_slot_w_fill_seen_o is {sweep.slot_probe_width} "
            f"bits, the register export has {len(sweep.slots)} slots"
        )
        assert b_seen == 0, (
            f"CHK-SLOT-STROBE FAIL: slot fill vector 0x{b_seen:x} before the sweep; "
            "the per-slot result would not be the sweep's own"
        )
        assert a_beats - b_beats == st["w_beats"], (
            f"CHK-SLOT-STROBE FAIL: {a_beats - b_beats} W beats at the slot ports, "
            f"{st['w_beats']} on s_axi"
        )
        assert a_fill - b_fill == st["w_beats_inactive_data"], (
            f"CHK-SLOT-STROBE FAIL: {a_fill - b_fill} W beats with inactive-lane data at "
            f"the slot ports, {st['w_beats_inactive_data']} on s_axi"
        )
        missing = sweep.slots_without_fill()
        assert not missing, (
            f"CHK-SLOT-STROBE FAIL: {len(missing)} slot register block(s) saw no "
            "inactive-lane data: " + ", ".join(missing[:8])
        )

    def _verdict(self, sweep: SepFabricSlotCsrStrobe, chk: str) -> None:
        bad = [m for m in sweep.mismatches if m.startswith(chk)]
        assert not bad, f"{chk} FAIL: {len(bad)} mismatch(es); first: " + "; ".join(bad[:4])

    async def _run(self, sweep: SepFabricSlotCsrStrobe, n_regs: int) -> None:
        st = sweep.stats

        await sweep.reset_walk()
        self._verdict(sweep, "CHK-SLOT-RESET")
        self.logger.info(
            "CHK-SLOT-RESET PASS: %d reads over %d registers returned their RDL reset",
            st["CHK-SLOT-RESET_reads"],
            n_regs,
        )

        await sweep.strobe_sweep()
        self._verdict(sweep, "CHK-SLOT-STROBE")
        assert st["strobe_writes"] == 11 * n_regs, (
            f"CHK-SLOT-STROBE FAIL: {st['strobe_writes']} writes, planned {11 * n_regs}"
        )
        n_filters = sum(1 for s in sweep.slots if s.is_filter)
        assert st["held_lane_writes"] == 2 * n_filters, (
            f"CHK-SLOT-STROBE FAIL: {st['held_lane_writes']} held-lane writes, planned "
            f"{2 * n_filters}"
        )
        assert st["strobe_writes_moved"] and st["inactive_fill_writes"], (
            "CHK-SLOT-STROBE FAIL: no write moved a register, or no inactive-lane fill "
            "differed from the register; the sweep proved nothing"
        )
        assert st["w_beats_inactive_data"], (
            f"CHK-SLOT-STROBE FAIL: none of {st['w_beats']} W beats on s_axi carried data "
            "on an inactive lane; the fill never reached the bus"
        )
        self._slot_fill_verdict(sweep, st)
        b_beats, b_fill, b_seen = sweep.slot_probe_before
        a_beats, a_fill, a_seen = sweep.slot_probe_after
        self.logger.info(
            "CHK-SLOT-STROBE PASS: %d strobed writes and %d held-lane FILTER_CONFIG writes "
            "(%d moved the register, %d carried "
            "inactive-lane fill that differed from it); W beats with inactive-lane data: "
            "%d of %d on s_axi, %d of %d at the slot register-block ports; fill seen at "
            "%d of %d slot ports (vector 0x%024x, 0x%024x before); %d reads matched the "
            "RDL model",
            st["strobe_writes"],
            st["held_lane_writes"],
            st["strobe_writes_moved"],
            st["inactive_fill_writes"],
            st["w_beats_inactive_data"],
            st["w_beats"],
            a_fill - b_fill,
            a_beats - b_beats,
            bin(a_seen).count("1"),
            len(sweep.slots),
            a_seen,
            b_seen,
            st["CHK-SLOT-STROBE_reads"],
        )

        await sweep.pipeline_sweep()
        self._verdict(sweep, "CHK-SLOT-PIPE")
        assert st["pairs"] == 2 * len(sweep.slots), (
            f"CHK-SLOT-PIPE FAIL: {st['pairs']} pairs, planned {2 * len(sweep.slots)}"
        )
        obs = sweep.pipe_obs
        hold = [o for o in obs if o["kind"] == "hold"]
        lead = [o for o in obs if o["kind"] == "w_first"]
        assert len(hold) == len(lead) == len(sweep.slots), (
            f"CHK-SLOT-PIPE FAIL: {len(hold)} hold and {len(lead)} W-first pairs, "
            f"planned {len(sweep.slots)} each"
        )

        def span(vals: list[int]) -> str:
            return f"{min(vals)}..{max(vals)}"

        self.logger.info(
            "CHK-SLOT-PIPE PASS: %d write/read pairs over %d slots answered OKAY with the "
            "model value; on s_axi both were accepted and unanswered for %s cycles; "
            "hold pairs: B waited %s and R waited %s cycles on READY; W-first pairs: "
            "WVALID led AWVALID by %s cycles",
            st["pairs"],
            len(sweep.slots),
            span([o["overlap"] for o in obs]),
            span([o["b_wait"] for o in hold]),
            span([o["r_wait"] for o in hold]),
            span([o["first_aw"] - o["first_w"] for o in lead]),
        )

        await self._collide_leg(sweep)

        await sweep.lock_sweep()
        self._verdict(sweep, "CHK-SLOT-LOCK")
        n_filters = sum(1 for s in sweep.slots if s.is_filter)
        locked = sum(1 for s in sweep.slots if s.locked)
        assert locked == n_filters, f"CHK-SLOT-LOCK FAIL: {locked} of {n_filters} entries locked"
        forced = {name: st[f"forced_kept_{name}"] for name in RANGE_REGS}
        assert all(n == n_filters for n in forced.values()), (
            "CHK-SLOT-LOCK FAIL: passing refused range writes per register "
            + ", ".join(f"{k}={v}" for k, v in forced.items())
            + f"; planned {n_filters} each (one per locked entry)"
        )
        codes = sweep.lock_codes()
        self.logger.info(
            "CHK-SLOT-LOCK locked-entry write responses (each graded SLVERR): %s",
            ", ".join(f"{k}={v}" for k, v in sorted(codes.items())),
        )
        self.logger.info(
            "CHK-SLOT-LOCK PASS: %d filter entries locked; %d writes to locked entries, "
            "each one that would move the entry, and %d writes of 0 to the lock bit "
            "left every entry unchanged; refused "
            "register writes whose written lanes read back unchanged: FILTER_CONFIG=%d "
            "START_ADDR=%d END_ADDR=%d (one START_ADDR and one END_ADDR per entry "
            "forced: %d, %d); %d reads matched the RDL model",
            locked,
            st["locked_writes"],
            st["locked_clear_writes"],
            st["locked_kept_FILTER_CONFIG"],
            st["locked_kept_START_ADDR"],
            st["locked_kept_END_ADDR"],
            forced["START_ADDR"],
            forced["END_ADDR"],
            st["CHK-SLOT-LOCK_reads"],
        )
        self._verdict(sweep, "CHK-SLOT-HOLE")
        holes = (st["hole_unlocked"], st["hole_locked"])
        assert holes == (n_filters, n_filters), (
            f"CHK-SLOT-HOLE FAIL: unused-word legs unlocked={holes[0]} locked={holes[1]}; "
            f"planned {n_filters} each"
        )
        self.logger.info(
            "CHK-SLOT-HOLE PASS: %d filter entries: the unused word after END_ADDR answered "
            "the map's Hole in Extent cell to a read, a write and a read unlocked, and "
            "SLVERR to the write and the cell to both reads locked; %d reads of the entry "
            "registers matched the RDL model",
            n_filters,
            st["CHK-SLOT-HOLE_reads"],
        )

        await sweep.final_walk()
        self._verdict(sweep, "CHK-SLOT-FINAL")
        assert not sweep.mismatches, "unattributed mismatches: " + "; ".join(sweep.mismatches[:4])
        self.logger.info(
            "CHK-SLOT-FINAL PASS: %d registers across %d slots hold their model value",
            n_regs,
            len(sweep.slots),
        )
        await self._cold_reset_leg(sweep, n_regs)
        await self._prot_leg(sweep)
        await self._si_prot_leg(sweep)

    async def _collide_leg(self, sweep: SepFabricSlotCsrStrobe) -> None:
        """CHK-SLOT-COLLIDE and CTRL-SLOT-COLLIDE: see the module docstring."""
        await sweep.collide_sweep()
        self._verdict(sweep, "CHK-SLOT-COLLIDE")
        n = len(sweep.slots)
        before = {k: v for k, v in sweep.collide_before.items() if v}
        missed = [f"{o['slot']}:{o['kind']}" for o in sweep.collide_obs if o["offset"] is None]
        line = (
            f"slots={n} pairs={sweep.stats['collide_pairs']} "
            f"flags_before={ {k: hex(v) for k, v in sweep.collide_before.items()} }"
        )
        assert not before and not missed and len(sweep.collide_obs) == 2 * n, (
            f"CTRL-SLOT-COLLIDE FAIL: {line} records={len(sweep.collide_obs)} "
            f"missed={len(missed)}: " + " ".join(missed[:8])
        )
        offs = {
            kind: [o["offset"] for o in sweep.collide_obs if o["kind"] == kind]
            for kind in ("ar", "w")
        }
        tries = [o["tries"] for o in sweep.collide_obs]
        self.logger.info(
            "CTRL-SLOT-COLLIDE LOG: %s; every slot register block held ARREADY low after a "
            "primer read and WREADY low after a primer write; read-after-write offsets "
            "ar=%d..%d w=%d..%d; tries per flag %d..%d",
            line,
            min(offs["ar"]),
            max(offs["ar"]),
            min(offs["w"]),
            max(offs["w"]),
            min(tries),
            max(tries),
        )
        self.logger.info(
            "CHK-SLOT-COLLIDE PASS: %d write/read pairs over %d slots answered OKAY, each read "
            "returned the model value of the unstrobed half, and %d reads matched the RDL model",
            sweep.stats["collide_pairs"],
            n,
            sweep.stats["CHK-SLOT-COLLIDE_reads"],
        )

    async def _cold_reset_leg(self, sweep: SepFabricSlotCsrStrobe, n_regs: int) -> None:
        """CHK-SLOT-COLDRST: a cold reset returns every slot register, locks included, to reset."""
        n_filters = sum(1 for s in sweep.slots if s.is_filter)
        locked = sum(1 for s in sweep.slots if s.locked)
        held = sweep.reset_models()
        assert held and locked == n_filters, (
            f"CHK-SLOT-COLDRST FAIL: before the reset {len(held)} registers held a value other "
            f"than reset and {locked} of {n_filters} entries were locked; the reset would "
            "restore nothing"
        )
        rst = await self.pulse_rst_ni()
        assert rst["sep_reset_n_at_hold_end"] == 0, (
            "CHK-SLOT-COLDRST FAIL: dbg_sep_reset_n_o read "
            f"{rst['sep_reset_n_at_hold_end']} at the end of the rst_ni hold; the slot "
            "registers were never held in reset"
        )
        await sweep.reset_walk("CHK-SLOT-COLDRST")
        self._verdict(sweep, "CHK-SLOT-COLDRST")
        self.logger.info(
            "CHK-SLOT-COLDRST PASS: after an rst_ni pulse (sep_reset_n released after %d "
            "clocks) %d reads over %d registers returned their RDL reset; before it %d "
            "registers (CHK-SLOT-FINAL readback) held another value and %d of %d filter "
            "entries were locked",
            rst["release_clks"],
            sweep.stats["CHK-SLOT-COLDRST_reads"],
            n_regs,
            len(held),
            locked,
            n_filters,
        )

    async def _lock_race_leg(self, sweep: SepFabricSlotCsrStrobe) -> None:
        """CHK-SLOT-LOCKRACE: writes queued behind the lock write are refused."""
        chk = "CHK-SLOT-LOCKRACE"
        await sweep.lock_race_sweep(chk)
        self._verdict(sweep, chk)
        st = sweep.stats
        n_filters = sum(1 for s in sweep.slots if s.is_filter)
        assert st["race_pairs"] == n_filters and st["race_before"] == n_filters - 2, (
            f"{chk} FAIL: {st['race_pairs']} lock races and {st['race_before']} writes before "
            f"the lock; planned {n_filters} and {n_filters - 2}"
        )
        obs = sweep.race_obs
        holds = [o["hold"] for o in obs]
        leads = [o["lead"] for o in obs]
        self.logger.info(
            "%s PASS: %d filter entries locked on m_axi: %d END_ADDR writes before the lock "
            "answered OKAY and landed; each lock write answered OKAY, and the FILTER_CONFIG "
            "low-word and START_ADDR writes on the same ID behind it each answered SLVERR and "
            "left the entry unchanged; the last AW was accepted %d..%d cycles before the lock "
            "write's W (W held %d..%d cycles); %d reads matched the RDL model",
            chk,
            st["race_pairs"],
            st["race_before"],
            min(leads),
            max(leads),
            min(holds),
            max(holds),
            st[f"{chk}_reads"],
        )

    async def _ungraded(self, reg, op: SepAxiOp, data: int, **kw) -> SepAxiAccessSeq:
        """One 8-byte access whose response the leaf logs, not grades."""
        mon = self.env.axi_monitor
        mon.arm_expected_decerr(1)
        if op is SepAxiOp.READ:
            kw["allow_ungraded_read_resp"] = True
        else:
            kw["allow_unverified_write_resp"] = True
        seq = SepAxiAccessSeq(
            f"slot_prot_{reg.bank}{reg.slot}",
            op=op,
            addr=reg.addr,
            wdata=data,
            length=8,
            size=3,
            **kw,
        )
        await self.start_seq(seq)
        if seq.resp_code != RESP_DECERR:
            mon.release_expected_decerr(1)
        return seq

    async def _prot_leg(self, sweep: SepFabricSlotCsrStrobe) -> None:
        """Drawn AxPROT and AxCACHE on writable alias and output-remap registers."""
        rng = SepSeededRng(self.random_seed() ^ _PROT_SALT)
        pool = [r for s in sweep.slots if not s.is_filter for r in s.regs.values() if r.rw_mask]
        bad = []
        obs = []
        for reg in [rng.choice(pool) for _ in range(PROT_REGS)]:
            # The guarded field (alias region valid) stays 0, so no write
            # remaps the accesses that follow.
            data = rng.getrandbits(64) & reg.rw_mask & ~reg.guard_mask
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                prot = rng.getrandbits(3)
                cache = rng.choice([c for c in range(16) if c != VIP_CACHE])
                cap = cocotb.start_soon(_capture_attrs("ar" if op is SepAxiOp.READ else "aw"))
                seq = await self._ungraded(reg, op, data, prot=prot, attrs={"cache": cache})
                seen = cap.result() if cap.done() else None
                cap.cancel()
                if seen != (prot, cache):
                    bad.append(f"{reg.tag} {op.value} seen={seen} drawn={(prot, cache)}")
                val = f"rdata=0x{seq.rdata:016x}" if op is SepAxiOp.READ else f"wdata=0x{data:016x}"
                obs.append(
                    f"reg={reg.tag} addr=0x{reg.addr:08x} op={op.value} prot=0b{prot:03b} "
                    f"cache=0b{cache:04b} resp={RESP_NAME.get(seq.resp_code, seq.resp_code)} {val}"
                )
            rb = await self._ungraded(reg, SepAxiOp.READ, 0)
            obs.append(
                f"reg={reg.tag} addr=0x{reg.addr:08x} op=readback attrs=default "
                f"resp={RESP_NAME.get(rb.resp_code, rb.resp_code)} rdata=0x{rb.rdata:016x} "
                f"wdata=0x{data:016x}"
            )
        line = f"accesses={2 * PROT_REGS} mismatches={len(bad)}"
        assert not bad, f"CTRL-SLOT-PROT FAIL: {line}: " + "; ".join(bad[:4])
        self.logger.info("CTRL-SLOT-PROT LOG: %s; each handshake carried the drawn attrs", line)
        set_open_value_leg_pass("slot_csr_prot_drawn", self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_open_value_leg_pass(None, self.logger)
        for text in obs:
            self.logger.info("INFO-SLOT-PROT %s", text)

    async def _si_access(self, reg, op: SepAxiOp, prot: int, data: int = 0):
        """One 8-byte m_axi access with ``prot``; returns (result, AxPROT on the pins)."""
        drv = self.env.ext_axi_agent.driver.axi
        cap = cocotb.start_soon(_capture_si_prot("ar" if op is SepAxiOp.READ else "aw"))
        if op is SepAxiOp.READ:
            res = await drv.read_bytes_result(
                reg.addr, 8, size=3, prot=prot, check_response=False, allow_timeout=True
            )
        else:
            res = await drv.write_bytes_result(
                reg.addr,
                data.to_bytes(8, "little"),
                size=3,
                prot=prot,
                check_response=False,
                allow_timeout=True,
            )
        seen = cap.result() if cap.done() else None
        cap.cancel()
        return res, seen

    async def _si_prot_leg(self, sweep: SepFabricSlotCsrStrobe) -> None:
        """SMN-inbound reads and writes with AxPROT[0] and AxPROT[2] at 0 and 1 on every slot.

        CTRL-SLOT-SIPROT: each m_axi handshake carried the access's AxPROT, each
        access answered in the bounded wait, and each write to an unlocked slot
        made one W beat at the slot register-block ports. CHK-SLOT-SILOCK: a
        write to a locked FILTER_CONFIG leaves it unchanged. INFO-SLOT-SIPROT:
        each response and read datum.
        Each locked write must also answer SLVERR.
        """
        chk = "CTRL-SLOT-SIPROT"
        lo = min(r.addr for r in sweep.regs)
        hi = max(r.addr + r.width // 8 for r in sweep.regs) - 1
        infilt = {s.index: s for s in sweep.slots if s.bank == "infilt"}
        admit = [infilt[i] for i in SI_ADMIT_SLOTS]
        for slot in admit:
            await sweep._admit(slot, lo, hi, chk)
        order = [s for s in sweep.slots if s not in admit] + admit
        bad = []
        obs = []
        locks = []
        n_lock_slverr = 0
        for locked in (False, True):
            if locked:
                for slot in order:
                    if not slot.is_filter or slot in admit:
                        continue
                    cfg = slot.regs["FILTER_CONFIG"]
                    lock = cfg.guard_mask | cfg.value
                    resp = await sweep._write(cfg, Access(0, 8), lock, locked=False)
                    cfg.apply_write(0, 8, lock)
                    slot.locked = True
                    locks.append(slot)
                    if resp != RESP_OKAY:
                        bad.append(f"{cfg.tag} lock write resp={RESP_NAME.get(resp, resp)}")
            for slot in locks if locked else order:
                reg = next(r for r in slot.regs.values() if r.writable)
                for prot in SI_PROTS:
                    rd, rd_seen = await self._si_access(reg, SepAxiOp.READ, prot)
                    data = int.from_bytes(rd.data_bytes[:8].ljust(8, b"\0"), "little")
                    beats = sweep._slot_probe()[0]
                    # A locked entry takes a write that would move it if taken.
                    wdata = reg.value ^ (reg.rw_mask & -reg.rw_mask) if locked else data
                    wr, wr_seen = await self._si_access(reg, SepAxiOp.WRITE, prot, wdata)
                    await RisingEdge(cocotb.top.clk_i)
                    w_delta = sweep._slot_probe()[0] - beats
                    for op, res, seen in (("R", rd, rd_seen), ("W", wr, wr_seen)):
                        if res.timed_out or seen != prot:
                            bad.append(
                                f"{reg.tag} {op} prot=0b{prot:03b} seen={seen} "
                                f"timed_out={res.timed_out}"
                            )
                    if not locked and w_delta != 1:
                        bad.append(f"{reg.tag} W prot=0b{prot:03b} slot_w_beats_delta={w_delta}")
                    if locked:
                        if wr.resp == RESP_SLVERR:
                            n_lock_slverr += 1
                        else:
                            sweep.mismatches.append(
                                f"CHK-SLOT-SILOCK {reg.tag} prot=0b{prot:03b} locked write "
                                f"resp={RESP_NAME.get(wr.resp, wr.resp)}, expected SLVERR"
                            )
                    obs.append(
                        f"reg={reg.tag} locked={int(locked)} prot=0b{prot:03b} "
                        f"rd_resp={RESP_NAME.get(rd.resp, rd.resp)} rdata=0x{data:016x} "
                        f"wdata=0x{wdata:016x} "
                        f"wr_resp={RESP_NAME.get(wr.resp, wr.resp)} slot_w_beats_delta={w_delta}"
                    )
                if locked:
                    await sweep._read(reg, Access(0, 8), "CHK-SLOT-SILOCK")
        self._verdict(sweep, chk)
        line = f"slots={len(order)} locked_entries={len(locks)} accesses={len(obs) * 2}"
        assert not bad, f"{chk} FAIL: {line} mismatches={len(bad)}: " + "; ".join(bad[:4])
        self.logger.info("%s LOG: %s; every handshake carried its AxPROT", chk, line)
        self._verdict(sweep, "CHK-SLOT-SILOCK")
        self.logger.info(
            "CHK-SLOT-SILOCK PASS: FILTER_CONFIG of %d locked filter entries kept its model "
            "value after two m_axi writes each; slverr=%d of %d locked writes",
            len(locks),
            n_lock_slverr,
            len(locks) * len(SI_PROTS),
        )
        for text in obs:
            self.logger.info("INFO-SLOT-SIPROT %s", text)
