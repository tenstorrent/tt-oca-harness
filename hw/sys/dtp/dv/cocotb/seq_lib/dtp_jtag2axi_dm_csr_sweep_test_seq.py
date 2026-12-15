# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG2AXI Debug Module register sweep on every bridge.

The Debug Module of each bridge follows debug specification 0.13 and has one
hart, which is always unavailable, so an abstract command has no function.
On an active Debug Module:

  data, progbuf  data0 to data[datacount-1] and progbuf0 to
                 progbuf[progbufsize-1] read back each word written: walking
                 one, walking zero and seeded random words, and a seeded word
                 while cmderr is 2. The words above those counts read 0 after
                 a write.
  dmstatus       version reads 2 and authenticated 1. The one hart is
                 unavailable: allunavail and anyunavail read 1, and the
                 halted, running and nonexistent fields read 0. hartinfo
                 gives a datasize of 12 or less. A write changes neither
                 dmstatus nor hartinfo.
  haltsum0 to    Read 0 after a write: no hart halts, and each bridge has one
  haltsum3,      Debug Module.
  nextdm
  abstractcs     datacount is 1 to 12 and progbufsize 0 to 16. A command of
                 any cmdtype and control ends with busy 0 and cmderr 2 (not
                 supported). cmderr is write-1-to-clear, a command written
                 while cmderr is not 0 leaves it at 2, and command reads 0.
  abstractauto   A read returns no bit that the write cleared, and 0 in bits
                 15:12. An access of a data or progbuf word whose bit reads 1
                 runs the command again, which ends with cmderr 2; with the
                 bit 0, cmderr stays 0.
  sbaddress1     Holds the address bits above 31 that sbasize gives, and reads
                 0 on a bridge whose address has 32 bits.
  sbdata1        Reads back the word written on a bridge with 64-bit data.

None of these accesses reaches the bus; each bridge's pass ends with a judged
bus write and read on the bridge. Every sbcs write of the sweep has bits 28:23
at 0, and the sweep does not access sbdata1 on a bridge with 32-bit data.

+DTP_J2A_DM_SWEEP_CASE selects one reproducer in place of the sweep. Each
writes 1s to one field that the specification fixes at 0, then reads it:

  sbcs_zero_field  sbcs bits 28:23, on every bridge.
  sbdata1_absent   sbdata1, on each bridge with 32-bit data.

The field must read 0. Every bridge is judged before a mismatch stops the
reproducer, and each bridge's pass ends with a judged bus write and read.
"""

from __future__ import annotations

import random

import cocotb
from env.dtp_types import (
    DMI_DATA_WIDTH,
    JTAG2AXI_TARGETS,
    DtpDmiOp,
    DtpDmReg,
    pack_sbcs,
)
from ocah_lib import OcahKnobs

from .dtp_jtag2axi_base_test_seq import dtp_jtag2axi_base_test_seq

# The words an active Debug Module reads back: data and progbuf, also while
# cmderr is 2; abstractauto, which keeps no bit a write cleared and reads 0 in
# bits 15:12; and the sbaddress1 and sbdata1 bits that the bridge's address and
# data widths give.
DM_RW_CHECK_ID = "CHK-J2A-DM-RW"
# abstractcs: datacount and progbufsize in their valid ranges, and the busy and
# cmderr that each abstract command, cmderr write and autoexec access leaves.
DM_CMD_CHECK_ID = "CHK-J2A-DM-CMD"
# The values an active Debug Module fixes: 0 from the data and progbuf words
# above the reported counts, haltsum0 to haltsum3, nextdm, command and sbcs
# bits 28:23, and from sbaddress1 and sbdata1 where the bridge's widths leave
# them out; the dmstatus fields of the one unavailable hart; the hartinfo
# datasize bound; and dmstatus and hartinfo, which a write leaves unchanged.
DM_RO_CHECK_ID = "CHK-J2A-DM-RO"
# Each knob flips bit 0 of every value its check expects, so the run must fail.
NEGATIVE_KNOBS = {
    DM_RW_CHECK_ID: "DTP_J2A_DM_RW_NEGATIVE",
    DM_CMD_CHECK_ID: "DTP_J2A_DM_CMD_NEGATIVE",
    DM_RO_CHECK_ID: "DTP_J2A_DM_RO_NEGATIVE",
}

_WORD = (1 << DMI_DATA_WIDTH) - 1
# Debug specification 0.13: the data and progbuf words a Debug Module can have,
# and the valid datacount and progbufsize values.
DATA_WORDS_MAX = 12
PROGBUF_WORDS_MAX = 16
DATACOUNT_MIN = 1
# abstractcs fields by bit position and width.
_ABSTRACTCS_FIELDS: dict[str, tuple[int, int]] = {
    "progbufsize": (24, 5),
    "busy": (12, 1),
    "cmderr": (8, 3),
    "datacount": (0, 4),
}
CMDERR_NOT_SUPPORTED = 2
CMDERR_CLEAR_ALL = 0x7
# cmdtype 0 access register, 1 quick access, 2 access memory.
DEFINED_CMDTYPES = (0, 1, 2)
CMDTYPE_LSB = 24
CMD_CONTROL_BITS = 24
# abstractauto: autoexecdata in bits 11:0, autoexecprogbuf in bits 31:16, and
# bits 15:12 read 0.
AUTOEXECPROGBUF_LSB = 16
ABSTRACTAUTO_ZERO_FIELD = 0xF << 12
# dmstatus fields the bridge fixes: version 2 in bits 3:0, authbusy 0 in bit 6,
# authenticated 1 in bit 7, the halted, running, unavailable and nonexistent
# pairs in bits 15:8 with only the unavailable pair at 1, and bits 21:20 and
# 31:23 at 0.
DMSTATUS_FIXED_MASK = 0xFF80_0000 | (0x3 << 20) | (0xFF << 8) | (0x3 << 6) | 0xF
DMSTATUS_FIXED = (0x3 << 12) | (1 << 7) | 0x2
# sbcs bits 28:23 read 0.
SBCS_ZERO_FIELD = 0x3F << 23
# hartinfo datasize in bits 15:12, at most DATA_WORDS_MAX.
HARTINFO_DATASIZE_LSB = 12
HARTINFO_DATASIZE_MASK = 0xF
SWEEP_CASE_PLUSARG = "DTP_J2A_DM_SWEEP_CASE"
REGISTERS_CASE = "registers"
SBCS_ZERO_FIELD_CASE = "sbcs_zero_field"
SBDATA1_ABSENT_CASE = "sbdata1_absent"
SWEEP_CASES = (REGISTERS_CASE, SBCS_ZERO_FIELD_CASE, SBDATA1_ABSENT_CASE)
SBCS_RESET = pack_sbcs(sbaccess=2)
# Reads of abstractcs that wait for busy 0 after a command write.
ABSTRACTCS_POLLS = 8
# Pass k walks bit positions k, k + WALK_PASSES, ... of each data and progbuf
# word, so WALK_PASSES passes walk every bit.
WALK_PASSES = 16


def sweep_case() -> str:
    """The case that ``+DTP_J2A_DM_SWEEP_CASE`` selects; the register sweep without it."""
    case = cocotb.plusargs.get(SWEEP_CASE_PLUSARG, REGISTERS_CASE)
    if case not in SWEEP_CASES:
        raise ValueError(f"+{SWEEP_CASE_PLUSARG}={case}: expected one of {', '.join(SWEEP_CASES)}")
    return case


def zero_field_targets(case: str) -> list[str]:
    """The bridges a reproducer visits: every bridge for sbcs bits 28:23, and each bridge
    with 32-bit data for sbdata1."""
    if case == SBCS_ZERO_FIELD_CASE:
        return list(JTAG2AXI_TARGETS)
    return [target for target, cfg in JTAG2AXI_TARGETS.items() if cfg.data_width <= DMI_DATA_WIDTH]


def abstractcs_fields(value: int) -> dict[str, int]:
    """Every ``abstractcs`` field by name."""
    return {
        name: (value >> lsb) & ((1 << width) - 1)
        for name, (lsb, width) in _ABSTRACTCS_FIELDS.items()
    }


def pack_abstractcs(**fields: int) -> int:
    """An ``abstractcs`` value from named fields; unnamed fields are 0."""
    value = 0
    for name, field_value in fields.items():
        lsb, width = _ABSTRACTCS_FIELDS[name]
        value |= (int(field_value) & ((1 << width) - 1)) << lsb
    return value


class dtp_jtag2axi_dm_csr_sweep_test_seq(dtp_jtag2axi_base_test_seq):
    """The Debug Module register sweep on each bridge in a seeded order, or the reproducer
    of one field fixed at 0 that ``+DTP_J2A_DM_SWEEP_CASE`` selects."""

    def __init__(
        self,
        name: str = "dtp_jtag2axi_dm_csr_sweep_test_seq",
        *,
        scenario_seed: int | None = None,
        random_count: int = 5,
    ) -> None:
        super().__init__(name, scenario_seed=scenario_seed, random_count=random_count)
        self._ledger_target: str | None = None
        self._data_count = 0
        self._progbuf_count = 0

    def bus_ledger_target(self) -> str | None:
        return self._ledger_target

    async def body(self) -> None:
        case = sweep_case()
        if case == REGISTERS_CASE:
            self.log_banner("Debug Module register sweep on every bridge")
        else:
            self.log_banner(f"Debug Module field fixed at 0: {case}")
        await self.enable_all_debug()
        await self.reset_tap()
        rng = self.rng("dm_csr_sweep")
        if case == REGISTERS_CASE:
            targets = list(JTAG2AXI_TARGETS)
            rng.shuffle(targets)
            for target in targets:
                await self.sweep_bridge(target, rng)
            return
        targets = zero_field_targets(case)
        rng.shuffle(targets)
        await self.zero_field_pass(case, targets, rng)

    async def sweep_bridge(self, target: str, rng: random.Random) -> None:
        """The register sweep of one bridge, then a judged bus write and read on it."""
        self._ledger_target = target
        self.open_bus_ledger()
        await self.activate_dm(target)
        await self.abstract_counts_case(target)
        await self.abstract_words_case(target, rng)
        await self.read_only_case(target, rng)
        await self.status_case(target, rng)
        await self.command_case(target, rng)
        await self.autoexec_case(target, rng)
        await self.cmderr_words_case(target, rng)
        await self.sba_high_words_case(target, rng)
        self.expect_no_bus_request(target, context=f"{target}.registers")
        await self.write_neighbour_then_read(
            target, self.random_target_addr(target, rng), rng, context=f"{target}.access"
        )
        self.close_bus_ledger()
        self._ledger_target = None
        self.log_summary(
            f"{target} register sweep complete",
            datacount=self._data_count,
            progbufsize=self._progbuf_count,
        )

    def check_dm_value(
        self, check_id: str, target: str, observed: int, expected: int, *, context: str
    ) -> None:
        """``check_id`` on one Debug Module value; the check's negative knob flips the
        expected bit 0."""
        if OcahKnobs.is_set(NEGATIVE_KNOBS[check_id]):
            expected ^= 0x1
        self.check_equal(
            self.target_evidence(target),
            check_id,
            observed,
            expected,
            context=(
                f"{context} target={target} observed=0x{observed:08x} expected=0x{expected:08x}"
            ),
        )

    # --- DMI access by address -------------------------------------------------
    async def write_words(self, target: str, words: dict[int, int], *, context: str) -> None:
        """Write each word of ``words`` to its Debug Module address, in order."""
        for address, word in words.items():
            await self.dmi_scan(
                target, address, word, DtpDmiOp.WRITE, context=f"{context}.0x{address:02x}"
            )

    async def read_words(self, target: str, addresses: list[int], *, context: str) -> list[int]:
        """Read each of ``addresses`` in order: each read scan captures the word of the
        read before it, and a NOP scan captures the last."""
        observed: list[int] = []
        for index, address in enumerate(addresses):
            captured = await self.dmi_scan(
                target, address, 0, DtpDmiOp.READ, context=f"{context}.0x{address:02x}"
            )
            if index > 0:
                observed.append(captured)
        observed.append(await self.dmi_scan(target, 0, 0, DtpDmiOp.NOP, context=f"{context}.fetch"))
        return observed

    def abstract_word_addresses(self) -> list[int]:
        """The data and progbuf words the Debug Module reports, data first."""
        data = [DtpDmReg.DATA0 + index for index in range(self._data_count)]
        progbuf = [DtpDmReg.PROGBUF0 + index for index in range(self._progbuf_count)]
        return data + progbuf

    def autoexec_bit(self, address: int) -> int:
        """The abstractauto bit of the data or progbuf word at ``address``."""
        if address >= DtpDmReg.PROGBUF0:
            return 1 << (AUTOEXECPROGBUF_LSB + address - DtpDmReg.PROGBUF0)
        return 1 << (address - DtpDmReg.DATA0)

    # --- abstractcs --------------------------------------------------------------
    async def abstract_counts_case(self, target: str) -> None:
        """abstractcs gives a datacount and a progbufsize in their valid ranges, with busy 0
        and cmderr 0."""
        ctx = f"{target}.abstractcs"
        observed = await self.dmi_read(target, DtpDmReg.ABSTRACTCS, context=ctx)
        fields = abstractcs_fields(observed)
        self._data_count = fields["datacount"]
        self._progbuf_count = fields["progbufsize"]
        in_range = (
            DATACOUNT_MIN <= self._data_count <= DATA_WORDS_MAX
            and self._progbuf_count <= PROGBUF_WORDS_MAX
        )
        self.check_dm_value(DM_CMD_CHECK_ID, target, int(in_range), 1, context=f"{ctx}.counts")
        await self.expect_abstractcs(target, cmderr=0, context=ctx)
        self.log.info(
            "%s: datacount=%d progbufsize=%d", target, self._data_count, self._progbuf_count
        )

    def expected_abstractcs(self, cmderr: int) -> int:
        """``abstractcs`` with no command in progress and ``cmderr``."""
        return pack_abstractcs(
            progbufsize=self._progbuf_count, cmderr=cmderr, datacount=self._data_count
        )

    async def expect_abstractcs(self, target: str, *, cmderr: int, context: str) -> None:
        """Read abstractcs until busy is 0, at most ABSTRACTCS_POLLS times, and judge it
        against ``cmderr``."""
        observed = await self.dmi_read(target, DtpDmReg.ABSTRACTCS, context=context)
        for _ in range(ABSTRACTCS_POLLS - 1):
            if abstractcs_fields(observed)["busy"] == 0:
                break
            observed = await self.dmi_read(target, DtpDmReg.ABSTRACTCS, context=context)
        self.check_dm_value(
            DM_CMD_CHECK_ID,
            target,
            observed,
            self.expected_abstractcs(cmderr),
            context=f"{context}.abstractcs",
        )

    async def write_abstractcs(
        self, target: str, clear: int, rng: random.Random, *, context: str
    ) -> None:
        """Write ``clear`` to cmderr, with seeded bits in every other field, none of which
        a write changes."""
        cmderr_lsb, cmderr_width = _ABSTRACTCS_FIELDS["cmderr"]
        cmderr_field = ((1 << cmderr_width) - 1) << cmderr_lsb
        value = (rng.getrandbits(DMI_DATA_WIDTH) & ~cmderr_field) | (clear << cmderr_lsb)
        await self.dmi_write(target, DtpDmReg.ABSTRACTCS, value, context=f"{context}.abstractcs")

    async def clear_cmderr(self, target: str, rng: random.Random, *, context: str) -> None:
        """Clear cmderr with a write of 1s and judge abstractcs."""
        await self.write_abstractcs(target, CMDERR_CLEAR_ALL, rng, context=f"{context}.clear")
        await self.expect_abstractcs(target, cmderr=0, context=f"{context}.clear")

    # --- data and progbuf ----------------------------------------------------------
    def word_passes(self, count: int, rng: random.Random) -> list[list[int]]:
        """Word lists for ``count`` registers: walking one and walking zero at this pass's
        bit positions, then seeded random words.

        At walking position ``position``, register ``index`` gets bit
        ``(position + index) % 32``.
        """
        positions = range(self.loop_index % WALK_PASSES, DMI_DATA_WIDTH, WALK_PASSES)
        passes: list[list[int]] = []
        for invert in (0, _WORD):
            for position in positions:
                words = []
                for index in range(count):
                    words.append((1 << ((position + index) % DMI_DATA_WIDTH)) ^ invert)
                passes.append(words)
        for _ in range(self.random_count):
            passes.append([rng.getrandbits(DMI_DATA_WIDTH) for _ in range(count)])
        return passes

    async def abstract_words_case(self, target: str, rng: random.Random) -> None:
        """Each data and progbuf word the Debug Module reports reads back every word
        written to it."""
        ctx = f"{target}.words"
        addresses = self.abstract_word_addresses()
        passes = self.word_passes(len(addresses), rng)
        for number, words in enumerate(passes):
            self.log_iteration(number + 1, len(passes), "%s data and progbuf words", target)
            await self.write_words(target, dict(zip(addresses, words)), context=ctx)
            observed = await self.read_words(target, addresses, context=ctx)
            for address, word, value in zip(addresses, words, observed):
                self.check_dm_value(
                    DM_RW_CHECK_ID, target, value, word, context=f"{ctx}.0x{address:02x}"
                )

    async def read_only_case(self, target: str, rng: random.Random) -> None:
        """The data and progbuf words above the reported counts, haltsum0 to haltsum3, and
        nextdm read 0 after a write of a seeded word."""
        ctx = f"{target}.read_only"
        addresses = [DtpDmReg.DATA0 + index for index in range(self._data_count, DATA_WORDS_MAX)]
        addresses += [
            DtpDmReg.PROGBUF0 + index for index in range(self._progbuf_count, PROGBUF_WORDS_MAX)
        ]
        addresses += [
            DtpDmReg.HALTSUM0,
            DtpDmReg.HALTSUM1,
            DtpDmReg.HALTSUM2,
            DtpDmReg.HALTSUM3,
            DtpDmReg.NEXTDM,
        ]
        words = {address: rng.getrandbits(DMI_DATA_WIDTH) | 1 for address in addresses}
        await self.write_words(target, words, context=ctx)
        observed = await self.read_words(target, addresses, context=ctx)
        for address, value in zip(addresses, observed):
            self.check_dm_value(DM_RO_CHECK_ID, target, value, 0, context=f"{ctx}.0x{address:02x}")

    async def status_case(self, target: str, rng: random.Random) -> None:
        """dmstatus reads the fields the bridge fixes, hartinfo a datasize of 12 or less, and
        a write of a seeded word changes neither dmstatus nor hartinfo."""
        ctx = f"{target}.status"
        addresses = [DtpDmReg.DMSTATUS, DtpDmReg.HARTINFO]
        reads_before = await self.read_words(target, addresses, context=ctx)
        self.check_dm_value(
            DM_RO_CHECK_ID,
            target,
            reads_before[0] & DMSTATUS_FIXED_MASK,
            DMSTATUS_FIXED,
            context=f"{ctx}.dmstatus_fixed",
        )
        datasize = (reads_before[1] >> HARTINFO_DATASIZE_LSB) & HARTINFO_DATASIZE_MASK
        self.check_dm_value(
            DM_RO_CHECK_ID,
            target,
            int(datasize <= DATA_WORDS_MAX),
            1,
            context=f"{ctx}.hartinfo_datasize datasize={datasize} max={DATA_WORDS_MAX}",
        )
        words = {address: rng.getrandbits(DMI_DATA_WIDTH) for address in addresses}
        await self.write_words(target, words, context=ctx)
        reads_after = await self.read_words(target, addresses, context=ctx)
        for address, read_before, read_after in zip(addresses, reads_before, reads_after):
            self.check_dm_value(
                DM_RO_CHECK_ID, target, read_after, read_before, context=f"{ctx}.0x{address:02x}"
            )

    # --- command and autoexec ------------------------------------------------------
    def seeded_commands(self, rng: random.Random) -> list[int]:
        """Each defined cmdtype, then seeded reserved ones, all with seeded control, and the
        all-zero and all-one commands."""
        cmdtypes = list(DEFINED_CMDTYPES)
        cmdtypes += [rng.randint(len(DEFINED_CMDTYPES), 0xFF) for _ in range(self.random_count)]
        commands = [
            (cmdtype << CMDTYPE_LSB) | rng.getrandbits(CMD_CONTROL_BITS) for cmdtype in cmdtypes
        ]
        return commands + [0, _WORD]

    async def command_case(self, target: str, rng: random.Random) -> None:
        """Each command ends with cmderr 2. A command written while cmderr is 2 leaves it
        there; command reads 0. A write of 1s to some cmderr bits clears those bits."""
        for number, command in enumerate(self.seeded_commands(rng)):
            ctx = f"{target}.command{number}"
            await self.dmi_write(target, DtpDmReg.COMMAND, command, context=f"{ctx}.command")
            await self.expect_abstractcs(target, cmderr=CMDERR_NOT_SUPPORTED, context=ctx)
            await self.dmi_write(
                target, DtpDmReg.COMMAND, rng.getrandbits(DMI_DATA_WIDTH), context=f"{ctx}.ignored"
            )
            await self.expect_abstractcs(
                target, cmderr=CMDERR_NOT_SUPPORTED, context=f"{ctx}.ignored"
            )
            observed = await self.dmi_read(target, DtpDmReg.COMMAND, context=f"{ctx}.command")
            self.check_dm_value(DM_RO_CHECK_ID, target, observed, 0, context=f"{ctx}.command")
            clear = rng.getrandbits(3)
            await self.write_abstractcs(target, clear, rng, context=f"{ctx}.partial")
            await self.expect_abstractcs(
                target, cmderr=CMDERR_NOT_SUPPORTED & ~clear, context=f"{ctx}.partial"
            )
            await self.clear_cmderr(target, rng, context=ctx)

    async def write_abstractauto(self, target: str, written: int, *, context: str) -> int:
        """Write abstractauto and return its read, which holds no bit that the write
        cleared and no bit of 15:12."""
        await self.dmi_write(target, DtpDmReg.ABSTRACTAUTO, written, context=context)
        observed = await self.dmi_read(target, DtpDmReg.ABSTRACTAUTO, context=context)
        cleared = (~written & _WORD) | ABSTRACTAUTO_ZERO_FIELD
        self.check_dm_value(
            DM_RW_CHECK_ID,
            target,
            observed & cleared,
            0,
            context=f"{context}.abstractauto written=0x{written:08x}",
        )
        return observed

    async def autoexec_case(self, target: str, rng: random.Random) -> None:
        """An access of a word whose abstractauto bit reads 1 runs the command again, which
        ends with cmderr 2; an access of a word whose bit reads 0 runs nothing."""
        ctx = f"{target}.autoexec"
        command = rng.getrandbits(DMI_DATA_WIDTH)
        await self.dmi_write(target, DtpDmReg.COMMAND, command, context=f"{ctx}.command")
        await self.expect_abstractcs(target, cmderr=CMDERR_NOT_SUPPORTED, context=ctx)
        await self.clear_cmderr(target, rng, context=ctx)
        addresses = self.abstract_word_addresses()
        for written in (_WORD, rng.getrandbits(DMI_DATA_WIDTH)):
            enabled = await self.write_abstractauto(target, written, context=ctx)
            rng.shuffle(addresses)
            for address in addresses:
                access_ctx = f"{ctx}.0x{address:02x}"
                await self.access_word(target, address, rng, context=access_ctx)
                if enabled & self.autoexec_bit(address):
                    await self.expect_abstractcs(
                        target, cmderr=CMDERR_NOT_SUPPORTED, context=access_ctx
                    )
                    await self.clear_cmderr(target, rng, context=access_ctx)
                else:
                    await self.expect_abstractcs(target, cmderr=0, context=access_ctx)
        await self.write_abstractauto(target, 0, context=f"{ctx}.off")

    async def cmderr_words_case(self, target: str, rng: random.Random) -> None:
        """With cmderr 2 and every abstractauto bit set, each data and progbuf word reads
        back a seeded word written to it, and cmderr stays 2."""
        ctx = f"{target}.cmderr_words"
        await self.write_abstractauto(target, _WORD, context=ctx)
        command = rng.getrandbits(DMI_DATA_WIDTH)
        await self.dmi_write(target, DtpDmReg.COMMAND, command, context=f"{ctx}.command")
        await self.expect_abstractcs(target, cmderr=CMDERR_NOT_SUPPORTED, context=ctx)
        addresses = self.abstract_word_addresses()
        words = [rng.getrandbits(DMI_DATA_WIDTH) for _ in addresses]
        await self.write_words(target, dict(zip(addresses, words)), context=ctx)
        observed = await self.read_words(target, addresses, context=ctx)
        for address, word, value in zip(addresses, words, observed):
            self.check_dm_value(
                DM_RW_CHECK_ID, target, value, word, context=f"{ctx}.0x{address:02x}"
            )
        await self.expect_abstractcs(target, cmderr=CMDERR_NOT_SUPPORTED, context=f"{ctx}.after")
        await self.clear_cmderr(target, rng, context=ctx)
        await self.write_abstractauto(target, 0, context=f"{ctx}.off")

    async def access_word(
        self, target: str, address: int, rng: random.Random, *, context: str
    ) -> None:
        """A seeded read or write of the word at ``address``."""
        if rng.getrandbits(1):
            await self.dmi_scan(target, address, 0, DtpDmiOp.READ, context=f"{context}.read")
            return
        await self.dmi_scan(
            target,
            address,
            rng.getrandbits(DMI_DATA_WIDTH),
            DtpDmiOp.WRITE,
            context=f"{context}.write",
        )

    # --- System Bus Access registers -------------------------------------------------
    async def sba_high_words_case(self, target: str, rng: random.Random) -> None:
        """sbaddress1 holds the address bits that sbasize gives above 31, and on a bridge with
        64-bit data sbdata1 holds data bits 63:32; neither write starts an access."""
        ctx = f"{target}.high_words"
        cfg = self.target_cfg(target)
        address_bits = max(cfg.addr_width - DMI_DATA_WIDTH, 0)
        address_check = DM_RW_CHECK_ID if address_bits else DM_RO_CHECK_ID
        for word in (_WORD, rng.getrandbits(DMI_DATA_WIDTH)):
            await self.dmi_write(target, DtpDmReg.SBADDRESS1, word, context=f"{ctx}.sbaddress1")
            observed = await self.dmi_read(target, DtpDmReg.SBADDRESS1, context=f"{ctx}.sbaddress1")
            self.check_dm_value(
                address_check,
                target,
                observed,
                word & ((1 << address_bits) - 1),
                context=f"{ctx}.sbaddress1",
            )
            if cfg.data_width <= DMI_DATA_WIDTH:
                continue
            await self.dmi_write(target, DtpDmReg.SBDATA1, word, context=f"{ctx}.sbdata1")
            observed = await self.dmi_read(target, DtpDmReg.SBDATA1, context=f"{ctx}.sbdata1")
            self.check_dm_value(DM_RW_CHECK_ID, target, observed, word, context=f"{ctx}.sbdata1")

    # --- fields fixed at 0 ---------------------------------------------------------
    async def zero_field_pass(self, case: str, targets: list[str], rng: random.Random) -> None:
        """``CHK-J2A-DM-RO`` on the field of ``case`` on each bridge of ``targets``, judged
        after the bridge's judged bus write and read, and recorded for each bridge before a
        mismatch stops the pass."""
        failed: list[str] = []
        expected = int(OcahKnobs.is_set(NEGATIVE_KNOBS[DM_RO_CHECK_ID]))
        for number, target in enumerate(targets):
            self.log_iteration(number + 1, len(targets), "%s %s", target, case)
            ctx = f"{target}.zero_fields"
            self._ledger_target = target
            self.open_bus_ledger()
            await self.activate_dm(target)
            if case == SBCS_ZERO_FIELD_CASE:
                name = "sbcs_28_23"
                observed = await self.sbcs_zero_field(target, rng)
            else:
                name = "sbdata1"
                observed = await self.sbdata1_absent(target)
            self.expect_no_bus_request(target, context=ctx)
            await self.write_neighbour_then_read(
                target, self.random_target_addr(target, rng), rng, context=f"{target}.access"
            )
            self.close_bus_ledger()
            self._ledger_target = None
            field_ctx = f"{ctx}.{name}"
            context = (
                f"{field_ctx} target={target} observed=0x{observed:08x} expected=0x{expected:08x}"
            )
            recorder = self.target_evidence(target)
            if not recorder.expect_equal(DM_RO_CHECK_ID, observed, expected, context=context):
                failed.append(field_ctx)
        if failed:
            raise AssertionError(f"{DM_RO_CHECK_ID} FAIL: fields not 0: {' '.join(failed)}")

    async def sbcs_zero_field(self, target: str, rng: random.Random) -> int:
        """Write 1s to sbcs bits 28:23 with seeded writable fields, restore sbcs, and return
        bits 28:23 of the read."""
        ctx = f"{target}.zero_fields"
        written = SBCS_ZERO_FIELD | pack_sbcs(
            sbreadonaddr=rng.getrandbits(1),
            sbaccess=rng.getrandbits(3),
            sbautoincrement=rng.getrandbits(1),
            sbreadondata=rng.getrandbits(1),
        )
        await self.dmi_write(target, DtpDmReg.SBCS, written, context=f"{ctx}.sbcs")
        sbcs = await self.dmi_read(target, DtpDmReg.SBCS, context=f"{ctx}.sbcs")
        await self.dmi_write(target, DtpDmReg.SBCS, SBCS_RESET, context=f"{ctx}.sbcs_restore")
        return sbcs & SBCS_ZERO_FIELD

    async def sbdata1_absent(self, target: str) -> int:
        """Write 1s to sbdata1 and return its read."""
        ctx = f"{target}.zero_fields.sbdata1"
        await self.dmi_write(target, DtpDmReg.SBDATA1, _WORD, context=ctx)
        return await self.dmi_read(target, DtpDmReg.SBDATA1, context=ctx)
