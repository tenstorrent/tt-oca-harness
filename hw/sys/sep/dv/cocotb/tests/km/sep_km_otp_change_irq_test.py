# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""OTP-change IRQ: the informational handler runs and the KM does not halt.

no_cpu / real fuse sense / the ``rom_main_otp_change`` image, which is the
bench wipe pair with ``IRQ_ENABLE.otp_change_en`` set at boot.

CHK-OTP-ARM proves the source is armed and the main loop answers. CHK-OTP-PULSE
proves HK-IRQSET fired and ``IRQ_STATUS.otp_change`` reads 1. CHK-OTP-ENTRY
requires the KM CPU to enter the KMCSR interrupt after the pulse, so the handler
ran. CHK-OTP-RETIRE requires PIC vector bit 30 to stay 0 and a following CMD_STAT to complete with
return code 0, since the handler does not halt the KM. CHK-OTP-STICKY requires
``IRQ_STATUS.otp_change`` and its enabled line to read 0 after the handler, which
clears the bit (``hw/ip/key_manager/doc/firmware.adoc``, OTP change handler).

CHK-OTP-FIELD changes one monitored OTP field per step: one host write of one
shadow word of each 256-bit field, then a DEMOTE_1 write. In each step exactly
the ``OTP_CHANGE_STATUS`` bit of that field sets, ``IRQ_STATUS.otp_change``
sets, the KM CPU enters the KMCSR interrupt, and the handler clears both, with
PIC bit 30 at 0.

Negative control ``+sep_neg_kmcsr_otp_change=<field>`` skips the write of that
field (an ``OTP_CHANGE_STATUS`` field name in lower case, for example
``class_key``), so its CHK-OTP-FIELD step fails on the rise bound.
``+sep_neg_kmcsr_otp_change=twin:<field>`` (a 256-bit field) also writes the
drawn word of the next 256-bit field in the step of ``<field>``, which is moved
one step earlier when it is drawn last, so the step sees two status bits and fails.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_efuse_image import WORD_MASK, SepEfuseImage
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_km_otp_chg_pass,
)
from env.sep_km_fuse_plan import OTP_DUAL_RAIL_FIELDS, read_lock_bit, write_lock_bit
from env.sep_reg_meta import CHeaderRegBlock, ip_c_header
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import agg_from_pic
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_km_mailbox_seq import (
    KM_CMD_STAT,
    KM_RC_SUCCESS,
    SepKmMailbox,
)
from seq_lib.sep_lcc_inbound_filter_gating_seq import DEMOTE_BIT, SepLccDemoteSeq

_KM_CSR = CHeaderRegBlock("KM_CSR", ip_c_header("key_manager").with_name("km_csr.h"))
_IRQ = _KM_CSR.fields("IRQ_STATUS_REG")
_EN = _KM_CSR.fields("IRQ_ENABLE_REG")
OTP_CHANGE = int(_IRQ["OTP_CHANGE"]["bm"])
OTP_CHANGE_EN = int(_EN["OTP_CHANGE_EN"]["bm"])
if OTP_CHANGE != OTP_CHANGE_EN:
    raise RuntimeError(
        f"OTP_CHANGE mask 0x{OTP_CHANGE:x} and OTP_CHANGE_EN mask 0x{OTP_CHANGE_EN:x} differ"
    )

KM_UNREC_BIT = agg_from_pic("KM unrecoverable error")
# Clocks for IRQ_STATUS.otp_change to read 0 after the handler.
RETIRE_CLKS = 5000
# CMD_STAT bound, per frame word: recv_frame waits up to this many polls of the
# outbound FIFO for each word, each poll a 20-clock gap plus one bus read.
_STAT_POLLS = RETIRE_CLKS // 20

TEST = "sep_km_otp_change_irq_test"

# OTP_CHANGE_STATUS bit of each monitored field (km_csr.rdl), from the generated header.
_CHG = {
    name: int(meta["bm"])
    for name, meta in _KM_CSR.fields("OTP_CHANGE_STATUS_REG").items()
    if name != "RSVD"
}
_DEMOTION = "DEMOTION"
for _f in (_DEMOTION, *OTP_DUAL_RAIL_FIELDS):
    if _f not in _CHG:
        raise RuntimeError(f"OTP_CHANGE_STATUS has no {_f} field")
# Clocks from the start of a step until the field's change bit must have set. The
# write is one AXI access (the DEMOTE step adds its readback); the bit sets the
# clock after the write commits.
RISE_CLKS = 2000
_NEG_FIELD = "sep_neg_kmcsr_otp_change"


@pyuvm.test()
class sep_km_otp_change_irq_test(sep_base_test):
    """One OTP-change IRQ, then PIC bit 30 stays 0 and CMD_STAT completes."""

    def _status(self) -> int:
        return self.rd_known(cocotb.top.km_csr_irq_status_o)

    def _enable(self) -> int:
        return self.rd_known(cocotb.top.km_csr_irq_enable_o)

    def _pic30(self) -> int:
        return self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << KM_UNREC_BIT)

    def _rom_reqs(self) -> int:
        return self.rd_known(cocotb.top.km_rom_req_count_o)

    def _kmcsr_entries(self) -> int:
        return self.rd_known(cocotb.top.km_kmcsr_irq_entry_count_o)

    async def _stat(self, polls: int) -> tuple[bool, int]:
        """CMD_STAT with a bounded wait. ``(answered, rc)``; rc is -1 on timeout."""
        seq = await self.km.send_command(KM_CMD_STAT, [])
        try:
            rc, _arg = await self.km.recv_resp_cmd(
                KM_CMD_STAT, seq, timeout=polls, require_arg=True
            )
        except AssertionError as exc:
            if "timeout waiting for a KM response word" not in str(exc):
                raise
            return False, -1
        await self.km.check_outbound_empty("POST-STAT")
        return True, rc

    async def _pulse(self) -> int:
        top = cocotb.top
        await RisingEdge(top.clk_i)
        top.km_irqset_mask_i.value = OTP_CHANGE
        top.km_irqset_arm_i.value = 1
        fired = 0
        for _ in range(8):
            await RisingEdge(top.clk_i)
            fired = self.rd_known(top.km_irqset_fired_o)
            if fired == 1:
                break
        await RisingEdge(top.clk_i)
        top.km_irqset_arm_i.value = 0
        top.km_irqset_mask_i.value = 0
        await RisingEdge(top.clk_i)
        return fired

    async def _bit_is(self, high: bool, clocks: int) -> bool:
        """Poll ``IRQ_STATUS.otp_change`` until it matches ``high``, or ``clocks`` pass."""
        top = cocotb.top
        want = OTP_CHANGE if high else 0
        for _ in range(clocks):
            if (self._status() & OTP_CHANGE) == want:
                return True
            await RisingEdge(top.clk_i)
        return (self._status() & OTP_CHANGE) == want

    async def run_scenario(self) -> None:
        self.neg = self._neg()
        # lock_prob stays at its default 0.0: no write lock is set.
        self.image = self.select_efuse_image(lc_raw=0x1)
        self.write_efuse_image(self.image)
        await self.bring_up_no_cpu(park=("otbn", "kmac", "hmac"))
        self.km = SepKmMailbox(self)
        await self.bring_up_entropy(strict=True, score_km="observe")
        assert await self.wait_genbits(), "CSRNG CTR_DRBG never produced genbits"
        self.start_fifo_drain()
        try:
            await self._body()
        finally:
            cocotb.top.km_irqset_arm_i.value = 0
            cocotb.top.km_irqset_mask_i.value = 0
            await self.stop_fifo_drain()

    async def _body(self) -> None:
        await self.swrst.release("km")
        await self.km.wait_km_ready()

        en = self._enable()
        st = self._status()
        pic = self._pic30()
        answered, rc = await self._stat(_STAT_POLLS)
        armed = (en & OTP_CHANGE_EN) == OTP_CHANGE_EN and (st & OTP_CHANGE) == 0 and pic == 0
        arm_ok = armed and answered and rc == KM_RC_SUCCESS
        if arm_ok:
            self.logger.info(
                "CHK-OTP-ARM PASS: en_otp_change=1 status_otp_change=0 pic30=0 stat_rc=0"
            )
        else:
            self.logger.error(
                "CHK-OTP-ARM FAIL: en=0x%x status=0x%x pic30=%d stat_answered=%d stat_rc=%d",
                en,
                st,
                int(pic != 0),
                int(answered),
                rc,
            )
            raise AssertionError(
                "CHK-OTP-ARM FAIL: "
                f"en=0x{en:x} status=0x{st:x} pic30={int(pic != 0)} "
                f"stat_answered={int(answered)} stat_rc={rc}"
            )

        window = False
        try:
            open_graded_window(TEST, self.logger)
            window = True
            rom0 = self._rom_reqs()
            ent0 = self._kmcsr_entries()
            fired = await self._pulse()
            rose = await self._bit_is(True, 64)
            if fired != 1 or not rose:
                self.logger.error(
                    "CHK-OTP-PULSE FAIL: fired=%d status_otp_change=%d mask=0x%x",
                    fired,
                    int(rose),
                    OTP_CHANGE,
                )
                raise AssertionError(
                    "CHK-OTP-PULSE FAIL: "
                    f"fired={fired} status_otp_change={int(rose)} mask=0x{OTP_CHANGE:x}"
                )
            self.logger.info(
                "CHK-OTP-PULSE PASS: fired=1 status_otp_change=1 mask=0x%x", OTP_CHANGE
            )
            await self._bit_is(False, RETIRE_CLKS)
            st = self._status()
            en = self._enable()
            pic = self._pic30()
            line = int((st & en & OTP_CHANGE) != 0)
            bit = int((st & OTP_CHANGE) != 0)
            # key_manager firmware.adoc, OTP change handler: "Clear (write-1-to-clear)
            # the OTP change bit in IRQ_STATUS".
            if bit != 0 or line != 0:
                self.logger.error("CHK-OTP-STICKY FAIL: status_otp_change=%d line=%d", bit, line)
                raise AssertionError(
                    f"CHK-OTP-STICKY FAIL: status_otp_change={bit} line={line} after the "
                    "handler, expected 0 (the handler clears IRQ_STATUS.otp_change)"
                )
            self.logger.info("CHK-OTP-STICKY PASS: status_otp_change=0 line=0")
            entries = self._kmcsr_entries() - ent0
            if entries < 1:
                self.logger.error("CHK-OTP-ENTRY FAIL: kmcsr_irq_entries=%d", entries)
                raise AssertionError(f"CHK-OTP-ENTRY FAIL: kmcsr_irq_entries={entries}")
            self.logger.info("CHK-OTP-ENTRY PASS: kmcsr_irq_entries=%d", entries)
            answered, rc = await self._stat(_STAT_POLLS)
            rom1 = self._rom_reqs()
            ok = pic == 0 and answered and rc == KM_RC_SUCCESS
            fields = (
                f"pic30={int(pic != 0)} stat_answered={int(answered)} stat_rc={rc} "
                f"rom_req_delta={rom1 - rom0} fired={fired}"
            )
            if not ok:
                self.logger.error("CHK-OTP-RETIRE FAIL: %s", fields)
                raise AssertionError(f"CHK-OTP-RETIRE FAIL: {fields}")
            self.logger.info("CHK-OTP-RETIRE PASS: %s", fields)
            set_km_otp_chg_pass(True, self.logger)
            await RisingEdge(cocotb.top.clk_i)
            set_km_otp_chg_pass(False, self.logger)
        finally:
            if window:
                close_graded_window(self.logger)
        await self._field_steps()

    def _neg(self) -> tuple[str | None, bool]:
        """(field, twin) of ``+sep_neg_kmcsr_otp_change``; (None, False) without it."""
        if _NEG_FIELD not in cocotb.plusargs:
            return None, False
        raw = str(cocotb.plusargs[_NEG_FIELD])
        twin = raw.startswith("twin:")
        name = (raw[len("twin:") :] if twin else raw).upper()
        allowed = OTP_DUAL_RAIL_FIELDS if twin else (*OTP_DUAL_RAIL_FIELDS, _DEMOTION)
        if name not in allowed:
            raise ValueError(
                f"+{_NEG_FIELD}={raw}: expected <field> or twin:<field>, field one of "
                f"{', '.join(f.lower() for f in allowed)} (twin takes a 256-bit field)"
            )
        self.logger.info("INFO-NEG-CONTROL %s=%s field=%s twin=%d", _NEG_FIELD, raw, name, twin)
        return name, twin

    def _draw_word(self, rng: SepSeededRng, name: str) -> tuple[int, int, int, int]:
        """(word, bit, staged, written) for one 0-to-1 change of one shadow word."""
        fld = SepEfuseImage.field(name)
        words = list(range(fld.n_words))
        rng.shuffle(words)
        for w in words:
            staged = self.image.shadow_word(fld.word + w)
            zeros = [b for b in range(32) if not (staged >> b) & 1]
            if zeros:
                bit = rng.choice(zeros)
                return w, bit, staged, (staged | (1 << bit)) & WORD_MASK
        raise AssertionError(f"{name}: every staged word is all ones; no 0 bit to set")

    async def _shadow_write(self, name: str, word: int, value: int) -> tuple[bool, int, bool]:
        """Host write of one shadow word, then its readback: (write OKAY, data, read OKAY)."""
        addr = SepEfuseImage.field(name).shadow_addr + 4 * word
        wr = SepAxiAccessSeq(
            "kmotp_shadow_wr",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=value,
            length=4,
            size=2,
            allow_unverified_write_resp=True,
        )
        await self.start_seq(wr)
        rd = SepAxiAccessSeq(
            "kmotp_shadow_rd",
            op=SepAxiOp.READ,
            addr=addr,
            length=4,
            size=2,
            allow_ungraded_read_resp=True,
        )
        await self.start_seq(rd)
        if wr.timed_out or rd.timed_out:
            raise AssertionError(f"CHK-OTP-FIELD FAIL: field={name} shadow access timed out")
        return bool(wr.resp_ok), rd.rdata & WORD_MASK, bool(rd.resp_ok)

    async def _field_steps(self) -> None:
        """CHK-OTP-FIELD: one monitored field changes per step (steps in the docstring)."""
        neg, twin = self.neg
        tm = self.rd_known(cocotb.top.secure_tm_o)
        locks = self.image.field_int("LOCKS")
        spare = self.image.field_int("LOCKS_SPARE")
        # A set write lock blocks the shadow write and a set read lock its readback
        # (otp_fuse_controller.adoc:115-119).
        held = [
            f"{name}:{kind}={reg}[{bit}]"
            for name in OTP_DUAL_RAIL_FIELDS
            for kind, (reg, bit) in (("wr", write_lock_bit(name)), ("rd", read_lock_bit(name)))
            if (self.image.field_int(reg) >> bit) & 1
        ]
        self.logger.info(
            "INFO-OTP-FIELD-PRE locks=0x%016x locks_spare=0x%08x field_locks_set=%d secure_tm=%d",
            locks,
            spare,
            len(held),
            tm,
        )
        if held:
            raise AssertionError(f"CHK-OTP-FIELD FAIL: lock bits set: {' '.join(held)}")
        # Under secure_tm the four secrets reach the KM as zero
        # (key_manager/doc/architecture.adoc, test scanning), so a write would not change them.
        if tm != 0:
            raise AssertionError(f"CHK-OTP-FIELD FAIL: secure_tm={tm}, expected 0")
        rng = SepSeededRng(self.random_seed() ^ 0x6F74_7063)
        order = list(OTP_DUAL_RAIL_FIELDS)
        rng.shuffle(order)
        plan = {name: self._draw_word(rng, name) for name in order}
        if twin and order[-1] == neg:
            # The twin partner is the next 256-bit field, which must not be written yet.
            order[-2], order[-1] = order[-1], order[-2]
            self.logger.info("INFO-NEG-CONTROL %s moved one step earlier", neg)
        self.logger.info("INFO-DRAW order=%s", ",".join(order))
        for name in order:
            w, b, staged, value = plan[name]
            self.logger.info(
                "INFO-DRAW field=%s word=%d bit=%d staged=0x%08x written=0x%08x",
                name,
                w,
                b,
                staged,
                value,
            )
        for k, name in enumerate([*order, _DEMOTION]):
            partner = None
            if twin and name == neg:
                partner = order[k + 1]
            await self._field_step(k, name, plan, skip=(name == neg and not twin), partner=partner)
        self.logger.info(
            "CHK-OTP-FIELD-ALL PASS: fields=8/8 field_locks_set=%d secure_tm=%d", len(held), tm
        )

    async def _field_step(
        self,
        k: int,
        name: str,
        plan: dict[str, tuple[int, int, int, int]],
        *,
        skip: bool,
        partner: str | None,
    ) -> None:
        top = cocotb.top
        exp = _CHG[name]
        chg0 = self.rd_known(top.km_csr_otp_change_status_o)
        irq0 = self._status() & OTP_CHANGE
        if chg0 != 0 or irq0 != 0:
            raise AssertionError(
                f"CHK-OTP-FIELD FAIL: field={name} step={k} pre change_status=0x{chg0:x} "
                f"irq_otp_change={int(irq0 != 0)}, expected 0 before the write"
            )
        ent0 = self._kmcsr_entries()
        res: dict = {}

        async def stimulus() -> None:
            targets = [] if skip else [name]
            if partner is not None:
                targets.append(partner)
            for t in targets:
                if t == _DEMOTION:
                    seq = SepLccDemoteSeq(1)
                    await self.start_seq(seq)
                    res[t] = f"demote_1={int(bool(seq.demote))}"
                    res["ok_" + t] = seq.demote == DEMOTE_BIT
                else:
                    w, _b, staged, value = plan[t]
                    wr_ok, got, rd_ok = await self._shadow_write(t, w, value)
                    res[t] = (
                        f"word={w} staged=0x{staged:08x} written=0x{value:08x} "
                        f"readback=0x{got:08x} wr_ok={int(wr_ok)} rd_ok={int(rd_ok)}"
                    )
                    res["ok_" + t] = wr_ok and rd_ok and got == value

        task = cocotb.start_soon(stimulus())
        seen = irq_seen = pic_seen = 0
        clks = 0

        async def sample() -> None:
            nonlocal seen, irq_seen, pic_seen, clks
            await RisingEdge(top.clk_i)
            clks += 1
            seen |= self.rd_known(top.km_csr_otp_change_status_o)
            irq_seen |= self._status() & OTP_CHANGE
            pic_seen |= self._pic30()

        while clks < RISE_CLKS and not (task.done() and (seen & exp)):
            await sample()
        rise_clks = clks
        while clks < RISE_CLKS + RETIRE_CLKS:
            if (
                task.done()
                and self.rd_known(top.km_csr_otp_change_status_o) == 0
                and (self._status() & OTP_CHANGE) == 0
            ):
                break
            await sample()
        if not task.done():
            raise AssertionError(f"CHK-OTP-FIELD FAIL: field={name} step={k} write did not finish")
        chg1 = self.rd_known(top.km_csr_otp_change_status_o)
        irq1 = self._status() & OTP_CHANGE
        entries = self._kmcsr_entries() - ent0
        write_ok = skip or bool(res.get("ok_" + name))
        fields = (
            f"field={name} step={k} change_status_seen=0x{seen:x} exp=0x{exp:x} "
            f"irq_otp_change_seen={int(irq_seen != 0)} kmcsr_irq_entries={entries} "
            f"change_status_after=0x{chg1:x} irq_otp_change_after={int(irq1 != 0)} "
            f"pic30_seen={int(pic_seen != 0)} rise_clks={rise_clks} clks={clks} "
            f"stim={res.get(name, 'skipped')}"
        )
        if partner is not None:
            fields += f" twin={partner}:{res.get(partner)}"
        ok = (
            write_ok
            and seen == exp
            and irq_seen != 0
            and entries >= 1
            and chg1 == 0
            and irq1 == 0
            and pic_seen == 0
        )
        if not ok:
            self.logger.error("CHK-OTP-FIELD FAIL: %s", fields)
            raise AssertionError(f"CHK-OTP-FIELD FAIL: {fields}")
        self.logger.info("CHK-OTP-FIELD PASS: %s", fields)
