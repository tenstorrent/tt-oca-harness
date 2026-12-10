# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The ROM endianness fuse: `SMC_CONFIG.rom_flip_endianness` byte-reverses every ROM word.

`hw/sys/smc/doc/rom.adoc` (Hardware Configuration and Integrity): on the response path,
asserted `rom_flip_endianness_i` reverses the order of the eight bytes in each 64-bit ROM word
and deasserted passes the word through unchanged; in `smc.sv` the control comes from the ROM
endianness bit in the eFuse shadow-register output. `smc_efuse_map.rdl` makes that bit
`SMC_CONFIG[0]`, `sw = rw`, loaded from the fuse image at sense.

The leaf senses an image it wrote with `SMC_CONFIG` = 1, so the first ROM reads grade the
fuse-sensed setting. The expectation of every read is the word of the `+smc_rom_image` image the
pre-sim hook staged as the ROM init file, with its eight bytes reversed or not; nothing is read
back from the ROM model.
The data words are read over the inbound AXI port as 64-bit words, two of them also as 32-bit
halves, and through the Debug Module system bus. The bit is then cleared and set again through
the shadow register, so each word is seen reversed, unchanged and reversed again.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
from smc_rom_init import staged_words

from .smc_addr_map import smc_addr, smc_efuse_map_u32
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_dm_sba_utils import OPEN_WAITS, SmcDmSba

ROM_BASE = smc_addr("SMC_TOP_SPM_ROM_MEMORY_BASE_ADDR")
ROM_WORDS = smc_addr("SMC_TOP_SPM_ROM_MEMORY_SIZE") // 8
SMC_CONFIG = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SMC_CONFIG_BASE_ADDR")
ROM_FLIP = smc_efuse_map_u32("SMC_EFUSE_MAP__SMC_CONFIG__ROM_FLIP_ENDIANNESS_bm")
ROM_IMAGE_PLUSARG = "smc_rom_image"
SENSE_BOUND_CYCLES = 200_000
#: Data words the image must carry, as ROM word indices: next to the cold-reset vector, both
#: sides of the middle of the ROM and its last two words.
DATA_WORDS = (0x1, 0x2, 0x1FFF, 0x2000, 0x3FFE, 0x3FFF)
#: Word the harts fetch at the cold-reset vector; the image makes it read the same either way.
VECTOR_WORD = 0x0
#: Data words also read as two 32-bit halves over the inbound port.
HALF_WORDS = (0x1, 0x3FFF)
#: Data words also read through the Debug Module system bus.
SBA_WORDS = (0x2, 0x3FFE)


def byte_reversed(word: int) -> int:
    """`word` with the order of its eight bytes reversed."""
    return int.from_bytes(word.to_bytes(8, "little"), "big")


def rom_image_words() -> dict[int, int]:
    """ROM word index -> 64-bit word of the `+smc_rom_image` image (`$readmemh` form).

    The words come from the image file the testlist entry names. The init file the pre-sim
    hook staged from it, which is the only file the ROM loads, must hold the same words.
    """
    path = cocotb.plusargs.get(ROM_IMAGE_PLUSARG)
    assert path, f"the leaf's testlist entry must name +{ROM_IMAGE_PLUSARG}"
    index, words = 0, {}
    for line in Path(str(path)).read_text(encoding="utf-8").splitlines():
        token = line.split("//", 1)[0].strip()
        if not token:
            continue
        if token.startswith("@"):
            index = int(token[1:], 16)
            continue
        words[index] = int(token, 16)
        index += 1
    staged = staged_words()
    differing = [hex(i) for i, word in sorted(words.items()) if staged[i] != word]
    assert not differing, (
        f"the staged ROM init file differs from the +{ROM_IMAGE_PLUSARG} image at word "
        f"indices {differing}"
    )
    return words


class smc_rom_flip_endianness_test_seq(SmcCsrSeq):
    """Read the ROM with the endianness bit fuse-sensed 1, written 0 and written 1 again."""

    def __init__(self, name: str = "smc_rom_flip_endianness_test_seq") -> None:
        super().__init__(name)
        self.chk_seen: set[str] = set()
        self.fuse_config: int | None = None
        self.rom_reads = 0

    def _chk(self, token: str, text: str) -> None:
        cocotb.log.info("%s: %s", token, text)
        self.chk_seen.add(token)

    @staticmethod
    def _addr(index: int) -> int:
        return ROM_BASE + 8 * index

    def _expected(self, index: int, flipped: bool) -> int:
        word = self.image[index]
        return byte_reversed(word) if flipped else word

    async def _read_axi(self, stage: str, flipped: bool) -> list[str]:
        """Every data word and the vector word as 64-bit reads, two words also as halves."""
        rows = []
        for index in (VECTOR_WORD, *DATA_WORDS):
            want = self._expected(index, flipped)
            got = await self.csr_read(
                f"{stage}_ROM_{index:04X}", self._addr(index), expected=want, length=8
            )
            assert got == want, (
                f"{stage}: ROM word 0x{index:04x} @ 0x{self._addr(index):08x} read 0x{got:016x}, "
                f"expected 0x{want:016x} (image word 0x{self.image[index]:016x}, "
                f"rom_flip_endianness={int(flipped)})"
            )
            self.rom_reads += 1
            rows.append(f"[0x{index:04x}]=0x{got:016x}")
        for index in HALF_WORDS:
            want = self._expected(index, flipped)
            for half, shift in (("LO", 0), ("HI", 32)):
                want_half = (want >> shift) & 0xFFFF_FFFF
                addr = self._addr(index) + shift // 8
                got = await self.csr_read(
                    f"{stage}_ROM_{index:04X}_{half}", addr, expected=want_half, length=4
                )
                assert got == want_half, (
                    f"{stage}: ROM word 0x{index:04x} {half} half @ 0x{addr:08x} read 0x{got:08x}, "
                    f"expected 0x{want_half:08x} (rom_flip_endianness={int(flipped)})"
                )
                self.rom_reads += 1
                rows.append(f"[0x{index:04x}].{half}=0x{got:08x}")
        return rows

    async def _read_sba(self, sba: SmcDmSba, stage: str, flipped: bool) -> list[str]:
        rows = []
        for index in SBA_WORDS:
            want = self._expected(index, flipped)
            got = await sba.read(f"{stage}_SBA_ROM_{index:04X}", self._addr(index), 8)
            assert got == want, (
                f"{stage}: ROM word 0x{index:04x} @ 0x{self._addr(index):08x} read 0x{got:016x} "
                f"through the Debug Module system bus, expected 0x{want:016x} (image word "
                f"0x{self.image[index]:016x}, rom_flip_endianness={int(flipped)})"
            )
            self.rom_reads += 1
            rows.append(f"[0x{index:04x}]=0x{got:016x}")
        return rows

    async def _set_flip(self, stage: str, flipped: bool) -> None:
        value = ROM_FLIP if flipped else 0
        await self.csr_write(f"{stage}_SMC_CONFIG_WR", SMC_CONFIG, value, length=8)
        await self.csr_read(f"{stage}_SMC_CONFIG_RB", SMC_CONFIG, expected=value, length=8)

    async def body(self) -> None:
        assert self.fuse_config is not None, "the test must hand over the sensed SMC_CONFIG word"
        assert self.fuse_config & ROM_FLIP, (
            f"the leaf's fuse image carries SMC_CONFIG=0x{self.fuse_config:x}; bit 0 must be 1"
        )
        self.image = rom_image_words()
        missing = [i for i in (VECTOR_WORD, *DATA_WORDS) if i not in self.image]
        assert not missing, f"+{ROM_IMAGE_PLUSARG} image carries no word at {missing}"
        assert max(self.image) == ROM_WORDS - 1 == DATA_WORDS[-1], (
            f"the last data word must be the last of the {ROM_WORDS} ROM words"
        )
        # Non-vacuity of every compare below: a data word equal to its byte-reversed form, or
        # two data words that are each other's reversal, would read the same in both settings.
        plain = {i: self.image[i] for i in DATA_WORDS}
        swapped = {i: byte_reversed(w) for i, w in plain.items()}
        assert all(swapped[i] != plain[i] for i in DATA_WORDS), plain
        assert not set(plain.values()) & set(swapped.values()), (plain, swapped)
        assert len(set(plain.values())) == len(DATA_WORDS), plain
        assert byte_reversed(self.image[VECTOR_WORD]) == self.image[VECTOR_WORD], (
            f"vector word 0x{self.image[VECTOR_WORD]:016x} must read the same in both settings: "
            f"the harts fetch it"
        )
        self._chk(
            "CHK-NONVAC",
            f"{len(DATA_WORDS)} image data words at {[hex(i) for i in DATA_WORDS]} are distinct, "
            f"none equals its byte-reversed form and no reversed word equals another data word; "
            f"vector word 0x{self.image[VECTOR_WORD]:016x} equals its reversal; the fuse image "
            f"senses SMC_CONFIG=0x{self.fuse_config:x}",
        )

        await self.wait_fuse_sense_done(SENSE_BOUND_CYCLES)
        await self.csr_read("FUSE_SMC_CONFIG", SMC_CONFIG, expected=self.fuse_config, length=8)
        fuse_rows = await self._read_axi("FUSE", flipped=True)
        self._chk(
            "CHK-ROM-FLIP-FUSE-SENSED",
            f"SMC_CONFIG read 0x{self.fuse_config:x} after the fuse sense (bit 0 from the leaf's "
            f"image, no register write); every ROM read over the inbound port returned the image "
            f"word with its eight bytes reversed: {' '.join(fuse_rows)}; fuse sense bound "
            f"{SENSE_BOUND_CYCLES} clk_smc_i",
        )

        sba = SmcDmSba(self, "smc_rom_flip_endianness_sba")
        await sba.open()
        sba_set = await self._read_sba(sba, "FUSE", flipped=True)

        await self._set_flip("CLEAR", flipped=False)
        clear_rows = await self._read_axi("CLEAR", flipped=False)
        sba_clear = await self._read_sba(sba, "CLEAR", flipped=False)
        self._chk(
            "CHK-ROM-FLIP-CLEAR-PASSTHROUGH",
            f"SMC_CONFIG written 0 and read back 0; every ROM read returned the image word "
            f"unchanged: {' '.join(clear_rows)}",
        )

        await self._set_flip("SET", flipped=True)
        set_rows = await self._read_axi("SET", flipped=True)
        sba_again = await self._read_sba(sba, "SET", flipped=True)
        self._chk(
            "CHK-ROM-FLIP-SET-REVERSED",
            f"SMC_CONFIG written 0x{ROM_FLIP:x} and read back; every ROM read returned the image "
            f"word byte-reversed again: {' '.join(set_rows)}",
        )
        self._chk(
            "CHK-ROM-FLIP-SBA",
            f"Debug Module system bus 64-bit reads: bit 1 (fuse) {' '.join(sba_set)}; bit 0 "
            f"{' '.join(sba_clear)}; bit 1 (written) {' '.join(sba_again)}; {sba.accesses} system "
            f"bus accesses, sbbusy polls max {sba.max_polls}; waits: {OPEN_WAITS}",
        )
        cocotb.log.info(
            "smc_rom_flip_endianness_test_seq: %d ROM reads compared, %d inbound accesses",
            self.rom_reads,
            self.accesses,
        )
