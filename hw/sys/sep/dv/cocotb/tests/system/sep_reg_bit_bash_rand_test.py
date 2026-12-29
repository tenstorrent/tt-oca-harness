# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every walked SEP CSR reads its reset value; write-lands registers move exactly their usable bits.

Run mode: no_cpu with +skip_fuse_sense. RANDCFG: block order and complement-vs-ones
order come from the run seed. The reset walk is the inventory after
reasoned skips, not the raw OFFSET export.

The walk is per 32-bit word. A 64-bit or 256-bit register is one row per word,
each at its own address and graded under that word's reset and masks, so an
upper-word field (the filter ``locked`` bit, the remap ``valid`` bit, the high
address bits) is reset-compared like a low-word one. Upper-word bits that no
field holds have no stated read value: an upper word is graded only on its
field bits, and an upper word with no field is skipped. In word 0, bits that no
field holds leave the reset compare and are logged as INFO-RESET-NOFIELD;
for a register of the write or storage-touch walk, CHK-RO or CHK-BLOCK-TOUCH
writes their complement and grades them as unchanged, and the restore readback
compares them with the value before the first write. For every other register they
are logged only. The skips
below apply per word as well.

Two of those skips are read off the RDL rather than named: a write-only
register returns no storage on a read, and a read-only register the RDL gives
no reset value is driven by hardware, so the generated DEFAULT is a field
default and not a POR value. Both read back 0 against a DEFAULT of 0 in most
cases, so keeping them would pass without the DUT having shown anything. The
ABR identity registers in that second group have no value in any SEP document,
so no leaf grades a value for them; sep_abr_access_size_test,
sep_abr_pipelined_read_matrix_test and sep_abr_concurrent_rw_test check their
access behaviour (CHK-ABR-ID-REF). The entropy-pool pair is graded by
sep_entropy_pool_aperture_test.

The same rule applies per field. A field the RDL gives no reset value has no
POR value, and the generated DEFAULT holds a 0 placeholder for it. A word made
only of such fields is skipped (HMAC DIGEST_*, MSG_LENGTH_*); a word with some
stays in the walk, and CHK-RESET masks those bits out of its compare (HMAC
CFG.hmac_en/sha_en). The bits of a write-only field in a register that
software can read have no stated read value, and CHK-RESET masks them out too
(Secure DMA CONTROL.ABORT, ENTROPY_SOURCE NOISE_OBS_CTRL.FLUSH). Full-mask write-lands covers the scratch-cold,
scratch-warm and CPU_CTRL registers; the inbound START/END registers use the
wrap model.

Write-lands is the anti-vacuity control: a complement write must move
exactly the software-usable mask bits. Inbound-filter START/END use the
full export mask and compare readback to the same-beat wrap model
(peer at reset). Remap and outbound-filter banks are reset-checked
only: an unprogrammed alias region still rewrites a live beat.

The masked storage touch adds a frontdoor RW proof for every register the
safety gate admits -- ``touch_reason`` clear (plain storage) AND
``side_effect_reason`` clear (the write is on no side-effect exclusion). A
write of some of these registers also acts on the block, such as the error
pulse of CSRNG and EDN ``ERR_CODE_TEST``; the touch grades storage only, and
every reset read is done by then. The touch does this:
write seed-derived ``x`` inside the software-usable mask and the complement of
the word-0 bits that no field holds and of the reserved fields that software
can only read, check ``(readback & mask) == (x & mask)`` and that the other
bits did not move, restore reset. No key / lock / remap /
outbound filter / GO. The seed picks the values and the block order, not the
register set, so the touch count is the same at every seed. Always-on
threshold registers stay busy until ``prim_reg_cdc`` finishes on
``clk_wdt_i``; this sweep runs that clock at eight core periods so the
readback retires inside the AXI timeout.

CSRNG, EDN and ENTROPY_SOURCE reach the write side through this gate; those
rows are the write coverage of the entropy complex CSRs. A write to
``RING_OSC_CTRL`` or ``GENERATOR_<n>_SAMPLE_CLK_CONFIG`` runs with every
generator disabled (``RING_OSC_ENABLE`` = 0, restored after): software changes
a lane's sample-clock source or divide only while that generator is disabled.
CTRL-GEN-OFF reads ``RING_OSC_ENABLE`` back after the disable (0) and after the
restore (its reset value) in every window. CTRL-RANDCFG counts those windows.
HMAC and OTBN contribute INTR_ENABLE only -- the generated interrupt shim.
KMAC adds its prefix words, entropy period and shadowed refresh threshold.
These rows are block decode/storage evidence, not evidence about the engine.

AES IV_0..3 and DATA_OUT_0..3 leave the CHK-RESET compare. The RDL declares a
reset of 0, but aes.hjson:550,563,607,620 and programmers_guide.md:8-11 state
that the reset also clears these registers with pseudo-random data shortly
afterwards, so no exact reset read value is stated. Each of the eight rows is
read and logged as ``INFO-RESET-AES-SCRUB`` with its RDL reset; only its OKAY
response is graded (CHK-RESET).
CTRL-RANDCFG counts them as their own walk.

CHK-HMAC-STATUS-POR: after ``bring_up_no_cpu()`` and before any HMAC access or
HMAC ``SW_RESET_N`` change, HMAC STATUS reads ``hmac_idle`` = 1 and
``fifo_empty`` = 1 (hmac.hjson:384-393; the RDL reset of those fields).
``fifo_full``, ``fifo_depth`` and the other bits have no stated reset and are
logged in the same line, not graded.
"""

from __future__ import annotations

import pyuvm
from sep_base_test import sep_base_test
from sep_reg_meta import HMAC
from seq_lib.sep_aes_seq import AES_DATA_OUT, AES_IV
from seq_lib.sep_hmac_seq import HMAC_STATUS, SepHmac
from seq_lib.sep_reg_bit_bash_seq import (
    SepRegBitBash,
    SepRegBitBashCfg,
    needs_gen_off,
    nofield_bits,
    write_mask,
)

# AES registers whose reset is followed by a pseudo-random clear: logged, not graded.
AES_SCRUB_ADDRS = frozenset(AES_IV + AES_DATA_OUT)
# HMAC STATUS fields with a stated reset value.
HMAC_POR_FIELDS = ("hmac_idle", "fifo_empty")


@pyuvm.test()
class sep_reg_bit_bash_rand_test(sep_base_test):
    """Reset + write-bash + masked storage touch of the SEP register export."""

    required_evidence = ("CHK-HMAC-STATUS-POR",)

    async def run_scenario(self) -> None:
        cfg = SepRegBitBashCfg(self.random_seed())
        self.logger.info("bit-bash config: %s", cfg.summary())
        # Threshold writes return on clk_i. prim_reg_cdc then holds the register
        # busy until the pulse synchronizer finishes on clk_wdt_i, and the next
        # read waits for that. Eight core periods keeps the handshake inside the
        # AXI timeout. The readback compare is still the written value.
        self.cfg.wdt_clk_period_ns = 8 * self.cfg.sys_clk_period_ns
        self.logger.info(
            "WDT sim-timing knob: clk_wdt=%s ns (8x core) so a threshold "
            "readback retires inside the AXI timeout",
            self.cfg.wdt_clk_period_ns,
        )
        await self.bring_up_no_cpu()
        await self._chk_hmac_status_por()
        bash = SepRegBitBash(self, cfg.gen_enable)

        reset_fails: list[str] = []
        n_scrub = 0
        for info in cfg.reset_regs:
            if info.addr in AES_SCRUB_ADDRS:
                resp, got = await bash._rd(info.addr, name=f"{info.block}_{info.label}")
                n_scrub += 1
                self.logger.info(
                    "INFO-RESET-AES-SCRUB %s.%s @0x%08x resp=%d read=0x%08x rdl_reset=0x%08x "
                    "chk=CHK-RESET",
                    info.block,
                    info.label,
                    info.addr,
                    resp,
                    got,
                    info.reset,
                )
                if resp != 0:
                    reset_fails.append(
                        f"CHK-RESET FAIL: {info.block}.{info.label} @0x{info.addr:08x} "
                        f"resp={resp}, expected OKAY"
                    )
                continue
            miss = await bash.check_reset(info)
            if miss is not None:
                reset_fails.append(miss)
        # Construction guard: the walk holds each AES scrub register exactly once.
        assert n_scrub == len(AES_SCRUB_ADDRS), (
            f"INFO-RESET-AES-SCRUB matched {n_scrub} walk rows, want {len(AES_SCRUB_ADDRS)}"
        )
        if reset_fails:
            for line in reset_fails:
                self.logger.error(line)
            raise AssertionError(
                f"CHK-RESET FAIL: {len(reset_fails)} register word(s) missed the "
                f"exported reset ({bash.reset_ok} matched)"
            )
        nofield = {
            i.addr for i in cfg.reset_regs if i.addr not in AES_SCRUB_ADDRS and nofield_bits(i)
        }
        written = {i.addr for i in cfg.write_regs} | {i.addr for i, _x in cfg.touch_regs}
        self.logger.info(
            "CHK-RESET PASS: %d register word(s) matched the exported reset; %d of them "
            "under a mask that drops fields with no RDL reset, write-only fields or bits no "
            "field holds; %d row(s) with such word-0 bits logged as INFO-RESET-NOFIELD, %d of "
            "them graded on those bits by the write or touch walk; %d AES IV/DATA_OUT "
            "row(s) logged as INFO-RESET-AES-SCRUB",
            bash.reset_ok,
            bash.reset_masked,
            len(nofield),
            len(nofield & written),
            n_scrub,
        )

        write_fails: list[str] = []
        for info in cfg.write_regs:
            try:
                async with bash.gen_off(info):
                    await bash.bash_write(info, ones_first=cfg.ones_first)
            except AssertionError as exc:
                write_fails.append(str(exc))
        if write_fails:
            for line in write_fails:
                self.logger.error(line)
            raise AssertionError(
                f"CHK-WRITE FAIL: {len(write_fails)} register(s) "
                f"({bash.lands_ok} lands, {bash.write_ok} restore)"
            )
        self.logger.info(
            "CHK-WRITE-LANDS PASS: %d complementary write(s) moved exactly "
            "the software-usable mask, %d all-ones write(s) set every "
            "software-usable bit, plus %d inbound START/END that moved "
            "mask[31:3] and matched the same-beat wrap model and %d that rounded "
            "START down or END up to the granule; %d register(s) "
            "already read the all-ones result and were cleared first",
            bash.lands_ok,
            bash.lands_ones_ok,
            bash.lands_upper_ok,
            bash.rounded_ok,
            bash.ones_cleared,
        )
        # Both counts are floors, not decorations: a regenerated export that
        # widened every mask, or dropped every reserved field, would take the
        # matching count to zero and the PASS line would still print. Assert the
        # population is non-empty so the token cannot outlive the thing it
        # reports on.
        assert bash.ro_ok > 0, (
            "CHK-RO FAIL: no write-bash register carried an out-of-mask bit that "
            "is not reserved, so nothing exercised the read-only contract -- if "
            "every such bit is now reserved or in the mask, this check has no "
            "population and must be retired, not passed"
        )
        self.logger.info(
            "CHK-RO PASS: %d write-bash register(s) with out-of-mask bits that "
            "are not reserved left them unchanged (reserved bits are graded by "
            "CHK-RESERVED; registers with no other out-of-mask bit are not counted)",
            bash.ro_ok,
        )
        assert bash.reserved_ok > 0, (
            "CHK-RESERVED FAIL: no write-bash register carried a non-zero reserved "
            "field, so nothing exercised the reserved-reads-zero contract"
        )
        self.logger.info(
            "CHK-RESERVED PASS: %d write-bash register(s) with a non-zero "
            "reserved field read those bits back as 0",
            bash.reserved_ok,
        )

        touch_fails: list[str] = []
        for info, x in cfg.touch_regs:
            try:
                async with bash.gen_off(info):
                    wrote, after = await bash.touch_write(info, x)
                mask = write_mask(info)
                self.logger.info(
                    "CHK-BLOCK-TOUCH PASS: %s.%s @0x%08x wrote 0x%08x, "
                    "readback 0x%08x & mask 0x%08x = 0x%08x",
                    info.block,
                    info.label,
                    info.addr,
                    wrote,
                    after,
                    mask,
                    after & mask,
                )
            except AssertionError as exc:
                touch_fails.append(str(exc))
        if touch_fails:
            for line in touch_fails:
                self.logger.error(line)
            raise AssertionError(
                f"CHK-BLOCK-TOUCH FAIL: {len(touch_fails)} storage touch(es) ({bash.touch_ok} ok)"
            )
        assert bash.touch_nofield > 0, (
            "CHK-BLOCK-TOUCH FAIL: no storage touch wrote a bit that no field holds, so "
            "nothing exercised the out-of-mask compare"
        )
        assert bash.touch_readonly > 0, (
            "CHK-BLOCK-TOUCH FAIL: no storage touch wrote a bit of a read-only field, so "
            "nothing exercised the reserved bits outside the write bash"
        )
        self.logger.info(
            "CHK-BLOCK-TOUCH PASS: %d masked storage touch(es) landed inside "
            "the software-usable mask and restored reset; the complement written to the "
            "bits no field holds (%d of them) and to read-only field bits (%d of them) "
            "left those bits unchanged",
            bash.touch_ok,
            bash.touch_nofield,
            bash.touch_readonly,
        )

        # Completeness (CTRL-RANDCFG): the whole seed-built
        # configuration ran in this one invocation. The counts are cfg-computed,
        # so this is not evidence about the DUT -- it is evidence that no part of
        # the walk was skipped. The walk sizes are printed with it so a shrunken
        # inventory is visible in the log rather than inferred from a PASS.
        walked = (
            ("reset", bash.reset_ok, len(cfg.reset_regs) - len(AES_SCRUB_ADDRS)),
            ("reset_obs", n_scrub, len(AES_SCRUB_ADDRS)),
            ("write", bash.write_ok, len(cfg.write_regs)),
            ("touch", bash.touch_ok, len(cfg.touch_regs)),
            (
                "gen_off",
                bash.gen_off_windows,
                sum(map(needs_gen_off, cfg.write_regs))
                + sum(needs_gen_off(info) for info, _x in cfg.touch_regs),
            ),
        )
        short = [f"{what} {done}/{want}" for what, done, want in walked if done != want]
        # Floor on the upper words: a walk that fell back to one row per
        # register would still match every count above.
        upper = (
            sum(info.word > 0 for info in cfg.reset_regs),
            sum(info.word > 0 for info in cfg.write_regs),
            sum(info.word > 0 for info, _x in cfg.touch_regs),
        )
        if 0 in upper:
            short.append(f"upper words reset/write/touch {upper}")
        if short:
            raise AssertionError(
                f"CTRL-MISSING RANDCFG: walk did not cover the configuration: {', '.join(short)}"
            )
        self.logger.info(
            "CTRL-RANDCFG PASS: export=%d inventory=%d nometa=%d words=%d "
            "reset=%d reset_obs=%d write=%d touch=%d upper_reset=%d upper_write=%d "
            "upper_touch=%d gen_off=%d ones_first=%d seed=%d",
            cfg.export,
            cfg.inventory,
            cfg.nometa,
            cfg.words,
            len(cfg.reset_regs) - len(AES_SCRUB_ADDRS),
            n_scrub,
            len(cfg.write_regs),
            len(cfg.touch_regs),
            *upper,
            bash.gen_off_windows,
            int(cfg.ones_first),
            cfg.seed,
        )

    async def _chk_hmac_status_por(self) -> None:
        """HMAC STATUS power-on value on the fields with a stated reset."""
        mask = 0
        want = 0
        for name in HMAC_POR_FIELDS:
            mask |= HMAC.field_mask("STATUS", name)
            want |= HMAC.field_reset("STATUS", name) << HMAC.field_lsb("STATUS", name)
        # Construction guard: both graded fields reset to 1.
        assert want == mask, f"HMAC STATUS reset 0x{want:08x} != field mask 0x{mask:08x}"
        st = await SepHmac(self)._rd(HMAC_STATUS)
        logged = {
            name: (st & HMAC.field_mask("STATUS", name)) >> HMAC.field_lsb("STATUS", name)
            for name in ("fifo_full", "fifo_depth")
        }
        other = st & ~HMAC.mask32("STATUS") & 0xFFFF_FFFF
        fields = (
            f"status=0x{st:08x} graded_mask=0x{mask:08x} want=0x{want:08x} "
            f"fifo_full={logged['fifo_full']} fifo_depth={logged['fifo_depth']} "
            f"other_bits=0x{other:08x} (fifo_full, fifo_depth and other bits logged, not graded)"
        )
        if (st & mask) != want:
            raise AssertionError(f"CHK-HMAC-STATUS-POR FAIL: {fields}")
        self.logger.info("CHK-HMAC-STATUS-POR PASS: %s", fields)
