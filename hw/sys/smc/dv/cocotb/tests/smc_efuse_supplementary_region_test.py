# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The supplementary fuse region: sense, window, shadow writes, program, locks, re-sense.

Sources: architecture.adoc (Supplementary Fuse Region), memmap.adoc (the supplementary fuse
window), smc_efuse_map.rdl (SUPPLEMENTARY_LOCKS), efuse_interface_ctrl.rdl (the address registers
and the error bits).

The image is written into the run directory during ``build_phase``: every harness word is 0 and
the 128 supplementary words carry a seeded pattern (one 32-bit hex word per line, word N on line
N) with the bits the sequence programs cleared.
"""

from __future__ import annotations

import random
from pathlib import Path

import cocotb
import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib._one_shot import _OneShot
from seq_lib.smc_efuse_supplementary_region_test_seq import (
    BURN_BITS,
    IMAGE_WORDS,
    MAP_WORDS,
    SUPP_WORDS,
    smc_efuse_supplementary_region_test_seq,
    supp_addr,
)
from smc_base_test import smc_base_test

_MASK32 = 0xFFFF_FFFF


def image_words(seed: int) -> list[int]:
    """Words 0..63 zero; words 64..191 seeded, neither 0 nor all ones.

    The bits of ``BURN_BITS`` are 0. The seeded words and their complements are pairwise distinct,
    and none of them is the blocked-read pattern.
    """
    rnd = random.Random(seed)
    words: list[int] = [0] * MAP_WORDS
    seen: set[int] = set()
    while len(words) < IMAGE_WORDS:
        value = rnd.getrandbits(32)
        burned = BURN_BITS.get(len(words) - MAP_WORDS)
        if burned is not None:
            value &= ~(1 << burned)
        pair = {value, value ^ _MASK32}
        if pair & {0, 0xBADC_AB1E} or pair & seen:
            continue
        seen |= pair
        words.append(value)
    return words


def write_image(seed: int) -> tuple[Path, list[int]]:
    """Render the image at the path ``+smc_efuse_hex`` names."""
    plusarg = cocotb.plusargs.get("smc_efuse_hex")
    assert plusarg is not None, "the leaf's testlist entry must name +smc_efuse_hex"
    hex_path = Path(str(plusarg))
    assert not hex_path.is_absolute(), (
        f"+smc_efuse_hex={plusarg} is absolute; this leaf writes the image it senses, "
        "so the plusarg must name a file in the run directory"
    )
    hex_path = Path.cwd() / hex_path
    words = image_words(seed)
    hex_path.write_text("".join(f"{w:08x}\n" for w in words), encoding="utf-8")
    return hex_path, words


@pyuvm.test()
class smc_efuse_supplementary_region_test(smc_base_test):
    """Sense, window, shadow writes, program, lock pairs, guard, address errors and re-sense."""

    required_evidence = (
        "CHK-NONVAC",
        "CHK-SUPP-ADDR-ERROR",
        "CHK-SUPP-COMPLEMENT",
        "CHK-SUPP-GUARD",
        "CHK-SUPP-LOCK-IRQ",
        "CHK-SUPP-PROGRAM-READ",
        "CHK-SUPP-READ-LOCK",
        "CHK-SUPP-RESENSE",
        "CHK-SUPP-SENSE-WORDS",
        "CHK-SUPP-SHADOW-WRITE",
        "CHK-SUPP-WINDOW-END",
        "CHK-SUPP-WINDOW-STEP",
        "CHK-SUPP-WRITE-LOCK",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 14

    auto_protocol_vip = False

    run_written_file_plusargs = ("smc_efuse_hex",)

    def build_phase(self) -> None:
        super().build_phase()
        path, words = write_image(self.random_seed())
        self.image = tuple(words)
        cocotb.log.info(
            "eFuse image %s: %d words, seed %d", path.name, len(words), self.random_seed()
        )

    async def run_scenario(self) -> None:
        seq = smc_efuse_supplementary_region_test_seq("smc_efuse_supplementary_region_test_seq")
        seq.image = self.image
        seq.seed = self.random_seed()

        async def dispatch_reset(item) -> None:
            await _OneShot(item, "reset_os").start(self.env.reset_agent.sequencer)

        seq.dispatch_reset = dispatch_reset
        # The first word past the window leaves on smc_external_req_o and the reference
        # integration's terminator answers DECERR; the monitor must not count it as a fault.
        self.env.axi_monitor.expected_decerr_addrs.add(supp_addr(SUPP_WORDS))
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert seq.access_floor > 0 and seq.accesses >= seq.access_floor, (
            f"{seq.accesses} SEP_IN accesses, the sequence computed a floor of {seq.access_floor}"
        )
        await self.record_protocol_vip(
            SmcProtocolVipKind.EFUSE,
            type(self).__name__,
            min_csr_accesses=seq.access_floor,
            csr_accesses=seq.accesses,
            proxy=False,
            details=(
                "supplementary fuse region: window reads, shadow writes, program and read, "
                "SUPPLEMENTARY_LOCKS pairs, guard, address errors, re-sense after a cold reset "
                "(eFuse bank is the DV model)"
            ),
        )
