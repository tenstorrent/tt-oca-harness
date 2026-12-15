# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""32-bit CPU stores into one half of a 64-bit register word; the other half holds.

`fw/tests/narrow_store_lane` stores all ones to the half of a 64-bit register
word that its writable fields do not occupy. The core replicates a word store
across both halves of its data bus, so the fields' byte lanes carry ones with
their strobes clear. The bench's SEP_IN master zero-fills unstrobed lanes and
cannot make that case.

The image checks each target itself, before and after its store, and posts
PASS only if all of them held. The bench adds a view that does not go through
that word: with the cores still held it reads every target over SEP_IN and
requires the RDL reset word, and after PASS it reads them again. The field
halves must still hold their reset word, except `RESET_TIMEOUT`, which the boot
contract programs before release and the image puts back after its store. A
MUTEX read must still take the mutex. `region_attrs` is the one target whose stored half has a
field, so after PASS it must read `offset[31:12]` all ones with `cacheable`, `valid` and
`offset[55:32]` still 0. The bench then restores it.

The read-backs give the same result when the unstrobed lanes carry zeros, so the bench also
counts, at the write request inside `cpu_ctrl_reg`, `smc_base_config_reg` and
`dfx_ctrl_status_reg`, the requests that enable exactly one 32-bit half and carry all ones on
the other half. Between the release and PASS each block must show one such request per
all-ones store the image makes to it (`_ONES_STORES`). This is a stimulus guard, not a
requirement on the DUT: that a 32-bit CPU store arrives with the stored word on the other
half is an observed property of this implementation, which no design document requires (AXI
leaves the lanes with clear strobes free). The guard shows that the case the read-backs rely
on reached the block. The counts are bench probes of DUT internal nets, read only. The
alias-remap, outbound-filter and zeroer blocks have no such probe.

Expected words come from the generated register map (`smc_rdl_regmap`), not from
literals. `RESET_TIMEOUT` is compared through its software-writable mask
because its upper half is live hardware status.
"""

from __future__ import annotations

import cocotb

from .smc_addr_map import smc_addr, smc_indexed_addr
from .smc_cpu_vip_utils import CPU_RESET_TIMEOUT_FORCE
from .smc_fw_image_boot_seq import smc_fw_image_boot_seq
from .smc_rdl_regmap import RdlReg, rdl_array, rdl_contract, rdl_register

# Registers whose writable fields sit in the half the image does not store to.
_HELD = (
    "smc_base_config/CLOCK_GATE_CONTROL",
    "smc_base_config/HANG_DET_SYS_AXI_CTRL",
    "smc_base_config/HANG_DET_SEP_AXI_CTRL",
    "smc_base_config/HANG_DET_DATA_ACCEL_CTRL",
    "dfx_ctrl/DEBUG_CTRL",
    "smc_cpu_ctrl/RESET_TIMEOUT",
)
# The boot contract programs RESET_TIMEOUT before release; the image stores
# against the reset value and puts the boot value back.
_AFTER_BOOT = {"smc_cpu_ctrl/RESET_TIMEOUT": CPU_RESET_TIMEOUT_FORCE}
_MUTEX = "smc_cpu_ctrl/MUTEX"
_ATTRS = "smc_alias_remap_wrap/alias_remap/REGION/region_attrs"

# All-ones word stores of the image to the half without the fields, per probed block:
# CLOCK_GATE_CONTROL and the three HANG_DET controls; DEBUG_CTRL; RESET_TIMEOUT,
# WDT_TIMEOUT_RESET and two stores to each of the four mutexes.
_ONES_STORES = {
    "tb_narrow_ones_base_config_count": ("smc_base_config_reg", 4),
    "tb_narrow_ones_dfx_ctrl_count": ("dfx_ctrl_status_reg", 1),
    "tb_narrow_ones_cpu_ctrl_count": ("cpu_ctrl_reg", 2 + 2 * 4),
}

_WORD = 8
_LOWER = 0xFFFF_FFFF


class smc_fw_narrow_store_lane_test_seq(smc_fw_image_boot_seq):
    """Boot the narrow-store image, bracketing it with SEP_IN reads of every target."""

    tag = "NARROW-STORE"
    poll_iterations = 2000

    def __init__(self, name: str = "smc_fw_narrow_store_lane_test_seq") -> None:
        super().__init__(name)
        self.held = [rdl_register(path) for path in _HELD]
        self.mutexes = rdl_array(_MUTEX)
        self.attrs = rdl_contract(_ATTRS)
        self.checked = 0
        self.held_ok = False
        self.lanes_ok = False
        self.ones_before: dict[str, int] = {}

    async def _held_word(self, reg: RdlReg, when: str, expected: int) -> None:
        mask = reg.rw_mask
        assert mask, f"{reg.path} has no software-writable field"
        got = await self.csr_read(f"{reg.path}:{when}", reg.addr, length=_WORD)
        assert got & mask == expected & mask, (
            f"{reg.path} @ 0x{reg.addr:08x} reads 0x{got:016x} {when}; its writable fields "
            f"(mask 0x{mask:x}) must hold 0x{expected & mask:x}"
        )
        self.checked += 1

    async def _mutex_free(self, reg: RdlReg, when: str) -> None:
        got = await self.csr_read(f"{reg.path}:take_{when}", reg.addr, length=_WORD)
        assert got & 1, (
            f"{reg.path} read 0x{got:x} {when}; a read takes a free mutex and returns 1, "
            f"so something left it held"
        )
        await self.csr_write(f"{reg.path}:release_{when}", reg.addr, 0, length=_WORD)
        self.checked += 1

    async def _all_targets(self, when: str, after_boot: bool) -> None:
        for reg in self.held:
            expected = _AFTER_BOOT.get(reg.path, reg.reset_word) if after_boot else reg.reset_word
            await self._held_word(reg, when, expected)
        for reg in self.mutexes:
            await self._mutex_free(reg, when)

    def _ones_counts(self) -> dict[str, int]:
        return {name: int(getattr(cocotb.top, name).value) for name in _ONES_STORES}

    def _check_lanes(self) -> None:
        """Stimulus guard: one all-ones request with the other half's enables clear per store."""
        assert len(self.mutexes) == 4, f"{_MUTEX} has {len(self.mutexes)} entries, not 4"
        now = self._ones_counts()
        seen = {name: now[name] - self.ones_before[name] for name in _ONES_STORES}
        want = {name: stores for name, (_, stores) in _ONES_STORES.items()}
        assert seen == want, (
            f"write requests with exactly one 32-bit half enabled and all ones on the other "
            f"half, between the release and PASS: {seen}, expected {want}. The image makes that "
            f"many all-ones word stores to the half of each block's registers that holds no "
            f"writable field, so a path that does not carry the stored word on the lanes with "
            f"clear strobes shows fewer"
        )
        self.lanes_ok = True
        cocotb.log.info(
            "CHK-FW-NARROW-STORE-LANES: %s",
            ", ".join(
                f"{block}: {seen[name]} write requests with one half enabled and all ones on "
                f"the other half"
                for name, (block, _) in _ONES_STORES.items()
            ),
        )

    async def before_boot(self) -> None:
        self.ones_before = self._ones_counts()
        await self._all_targets("before release", after_boot=False)
        await self.csr_read(
            f"{_ATTRS}:before release",
            self.attrs.addr,
            expected=self.attrs.reset_word,
            length=_WORD,
        )

    async def after_pass(self) -> None:
        self._check_lanes()
        self.checked = 0
        await self._all_targets("after PASS", after_boot=True)
        # The image stores into both halves of outbound filter 14's FILTER_CONFIG
        # and restores its lower half; locked must still be clear.
        filter_reset = rdl_contract(
            "smc_outbound_filter_ctrl_wrap/filter_ctrl/FILTER_CONFIG"
        ).reset_word
        await self.csr_read(
            "OB14_FILTER_CONFIG:after PASS",
            smc_indexed_addr(
                "SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_FILTER_CONFIG_BASE_ADDR", 14
            ),
            expected=filter_reset,
            length=_WORD,
        )
        await self.csr_read(
            "ZEROER_CTRL_STATUS:after PASS",
            smc_addr("SMC_TOP_ZEROER_CTRL_CTRL_STATUS_BASE_ADDR"),
            expected=0,
            length=_WORD,
        )
        self.checked += 2
        expected = (self.attrs.reset_word & ~_LOWER) | (_LOWER & self.attrs.declared_mask)
        got = await self.csr_read(
            f"{_ATTRS}:after PASS", self.attrs.addr, expected=expected, length=_WORD
        )
        assert got == expected, (
            f"{_ATTRS} reads 0x{got:016x} after PASS, expected 0x{expected:016x}: the "
            f"image's lower-half store of all ones takes offset[31:12] and must leave "
            f"cacheable, valid and offset[55:32] at their reset value"
        )
        await self.csr_write(
            f"{_ATTRS}:restore", self.attrs.addr, self.attrs.reset_word, length=_WORD
        )
        await self.csr_read(
            f"{_ATTRS}:restore", self.attrs.addr, expected=self.attrs.reset_word, length=_WORD
        )
        self.held_ok = True
        cocotb.log.info(
            "CHK-FW-NARROW-STORE-HELD: %d registers read over SEP_IN after PASS: the "
            "writable fields of %s held their RDL reset word (RESET_TIMEOUT the boot "
            "contract's value), each of the %d mutexes was "
            "still free, outbound filter 14's FILTER_CONFIG read its reset word with locked "
            "clear, the zeroer CTRL_STATUS read 0, and %s read 0x%016x (the stored half "
            "taken, the other held)",
            self.checked + 1,
            ", ".join(reg.path for reg in self.held),
            len(self.mutexes),
            _ATTRS,
            got,
        )
