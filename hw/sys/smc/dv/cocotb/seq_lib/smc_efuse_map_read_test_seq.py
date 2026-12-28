# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC_EFUSE_MAP direct read.

``CHIP_CONFIG_*`` mirrors eFuse fields; this test reads the structured
SMC_EFUSE_MAP window (PeakRDL map) itself over real SEP_IN AXI.

**Proof class: transport.** Every expectation below is a word of the image the
testcase module writes and ``+smc_efuse_hex`` deposits into the eFuse bank
model, so what is proven is that the map window decodes and returns the sensed
word -- not that fuse *programming* works. The bank itself is a declared
simulation stand-in for the OTP macro (see
``hw/ip/efuse/doc/architecture.adoc``).

**Where each expected value comes from.** Nothing is locked to an observed read:

* readable words -- word ``n`` of the image backs map address ``base + 4*n``,
  the word ordering ``efuse_bank_model.sv`` uses. ``IMAGE_WORDS`` gives every
  readable row of the sweep its own non-zero word, so a window stuck at one
  value, an address line that is not decoded, or a row that reads 0 fails.
* read-locked words -- the image sets ``jtag_public_identity_read_lock``, the
  one lock bit it carries. The RDL ``HARNESS_LOCKS`` description fixes the
  response of a read of a read-locked field: SLVERR with ``0xBADCAB1E``.

The locked row predicts a refusal and says nothing about fuse content, so it is
counted apart from the content rows and takes no part in the distinctness gate.
"""

from __future__ import annotations

import cocotb

from .smc_addr_map import smc_addr, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_efuse_image_pattern_test_seq import EFUSE_MAP_WORDS, EfuseImage
from .smc_efuse_vip_utils import EFUSE_BLOCKED_READ_DATA, EFUSE_MAP_BASE

_MAP = "SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP"
_LOCKS = smc_addr(f"{_MAP}_HARNESS_LOCKS_BASE_ADDR")
#: AXI response of a read-locked shadow read (smc_efuse_map.rdl, HARNESS_LOCKS).
_RESP_SLVERR = 2

# HARNESS_LOCKS: the read lock of JTAG_PUBLIC_IDENTITY (bit 1), and in the upper
# word bit 62, one of the reserved lock slots no fuse field uses.
_LOCKS_LO = 0x0000_0002
_LOCKS_HI = 0x4000_0000


def _marker(n: int) -> int:
    """Word ``n`` of the image: non-zero and distinct for every map word."""
    return 0x5A5A_0000 | (n << 8) | (0xA5 ^ n)


#: The image the testcase module writes, one 32-bit word per map word.
IMAGE_WORDS = (_LOCKS_LO, _LOCKS_HI, *(_marker(n) for n in range(2, EFUSE_MAP_WORDS)))

# `I2C_I3C_ID` is a 9-entry array; the base and the stride come from the
# generated map through `smc_indexed_addr`. The first two SPARE entries stand
# for the rest, which `smc_efuse_map_layout_decode_test` reads.
_I2C_I3C_ID_COUNT = 9
_SPARE_PROBE_COUNT = 2

#: (row name, map address)
EFUSE_MAP_READS: tuple[tuple[str, int], ...] = (
    ("EFUSE_MAP_LOCKS_LO", _LOCKS),
    ("EFUSE_MAP_LOCKS_HI", _LOCKS + 4),
    *(
        (f"EFUSE_MAP_{name}", smc_addr(f"{_MAP}_{name}_BASE_ADDR"))
        for name in ("JTAG_PUBLIC_IDENTITY", "SMC_CONFIG", "OCCP_TRANSPORT_TIMEOUT")
    ),
    *(
        (f"EFUSE_MAP_I2C_I3C_ID_{i}", smc_indexed_addr(f"{_MAP}_I2C_I3C_ID_BASE_ADDR", i))
        for i in range(_I2C_I3C_ID_COUNT)
    ),
    *(
        (f"EFUSE_MAP_SPARE_{i}", smc_indexed_addr(f"{_MAP}_SPARE_BASE_ADDR", i))
        for i in range(_SPARE_PROBE_COUNT)
    ),
)
#: Rows the image leaves readable: all but JTAG_PUBLIC_IDENTITY.
MIN_CONTENT_ROWS = len(EFUSE_MAP_READS) - 1


class smc_efuse_map_read_test_seq(SmcCsrSeq):
    def __init__(self, name: str = "smc_efuse_map_read_test_seq") -> None:
        super().__init__(name)
        self.image: EfuseImage | None = None
        self.chk_seen: set[str] = set()

    async def body(self) -> None:
        image = self.image
        assert image is not None, "the testcase module sets the image before starting"
        assert image.words == IMAGE_WORDS, f"{image.path} does not hold the image of this leaf"

        rows = [(name, addr, (addr - EFUSE_MAP_BASE) // 4) for name, addr in EFUSE_MAP_READS]
        blocked = [row for row in rows if image.read_locked(row[2])]
        content = [row for row in rows if not image.read_locked(row[2])]
        words = {image.words[word] for _name, _addr, word in content}
        assert len(content) == MIN_CONTENT_ROWS and len(words) == len(content), (
            f"{len(content)} content rows carry {len(words)} distinct words; every content "
            f"row needs its own word for the sweep to tell one address from another"
        )
        assert not words & {0, EFUSE_BLOCKED_READ_DATA}, (
            "a content row expects 0 or the blocked-read word, which an unprogrammed or a "
            "refused read returns as well"
        )

        # Before fuse sense completes the map window answers SLVERR with
        # 0xBADCAB1E (hw/ip/efuse/doc/architecture.adoc, Access Before Sensing).
        await self.wait_fuse_sense_done()

        for name, addr, word in rows:
            if image.read_locked(word):
                await self.csr_read_err_signature(name, addr, resp=_RESP_SLVERR)
            else:
                await self.csr_read(name, addr, expected=image.words[word])

        # Scoreboard cross-check, not a self-count: `accesses` is bumped by
        # `csr_read` regardless of what the DUT returned, so on its own it
        # cannot see a mis-bound analysis path ([NO-ZERO-ACTIVITY-PASS]).
        self.assert_all_reachable(len(rows), "EFUSE_MAP_READ")

        cocotb.log.info(
            "CHK-EFUSE-MAP-READ: %d content rows each returned their own word of the image, "
            "%d distinct non-zero words (%s); %d read-locked row(s) answered SLVERR with "
            "0x%08x, a refusal and not a content proof (%s)",
            len(content),
            len(words),
            "; ".join(f"{n}@0x{a:08x}==0x{image.words[w]:08x}" for n, a, w in content),
            len(blocked),
            EFUSE_BLOCKED_READ_DATA,
            "; ".join(f"{n}@0x{a:08x}" for n, a, _w in blocked) or "none",
        )
        self.chk_seen.add("CHK-EFUSE-MAP-READ")
