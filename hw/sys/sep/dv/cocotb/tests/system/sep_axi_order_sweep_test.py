# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""AXI channel-ordering sweep: every legal AW/W ordering at the s_axi ingress lands.

no_cpu / +skip_fuse_sense. AXI write address and write data are independent
channels with no ordering requirement between them (Arm IHI 0022H, AMBA AXI
and ACE Protocol Specification, A3.3 Relationships between the channels), so all
three orderings are legal stimulus and each must leave the written value in
the addressed register. The orderings are presented at the s_axi fabric
ingress, and the contract is end to end: each one must land at every
write-safe register of every swept block, not only at one scratch word. The
crossbar in front of the block adapters can re-serialize a write (the CSRNG
path delivers W one cycle after AW whatever the master presents), so this
test does not claim that each adapter sees all three orderings. W-first and
same-cycle orderings at an adapter port are covered for the DRBG lane adapter
module by sep_drbg_axil_adapter_port_arbitration_test.

The sweep configures all three orderings at every register the export
establishes as write-safe storage, and crosses them with the 1/2/4-byte sizes
on the scratch words, where a narrow write has no side effect.

CHK-ORDER-LAND: the write lands. The cell primes with the complement first, so
a write that never lands reads back as the prime rather than looking plausible.
This is the class of defect a response check cannot see: an adapter that
latches a pending-write flag on AW accept and reads that flag in the same cycle
the W arrives answers OKAY while dropping the data.

CHK-ORDER-DISPLACE: the NEXT write in the block lands on the register it
addresses. A pending flag left set by the ordering makes the following W
handshake commit to the wrong target, which the land check cannot see because
it reads the register that was written, not the neighbour that was corrupted.

CTRL-ORDER-XSIZE: a coverage control. All nine (ordering x size) cells
produced a data compare, so the ordering axis is crossed with the lane axis and
not only at the bus width. A missing cell fails the test as
CTRL-MISSING ORDER-XSIZE.

CTRL-ORDER-BEAT: a control on the bench's own stimulus, not a check of the DUT. Each profiled write went out on the
pins at the size its cell asked for: one AW with AWADDR at the register, AWLEN 0 and the cell's AWSIZE,
and one W with WLAST and the WSTRB of a narrow transfer at that address
(IHI 0022H A3.4.3). The readback alone cannot tell a 1- or 2-byte write from a
4-byte beat whose WSTRB covers the same lanes, so XSIZE counts only cells that
pass this check. The first BVALID of the write and the RVALID of its readback also
each wait at least the drawn 0 to 2 clocks for READY. AWSIZE and WSTRB are printed on each CTRL-ORDER-STIM line. A
mismatch fails the test as CTRL-MISSING ORDER-BEAT.

CTRL-ORDER-STIM: a control on the bench, not a check of the DUT. The ordering
each cell presented on the bus, read off the AW/W valid assertions, matches the
ordering it requested, and all three orderings were presented. The VALID
signals are driven by the bench's own master, so this line proves the stimulus
reached its case; a mismatch fails the test as CTRL-MISSING ORDER-STIM.

CTRL-BRIDGE-ID-PRIME, CTRL-BRIDGE-ID-DEPTH, CHK-BRIDGE-ID-ORDER: before the
walk, same-ID reads and then same-ID writes on one non-zero ID, held in flight
together through the system-CSR AXI-to-AXI-Lite bridge to distinct primed
SEP_SCRATCH_COLD registers. Each R beat on the pins returns the leg ID and the
primed value of the register named by the AR of the same rank; each B returns
the leg ID after the AW and W of that rank; each register then holds the value
written to it. The depth control requires three requests accepted by the first
response on the pins, and three accepted at the system-CSR AXI-Lite port behind
the bridge by the first response on that port. The leg raises on its first
miss, and the walk does not run.

Before the walk, the s_axi leaf also keeps several requests in flight from two
masters. The SMN inbound master holds its responses at the pins; it reaches the
system CSRs and, through the loopback, every local-crossbar target except CPU
TCM, the reset controller and System Periph (hw/sys/sep/doc/fabric.adoc,
Interconnect). The CPU-LSU master keeps READY high and overlaps its tags:

The CPU-LSU master programs the six m_axi walk windows, the last of them the
whole SEP SRAM, in inbound-filter entries 0 to 5. It closes them again after
the held legs, also when a held leg fails. This set-up CSR traffic uses the bench
default attributes; only the graded LSU accesses of CHK-LSU-COLLIDE carry the
LSU request shape.

CTRL-HELD-RSP-PRIME, CTRL-HELD-RSP-PIN-HOLD, CHK-HELD-RSP: through
inbound-filter allow windows, the SMN inbound master primes words in the DMA
registers, the crypto block, the SPI host and SRAM, then reads them on distinct
IDs with RREADY held low and writes new values on distinct IDs with BREADY held
low. Every two primes, and every two new values, of a target differ on the
software bits both words hold. The pin-hold control requires R (B) VALID seen
with READY low at the m_axi pins, and at least three requests accepted there
before the first response. The floor is a stimulus condition: no SEP document states a depth.
The control does not show that a ready behind the crossbar spill registers
dropped. Every response is OKAY on its own ID, every held read returns the
primed word, and every word then reads back the value written to it.

CTRL-SYSCSR-PRIME, CTRL-SYSCSR-PIN-HOLD, INFO-SYSCSR-AR-STALL,
CHK-SYSCSR-HELD-B: with BREADY held low, six writes on two IDs go to five
SEP_SCRATCH_COLD registers, one of them written twice on one ID, and once three
writes are accepted three reads on distinct IDs go to the other three
registers of the bank. The pin-hold control requires B VALID seen with BREADY
low at the m_axi pins, and at least three AW, which hold both writes to the
register written twice, and three AR accepted there before the first B. Every B and R is OKAY on its ID, the reads return the
primed words, and each written register holds its last write in issue order
(AXI orders same-ID writes, IHI 0022 A6). The INFO line records how many AW
and AR the path accepted and how many R it returned before the first B, and
the AR stall cycles at the master.

CTRL-LSU-COLLIDE-PRIME, CTRL-LSU-PIN-DEPTH, CTRL-LSU-SHAPE, CHK-LSU-COLLIDE:
the CPU-LSU master, with RREADY and BREADY held high and only the LSU request
shape (one beat, AxPROT 0b001, AxCACHE 0b0000, AxREGION address bits [31:28],
SEP source ID, tags 0..3), sends four tags per round to SW_RESET_N and to
scratch, DMA-register and SRAM words at once. A write in a round with one
SW_RESET_N access flips its HMAC reset bit
(hw/sys/sep/doc/reset_controller.adoc, SW_RESET_N fields), and no other access
of the leg goes to HMAC; with two accesses in the round a write keeps the held
value, because AXI does not order a read against a write. The first round flips
the bit on every seed. Each round is followed by a round that reads its four
words on the same tags, so every write is read back before the next write to
its word. After the rounds SW_RESET_N is restored to its RDL reset value and
read back. Every response is OKAY on its tag, every read returns the modelled
word, the pin-depth control requires all four tags of every round in flight at
the s_axi pins, and the shape control requires each AR, AW and W handshake of
the rounds at those pins to carry the LSU request shape.

CTRL-COVERAGE: the cell tally is logged, including every cell that could not run
and why. A dropped cell is named rather than absorbed, so partial coverage
never reads as a full sweep.
"""

from __future__ import annotations

import pyuvm
from sep_base_test import sep_base_test
from seq_lib.sep_axi_order_sweep_seq import (
    READY_PRESSURE_SALT,
    S_AXI_CELL_FLOOR,
    SIZE_BYTES,
    WRITE_ORDERS,
    SepAxiOrderSweep,
    SepAxiOrderSweepCfg,
    SepReadyPressure,
    SepReadyPressureCfg,
)


@pyuvm.test()
class sep_axi_order_sweep_test(sep_base_test):
    """Every legal AW/W ordering delivers the write, at every register."""

    SWEEP_BUS = "s_axi"
    CELL_FLOOR = S_AXI_CELL_FLOOR

    async def open_sweep_path(self, cfg: SepAxiOrderSweepCfg) -> None:
        """Make the swept registers reachable from SWEEP_BUS.

        The CPU-LSU splice reaches them already; a bus that is gated opens its
        gate here.
        """

    async def run_ready_pressure(self) -> None:
        """Queue responses in the fabric from the inbound master and the LSU tags."""
        cfg = SepReadyPressureCfg(self.random_seed() ^ READY_PRESSURE_SALT)
        self.logger.info("ready pressure config: %s", cfg.summary())
        legs = SepReadyPressure(self, cfg)
        try:
            await legs.open_inbound()
            for target in cfg.held:
                await legs.run_held_target(target)
            await legs.run_syscsr_held_b()
        finally:
            await legs.close_inbound()
        await legs.run_lsu_collide()

    async def run_scenario(self) -> None:
        cfg = SepAxiOrderSweepCfg(self.random_seed(), bus=self.SWEEP_BUS)
        self.logger.info("order sweep config: %s", cfg.summary())
        await self.bring_up_no_cpu()
        await self.open_sweep_path(cfg)
        sweep = SepAxiOrderSweep(self, bus=self.SWEEP_BUS)
        await sweep.run_same_id_leg(cfg.id_leg)
        if self.SWEEP_BUS == "s_axi":
            await self.run_ready_pressure()

        fails: dict[str, int] = {}
        for cell in cfg.cells:
            miss = await sweep.run_cell(cell)
            if miss is not None:
                rec, msg = miss
                fails[rec] = fails.get(rec, 0) + 1
                self.logger.error("%s FAIL: %s", rec, msg)
            elif cell.key in sweep.dropped:
                self.logger.info(
                    "CHK-ORDER-LAND DROP: %s %dB %s.%s not driven (%s)",
                    cell.order,
                    SIZE_BYTES[cell.size],
                    cell.info.block,
                    cell.info.name,
                    sweep.dropped[cell.key],
                )

        report = sweep.coverage_report(cfg)
        if fails:
            raise AssertionError(
                " ".join(f"{rec} FAIL: {n} cell(s);" for rec, n in sorted(fails.items()))
                + f" a legal channel ordering lost, mis-sized, corrupted or displaced "
                f"the write; coverage {report}"
            )

        compares = sum(sweep.covered.values())
        assert compares == cfg.n_cells(), (
            f"CHK-ORDER-LAND FAIL: {compares} of {cfg.n_cells()} cells "
            f"produced a data compare ({report}); every legal ordering must be "
            "exercised at every swept register, not just the ones that "
            "happened to run"
        )
        assert compares >= self.CELL_FLOOR, (
            f"CTRL-MISSING COVERAGE: the configuration built {compares} cells, below the "
            f"floor of {self.CELL_FLOOR}; a shrinking walk must not pass "
            f"silently ({cfg.summary()})"
        )
        self.logger.info(
            "CHK-ORDER-LAND PASS: %d cell(s) verified across %d block(s)",
            compares,
            len(sweep.blocks_hit),
        )

        beats = sum(sweep.beats.values())
        assert beats == compares, (
            f"CTRL-MISSING ORDER-BEAT: {beats} of {compares} cell(s) had their AW and W "
            f"graded on the pins ({report})"
        )
        self.logger.info(
            "CTRL-ORDER-BEAT PASS: %d cell(s) presented one AW at the cell's AWSIZE "
            "with AWLEN 0 and one W with WLAST and the narrow-transfer WSTRB, by size %s; "
            "drawn stall seen on B in %d and on R in %d cell(s)",
            beats,
            " ".join(f"{k}B={v}" for k, v in sorted(sweep.beats.items())),
            sweep.stalled["b"],
            sweep.stalled["r"],
        )

        missing_cross = cfg.cross_cells() - set(sweep.cross_covered)
        assert not missing_cross, (
            f"CTRL-MISSING ORDER-XSIZE: {sorted(missing_cross)} produced no data "
            f"compare ({report}); the ordering axis is not crossed with size"
        )
        self.logger.info(
            "CTRL-ORDER-XSIZE PASS: %d/%d (ordering x size) cell(s) verified",
            len(sweep.cross_covered),
            len(cfg.cross_cells()),
        )

        # The displacement check needs a second register in the block to
        # write; a cell in a single-register block proves the land contract
        # alone. Every cell that CAN carry the check must have completed it,
        # so the count is compared against the configured total rather than
        # merely being non-zero.
        assert sweep.witnessed == cfg.n_witnessed(), (
            f"CHK-ORDER-DISPLACE FAIL: {sweep.witnessed} of "
            f"{cfg.n_witnessed()} cell(s) completed a follow-on write; the "
            f"displaced-write contract was not tested where it could be "
            f"({report})"
        )
        self.logger.info(
            "CHK-ORDER-DISPLACE PASS: %d follow-on write(s) landed on the register they addressed",
            sweep.witnessed,
        )

        # CTRL-ORDER-STIM: the ordering each cell PRESENTED on the bus, read
        # off the AW/W valid assertions rather than taken from the profile
        # that was requested. run_cell fails a cell whose presentation does
        # not match, so reaching here means all three orderings were driven.
        want = {o for o, _a, _w in WRITE_ORDERS}
        assert set(sweep.stim_seen) == want, (
            f"CTRL-MISSING ORDER-STIM: presented {sorted(sweep.stim_seen)}, expected {sorted(want)}"
        )
        self.logger.info(
            "CTRL-ORDER-STIM PASS: presented %s; slave handshake %s",
            " ".join(f"{k}={v}" for k, v in sorted(sweep.stim_seen.items())),
            " ".join(f"{k}={v}" for k, v in sorted(sweep.hs_seen.items())),
        )

        self.logger.info(
            "CTRL-COVERAGE PASS: %d cell(s) run, at or above the floor of %d",
            compares,
            self.CELL_FLOOR,
        )
        self.logger.info("CTRL-COVERAGE: %s", report)
        self.logger.info(
            "CTRL-RANDCFG PASS: %d/%d cells from seed %d", compares, cfg.n_cells(), cfg.seed
        )
