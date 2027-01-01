# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Each completed CSRNG Generate command carries exactly glen blocks, with glen shortened to 4.

With the default glen no Generate completes inside the block budget, so CHK4's
legality loop never runs ("segmentation NOT EXERCISED"). Two independent reasons,
both needed to close it:

  * ``EDN.BOOT_GEN_CMD`` resets to ``glen=4095``. ``EDN_CTRL_AUTO`` sets
    ``BOOT_REQ``, and in boot-time request mode the EDN issues the instantiate and
    the boot Generate itself (``vendor/lowRISC/opentitan/upstream/hw/ip/edn/doc/
    theory_of_operation.md``:30-37), so the Generate is the boot command, not
    ``GENERATE_CMD``. Programming only ``GENERATE_CMD`` (the default
    ``SepEntropyCfg.glen`` path) does not shorten that command.
  * Even after the boot generate is shortened, the length must be short enough
    that a command completes inside the block budget.

This test sets ``SepEntropyCfg(glen=4, program_boot_generate=True,
generate_cmd_glen=8)``. That one object programs ``BOOT_GEN_CMD`` and the golden with
glen 4 and ``GENERATE_CMD`` with glen 8, so a Generate that EDN takes from
``GENERATE_CMD`` has another word and another length. The level of the
``GENERATE_CMD`` FIFO shows that one word landed there, not its value. ``program_boot_generate``
defaults to False, which keeps the one-open-command CHK4 budget of a test that does
not set it.

What this proves:
  * ``gen_last`` is observed asserted at the end of a Generate command;
  * the command carries exactly ``cfg.glen`` blocks -- a segment of
    any other length fails (the generate repeats until the ``glen`` count is
    matched, ``vendor/lowRISC/opentitan/upstream/hw/ip/csrng/doc/
    theory_of_operation.md``:44-46);
  * CSRNG returns those blocks to EDN: the genbits port hands over exactly ``cfg.glen``
    blocks, equal in order to the blocks that CHK4 grades at the CTR_DRBG output ("The
    `glen` field defines how many 128-bit words are to be returned to the application
    interface", CSRNG ``theory_of_operation.md``:247). A command stage that loses, repeats
    or changes a block fails;
  * CSRNG acknowledges that Generate with status 0 ("an `ack` response and status will be
    returned to the application interface once the command has been completely
    processed", CSRNG ``theory_of_operation.md``:33): ``EDN.HW_CMD_STS`` reads
    ``CMD_TYPE`` = generate, ``CMD_ACK`` = 1 and ``CMD_STS`` = 0 (SUCCESS);
  * EDN hands CSRNG exactly one Generate, the programmed ``BOOT_GEN_CMD`` ("used as the
    value for the `generate` command at boot time",
    ``vendor/lowRISC/opentitan/upstream/hw/ip/edn/data/edn.hjson``:285), from before
    the EDN enable until ``SECOND_GEN_WINDOW`` clocks after the poll loop sees the
    command acknowledged. Boot-time request mode has "a single `generate` command"
    (``vendor/lowRISC/opentitan/upstream/hw/ip/edn/data/edn.hjson``:107), and another one
    "can only be issued after exiting boot-time request mode" (EDN
    ``theory_of_operation.md``:37). A second word that EDN presents and CSRNG never
    accepts also fails;
  * the ``GENERATE_CMD`` FIFO holds one word at the end, the one the test writes
    ("Writing this register will fill a FIFO with up to 13 command words",
    ``vendor/lowRISC/opentitan/overlay/regs/edn/regs/gen/adoc/edn.adoc``:241);
  * CHK1..CHK4: the decorrelator, conditioning, seed and genbits stages are
    bit-exact, each golden computed from the DUT stream at the input of its stage.
    The BIW lane mix is not graded.

Not proven here: bit-exactness *across* a trailing CTR_DRBG Update boundary.
The test grades the one boot Generate; see the class docstring.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly
from env.sep_edn_word_tap import EdnWordTap, GenbitsTap
from env.sep_reg_meta import EDN, sym
from sep_base_test import sep_base_test
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_bringup_seq import SepEntropyCfg
from seq_lib.sep_km_mem_smoke_seq import sep_km_release_seq

# Short enough that one Generate completes inside the budget, and > 1
# so a command still spans multiple beats (glen=1 would make every beat a
# boundary and hide an off-by-one in the countdown).
SEGMENTATION_GLEN = 4
# GENERATE_CMD holds another legal length, so the port word and the block count name
# BOOT_GEN_CMD as the source of the Generate.
GENERATE_CMD_GLEN = 2 * SEGMENTATION_GLEN
# Poll window for the acknowledged Generate command, sized with margin; the loop exits
# once the command retires.
POLL_ITERATIONS = 400
POLL_CYCLES = 200
# clk_i cycles after the acknowledged Generate in which EDN must send no other Generate.
SECOND_GEN_WINDOW = 2_000
EDN_HW_CMD_STS = sym("EDN_HW_CMD_STS_REG_ADDR")


def _hw_sts(value: int, field: str) -> int:
    """One field of an ``EDN.HW_CMD_STS`` read."""
    meta = EDN.fields("HW_CMD_STS")[field]
    return (value & meta["bm"]) >> meta["bp"]


@pyuvm.test()
class sep_drbg_gen_segmentation_test(sep_base_test):
    """A completed Generate at glen=4 carries exactly 4 blocks, and CHK1..CHK4 stay bit-exact.

    Not claimed: bit-exactness across a trailing CTR_DRBG Update boundary. The
    Update fires after the last block of a command and this test completes
    exactly one command, so no golden-compared block lands on its far side.
    EDN stays in boot-time request mode, where it issues one Generate;
    CHK-SEGMENTATION requires exactly one on the EDN command port. Reaching the
    boundary needs a second Generate commanded, which this test does not do.
    """

    async def run_scenario(self) -> None:
        await self.bring_up_no_cpu()

        # glen feeds the golden and, with program_boot_generate, BOOT_GEN_CMD, which is
        # the command BOOT_REQ issues (reset glen=4095). GENERATE_CMD gets another glen.
        cfg = SepEntropyCfg(
            glen=SEGMENTATION_GLEN,
            program_boot_generate=True,
            generate_cmd_glen=GENERATE_CMD_GLEN,
            chk2_source=self.esrc_chk2_source(),
        )

        tap = EdnWordTap(self)
        blocks = GenbitsTap(self)
        await self.bring_up_entropy(cfg=cfg, strict=True)

        # Release KM after the shared TRNG reset, matching the smoke test.
        # SepEsrcConfigSeq preserves the reset register's hardware default while
        # pulsing the TRNG bit, and that default keeps KM held.
        await self.start_seq(sep_km_release_seq("km_release"))

        # Under +skip_fuse_sense ENTROPY_DBG is off, so the scoreboard takes the
        # conditioned words from the FIFO-input tap (esrc_chk2_source() is
        # "backdoor") and the drain is a no-op.
        # A FIFO_RDATA source starts its drain here, after the last bring-up write,
        # so it does not contend the AXI sequencer with the bring-up writes.
        self.start_fifo_drain()

        assert await self.wait_genbits(), "CSRNG CTR_DRBG never produced genbits"
        assert await self.wait_km_entropy_handshake(), "KM never handshook a genbits word"
        assert await self.wait_km_consumed_word(), "KM never consumed a genbits word"
        # The non-zero poll above only says the KM CPU reached its store. Compare
        # the stored word against the word the DUT delivered on the AXIS endpoint,
        # so the SRAM landing is a value check and not a liveness marker.
        self.check_km_sram_word_matches_consumed()

        # Let the one boot Generate retire. gen_last marks its last block; CMD_ACK is the
        # CSRNG acknowledge of the command that CMD_TYPE names.
        sb = self.drbg_sb
        generate = cfg.edn_boot_generate_cmd
        reg = SepAxiRegDriver(self)
        hw_sts = 0
        for _ in range(POLL_ITERATIONS):
            hw_sts = await reg._rd(EDN_HW_CMD_STS)
            if (
                sb.results["CHK4_genbits"].dut_items >= SEGMENTATION_GLEN
                and sb.completed_generate_lengths()
                and _hw_sts(hw_sts, "CMD_TYPE") == generate & 0xF
                and _hw_sts(hw_sts, "CMD_ACK") == 1
            ):
                break
            await ClockCycles(cocotb.top.clk_i, POLL_CYCLES)

        await ClockCycles(cocotb.top.clk_i, SECOND_GEN_WINDOW)
        # The taps sample in ReadOnly, so the last clock of the window is in their records.
        await ReadOnly()
        await tap.stop()
        await blocks.stop()
        # edn_cmd_fifo_depth_o[7:4] is the level of the GENERATE_CMD FIFO.
        generate_cmd_words = self.rd(cocotb.top.edn_cmd_fifo_depth_o, 0xF0) >> 4

        await self.check_entropy_alerts_zero()
        await self.stop_fifo_drain()

        # clen is 0 in both boot commands, so every word on the port is a header; acmd is
        # bits 3:0. A second Generate that stalls gives no genbits beat, so the commands
        # are counted on the port and not from the scoreboard; offers also counts a word
        # that CSRNG never accepts.
        gens = [w for w in tap.words if w & 0xF == generate & 0xF]
        segments = dict(sb.completed_generate_lengths())
        open_blocks = sb.open_generate_remaining()
        genbits = sb.results["CHK4_genbits"].dut_items
        fields = (
            f"generate_commands={len(gens)} window_clk={SECOND_GEN_WINDOW} "
            f"port_words={[f'0x{w:08x}' for w in tap.words]} "
            f"expected_generate=0x{generate:08x} unknown_clocks={tap.unknown_clocks} "
            f"offers={tap.offers} generate_cmd_words={generate_cmd_words} "
            f"hw_cmd_type={_hw_sts(hw_sts, 'CMD_TYPE')} "
            f"hw_cmd_ack={_hw_sts(hw_sts, 'CMD_ACK')} hw_cmd_sts={_hw_sts(hw_sts, 'CMD_STS')} "
            f"blocks_per_command={segments} open_blocks={open_blocks} genbits={genbits} "
            f"blocks_returned={len(blocks.returned)} "
            f"returned_eq_made={int(blocks.returned == blocks.made)} "
            f"returned_unknown_clocks={blocks.unknown_clocks} "
            f"glen={SEGMENTATION_GLEN} generate_cmd_glen={GENERATE_CMD_GLEN}"
        )
        assert (
            gens == [generate]
            and tap.unknown_clocks == 0
            and tap.offers == len(tap.words)
            and generate_cmd_words == 1
            and _hw_sts(hw_sts, "CMD_TYPE") == generate & 0xF
            and _hw_sts(hw_sts, "CMD_ACK") == 1
            and _hw_sts(hw_sts, "CMD_STS") == 0
            and segments == {SEGMENTATION_GLEN: 1}
            and open_blocks == 0
            and genbits == SEGMENTATION_GLEN
            and len(blocks.returned) == SEGMENTATION_GLEN
            and blocks.returned == blocks.made
            and blocks.unknown_clocks == 0
        ), f"CHK-SEGMENTATION FAIL: {fields}"
        self.logger.info(
            "CHK-SEGMENTATION PASS: %s. The trailing Update is NOT observed: no "
            "golden-compared block lands on its far side in this test",
            fields,
        )

        # report() grades CHK1..CHK4 bit-exact on every block of the completed
        # command.
        assert sb.report()
