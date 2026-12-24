# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DATA_CTRL_ENABLE and ACCESS_FILTER cycles on every GPIO_INTF instance.

`smc_gpio_intf_full_sweep_test` reads DATA_CTRL on all GPIO_INTF_NUM instances;
this sequence drives the other two registers of the same block, in both
directions, on every instance. Every graded write strobes the whole register: no
document gives the partial-strobe behaviour of the block. One half-register write
of DATA_CTRL_ENABLE is driven: its response and the word it leaves are logged,
not compared.

DATA_CTRL_ENABLE takes the generic cycle: its three fields are
per-field overrides that route core2pad and the two direction bits from
DATA_CTRL onto the pad. DATA_CTRL keeps its reset word throughout, so the
override window drives the pad with the reset data and direction, and it lasts
from the ones write to the zeros write four accesses later.

ACCESS_FILTER gates the block's own register interface on AxPROT, so the order
of its cycle is what keeps the sequence able to reach the register again:

* `arprot_requirement` is driven first, while both filter enables are still 0
  and nothing is gated;
* the enables are then set in one write that also drops
  `awprot_requirement` to 0, so writes with AxPROT=0 -- every write this
  sequence issues -- stay admissible while the read half is armed at
  AxPROT=7. The armed state carries its own allow and deny read legs, then
  a write with AWPROT=7 that clears `write_filter_enable` and must be
  refused with DECERR, leaving the armed word in place;
* `arprot_requirement` is cleared next, which re-admits AxPROT=0 reads, and
  only then does `awprot_requirement` take the all-ones value, in the same
  write that clears both enables;
* the RDL reset word is restored in a full-width write.

`DATA_CTRL.pad2core` and `DATA_CTRL.lsio_enable` are hardware-driven and are
not written here; `DATA_CTRL` itself is the subject of
`smc_gpio_intf_full_sweep_test`.
"""

from __future__ import annotations

import cocotb
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import gpio_intf_u32
from .smc_regblock_field_sweep_utils import RegInstance, SmcRegblockFieldSweepSeq, reg_instances

_DATA_CTRL_ENABLE = (
    "gpio_intf_wrap/gpio_intf/DATA_CTRL_ENABLE",
    "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_ENABLE_BASE_ADDR",
    "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_ENABLE_NUM",
    "GPIO_INTF_WRAP_GPIO_INTF_{index}__DATA_CTRL_ENABLE_REG_ADDR",
)
_ACCESS_FILTER = (
    "gpio_intf_wrap/gpio_intf/ACCESS_FILTER",
    "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_ACCESS_FILTER_BASE_ADDR",
    "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_ACCESS_FILTER_NUM",
    "GPIO_INTF_WRAP_GPIO_INTF_{index}__ACCESS_FILTER_REG_ADDR",
)

_WRITE_FILTER_ENABLE = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__WRITE_FILTER_ENABLE_bm")
_READ_FILTER_ENABLE = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__READ_FILTER_ENABLE_bm")
_AWPROT_REQUIREMENT = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__AWPROT_REQUIREMENT_bm")
_ARPROT_REQUIREMENT = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__ARPROT_REQUIREMENT_bm")
_ARPROT_SHIFT = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__ARPROT_REQUIREMENT_bp")

_PROT_ALL_ONES = _ARPROT_REQUIREMENT >> _ARPROT_SHIFT
_PROT_ZERO = 0

# DECERR is the response doc/programmer/src/smc-programming.adoc ("Configuring
# Access Filtering") specifies for a transaction whose protection bits do not
# match an armed filter.
_AXI_RESP_DECERR = 3

_ACCESSES_PER_DATA_CTRL_ENABLE = 9
_ACCESSES_PER_ACCESS_FILTER = 14
_ACCESSES_PER_PARTIAL_OBS = 4
# Contract compares per instance: the five reads of the DATA_CTRL_ENABLE cycle
# and the seven admitted reads of the ACCESS_FILTER cycle. Every one of them
# carries a fully predicted word, so the scoreboard books one exact compare
# each, independently of this sequence's own counters.
_PREDICTED_READS_PER_INSTANCE = 12

# Per-instance terms of the CHK-NONVAC fence, after DATA-CTRL-ENABLE-CYCLE.
_INSTANCE_FENCE_TERMS = ("ARMED", "READ-LEGS", "WRITE-DENY", "RESTORE")


class smc_gpio_intf_regblock_sweep_test_seq(SmcRegblockFieldSweepSeq):
    """Drive DATA_CTRL_ENABLE and ACCESS_FILTER on every GPIO_INTF instance."""

    def __init__(self, name: str = "smc_gpio_intf_regblock_sweep_test_seq") -> None:
        super().__init__(name)
        self.denials = 0
        self.denied_words: set[int] = set()
        self.write_denials = 0
        self.write_deny_readbacks = 0
        self.write_deny_gaps: list[int] = []
        self.fence: list[tuple[str, int, int, int]] = []

    def _mark(self, term: str, instance: int, count: int) -> None:
        """Record one fence term with its measured access tally and sim time."""
        assert count > 0, f"fence term {term}({instance}) recorded with a zero count"
        self.fence.append((term, instance, count, int(get_sim_time("ps"))))

    async def _read_denied(self, inst: RegInstance, model: int) -> int:
        """An AxPROT=0 read of an armed read filter DECERRs without the register word.

        hw/ip/gpio/doc/architecture.adoc (Register Access Filtering) sends a mismatch "to an
        error responder" that "completes with DECERR"; the responder's word is not stated.
        """
        item = SmcSysAxiItem(f"rd_{inst.label}:denied")
        item.op = SmcSysAxiOp.READ
        item.addr = inst.addr
        item.length = inst.width_bytes
        item.allow_error = True
        item.expect_error = True
        item.prot = _PROT_ZERO
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code == _AXI_RESP_DECERR, (
            f"{inst.label} @ 0x{inst.addr:08x}: an AxPROT={_PROT_ZERO} read of a register "
            f"whose read filter requires AxPROT={_PROT_ALL_ONES} must be refused with "
            f"DECERR, got resp={item.resp_code} (rdata=0x{item.rdata:x})"
        )
        got = item.rdata & self.word_mask(inst)
        assert got != model, (
            f"{inst.label} @ 0x{inst.addr:08x}: the refused read returned the armed register "
            f"word 0x{got:08x}"
        )
        self.denied_words.add(got)
        self.denials += 1
        return item.rdata

    async def _write_denied(self, inst: RegInstance, model: int) -> None:
        """An AWPROT=7 write against the armed AWPROT=0 requirement is refused."""
        attempted = model & ~_WRITE_FILTER_ENABLE
        resp = await self.csr_write_expect_error(
            f"{inst.label}:write_deny",
            inst.addr,
            attempted,
            length=inst.width_bytes,
            prot=_PROT_ALL_ONES,
            resp=_AXI_RESP_DECERR,
        )
        assert resp == _AXI_RESP_DECERR, (
            f"{inst.label} @ 0x{inst.addr:08x}: the AWPROT={_PROT_ALL_ONES} write of "
            f"0x{attempted:08x} must be refused with DECERR, got resp={resp}"
        )
        self.write_denials += 1
        value = await self.read_check(inst, "write_deny", model, prot=_PROT_ALL_ONES)
        assert value & _WRITE_FILTER_ENABLE, (
            f"{inst.label} @ 0x{inst.addr:08x}: write_filter_enable reads 0 after the refused "
            f"AWPROT={_PROT_ALL_ONES} write that tried to clear it (0x{value:08x})"
        )
        self.write_deny_readbacks += 1

    async def _access_filter_cycle(self, inst: RegInstance) -> None:
        reg = inst.reg
        model = reg.reset_word
        await self.read_check(inst, "reset", model)

        model |= _ARPROT_REQUIREMENT
        await self.csr_write(f"{inst.label}:arprot_ones", inst.addr, model)
        await self.read_check(inst, "arprot_ones", model)

        armed = _WRITE_FILTER_ENABLE | _READ_FILTER_ENABLE
        start = self.accesses
        model = (model & ~_AWPROT_REQUIREMENT) | armed
        await self.csr_write(f"{inst.label}:armed", inst.addr, model)
        self._mark("ARMED", inst.index, self.accesses - start)

        start = self.accesses
        await self.read_check(inst, "armed", model, prot=_PROT_ALL_ONES)
        await self._read_denied(inst, model)
        self._mark("READ-LEGS", inst.index, self.accesses - start)

        self.write_deny_gaps.append(self.accesses - start)
        start = self.accesses
        await self._write_denied(inst, model)
        self._mark("WRITE-DENY", inst.index, self.accesses - start)

        model &= ~_ARPROT_REQUIREMENT
        await self.csr_write(f"{inst.label}:arprot_zeros", inst.addr, model)
        await self.read_check(inst, "arprot_zeros", model)

        model = (model & ~armed) | _AWPROT_REQUIREMENT
        await self.csr_write(f"{inst.label}:awprot_ones", inst.addr, model)
        await self.read_check(inst, "awprot_ones", model)

        start = self.accesses
        await self.csr_write(f"{inst.label}:restore", inst.addr, reg.reset_word, inst.width_bytes)
        await self.read_check(inst, "restore", reg.reset_word)
        self._mark("RESTORE", inst.index, self.accesses - start)
        self.registers_swept += 1

    def _nonvac(self, instances: tuple[RegInstance, ...]) -> str:
        """Hold the fence to its order for every instance and render it."""
        head = self.fence[0]
        assert head[0] == "DATA-CTRL-ENABLE-CYCLE", f"fence opens with {head}"
        per_instance = self.fence[1:]
        expected = [(term, inst.index) for inst in instances for term in _INSTANCE_FENCE_TERMS]
        got = [(term, index) for term, index, _, _ in per_instance]
        assert got == expected, f"fence terms {got}, expected {expected}"
        stamps = [ps for _, _, _, ps in self.fence]
        assert all(b > a for a, b in zip(stamps, stamps[1:])), f"fence stamps not rising {stamps}"
        assert all(n > 0 for _, _, n, _ in self.fence), f"zero-count fence term {self.fence}"
        rows = []
        for inst in instances:
            terms = [f for f in per_instance if f[1] == inst.index]
            rows.append(
                f"[{inst.index}] " + " < ".join(f"{t}(n={n}@{ps}ps)" for t, _, n, ps in terms)
            )
        return f"{head[0]}(n={head[2]}@{head[3]}ps); " + "; ".join(rows)

    async def body(self) -> None:
        await self.wait_fuse_sense_done()

        enables = reg_instances(*_DATA_CTRL_ENABLE)
        filters = reg_instances(*_ACCESS_FILTER)
        assert len(enables) == len(filters), (
            f"the generated map declares {len(enables)} DATA_CTRL_ENABLE instances and "
            f"{len(filters)} ACCESS_FILTER instances of the same block"
        )
        instances = len(enables)

        monitor = getattr(getattr(self, "env", None), "axi_monitor", None)
        if monitor is not None:
            monitor.expected_decerr_addrs.update(inst.addr for inst in filters)

        sb_before = self.env.scoreboard.sys_axi_value_checks_seen

        start = self.accesses
        for inst in enables:
            await self.granule_cycle(inst, whole_register=True)
        self._mark("DATA-CTRL-ENABLE-CYCLE", -1, self.accesses - start)
        cocotb.log.info(
            "CHK-GPIO-INTF-DATA-CTRL-ENABLE-SWEEP: %d GPIO_INTF DATA_CTRL_ENABLE instances "
            "each read their RDL reset, took the all-ones, a mixed and the all-zeros pattern of "
            "their three override fields through full-width writes, and were restored to that "
            "reset; %d contract compares so far",
            instances,
            self.value_checks,
        )

        for inst in filters:
            await self._access_filter_cycle(inst)
        cocotb.log.info(
            "CHK-GPIO-INTF-ACCESS-FILTER-SWEEP: %d GPIO_INTF ACCESS_FILTER instances each "
            "drove both filter enables and both AxPROT requirement fields to all-ones and "
            "all-zeros through full-width writes and were restored to their RDL reset "
            "0x%08x; %d contract compares in total",
            instances,
            filters[0].reg.reset_word,
            self.value_checks,
        )

        assert self.denials == instances, (
            f"the armed leg of {instances} ACCESS_FILTER instances produced {self.denials} refusals"
        )
        cocotb.log.info(
            "CHK-GPIO-INTF-ACCESS-FILTER-DENY: on each of %d GPIO_INTF instances the armed "
            "read filter admitted the AxPROT=%d read that carried the programmed word and "
            "refused the AxPROT=%d read of the same address with DECERR and without that word, "
            "so the refusal is the AxPROT gate and not a window that stopped answering",
            instances,
            _PROT_ALL_ONES,
            _PROT_ZERO,
        )
        cocotb.log.info(
            "OBS-GPIO-INTF-DENIED-RDATA: refused reads carried %s; no document gives the word, "
            "so it is not compared",
            sorted(f"0x{word:08x}" for word in self.denied_words),
        )

        assert self.write_denials == instances and self.write_deny_readbacks == instances, (
            f"the armed write-deny leg of {instances} ACCESS_FILTER instances produced "
            f"{self.write_denials} DECERR writes and {self.write_deny_readbacks} readbacks"
        )
        cocotb.log.info(
            "CHK-GPIO-INTF-ACCESS-FILTER-WRITE-DENY: %d/%d AWPROT=%d writes DECERR, %d/%d "
            "readbacks == armed word (write_filter_enable still 1, read with ARPROT=%d); "
            "observed: %s accesses between the armed write and the AWPROT=%d write",
            self.write_denials,
            instances,
            _PROT_ALL_ONES,
            self.write_deny_readbacks,
            instances,
            _PROT_ALL_ONES,
            sorted(set(self.write_deny_gaps)),
            _PROT_ALL_ONES,
        )

        observed = await self.observe_partial_write(enables[0])
        cocotb.log.info(
            "OBS-GPIO-INTF-PARTIAL-STROBE: %s; no document gives the response or the stored "
            "lanes of a partial-strobe write to this block, so neither is compared",
            observed,
        )

        expected = (
            instances * (_ACCESSES_PER_DATA_CTRL_ENABLE + _ACCESSES_PER_ACCESS_FILTER)
            + _ACCESSES_PER_PARTIAL_OBS
        )
        self.assert_all_reachable(expected, "GPIO_INTF_REGBLOCK_SWEEP")
        assert self.registers_swept == 2 * instances, (
            f"the sweep completed {self.registers_swept} register cycles for "
            f"{2 * instances} register instances"
        )
        self.assert_value_checks(
            sb_before,
            instances * _PREDICTED_READS_PER_INSTANCE + 1,
            "GPIO_INTF_REGBLOCK_SWEEP",
        )
        cocotb.log.info(
            "CHK-NONVAC: DATA-CTRL-ENABLE-CYCLE < %s, for every one of %d instances; %s",
            "(i) < ".join(_INSTANCE_FENCE_TERMS) + "(i)",
            instances,
            self._nonvac(filters),
        )
