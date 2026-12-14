# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Used bits of eight narrow fuse registers at drawn edge values; no shadow word holds the JTAG ID.

The used-bit ranges of ``LC_STATE``, ``SBOOT_DIS``, ``TRANSIENT_RMA_EN``,
``PUBK_REVOKE``, ``STATUS_RPT``, ``SYSCLK_FREQ_MHZ``, ``REQUIRED_SIGNERS`` and
``REQUIRED_ALGS`` read back as staged, at edge values that the seed draws. ``ROM_CTL``
has no used bit and is not graded here. A drawn non-zero ``jtag_id_i[31:1]`` enters no shadow word: the JTAG ID is
not in the fuse map and is a top-level port.

Sources: ``hw/sys/sep/doc/otp_fuse_controller.adoc`` (section Fuse Fields, field table
and the text after it); ``hw/ip/efuse/doc/interface.adoc`` (256 words of 32 bits);
``hw/sys/sep/regs/gen/adoc/blocks/sep_efuse_map.adoc`` (address map, field tables);
``hw/sys/sep/doc/port_table.adoc`` (port ``jtag_id_i[31:1]``).

Image: prestaged from ``plan(test, seed)`` of ``env/sep_efuse_plan.py`` (narrow values
by class, vector choice, ``LOCKS`` and ``LOCKS_SPARE`` write-lock sets, filter-legal
pair, adjacent-equal redraws); the same plan gives the drawn ``jtag_id_i``. The words
of ``SBOOT_DIS``, ``TRANSIENT_RMA_EN``, ``STATUS_RPT``, ``REQUIRED_SIGNERS`` and
``REQUIRED_ALGS`` hold a reach marker in the RDL reserved field, distinct per
register (``FIELD_LAYOUT_REACH``), so their used value 0 is read from that word. The RDL
reserved field of ``LC_STATE`` and the unassigned lock slots 43-47 of ``LOCKS_SPARE``
are all ones (``FIELD_LAYOUT_RSVD_ONES``). The leaf makes no program, no shadow write and
no lock write; it makes one cold reset, which senses the unchanged bank again.

The offset table comes from the RDL-generated register header (``SEP_EFUSE_MAP_*_REG_OFFSET``
of ``regs/gen/py/sep_reg.py``, through ``SepEfuseImage``) and the widths from the
register sizes of the same generated header (``regs/gen/py/sep_reg.py``); a table that
does not tile words 0 to 255 with 46 registers logs ``CTRL-MISSING TABLE-TILE`` and
fails the leaf before any DUT access (``SETUP FAIL reason=table_tile``); a table that
tiles them logs ``CTRL-TABLE-TILE`` before the first DUT access. The used-bit masks come from the RDL field masks
(``field_used_masks`` of ``env/sep_efuse_plan.py``).

Checkers:
  CHK-FIELD-USED  the used bits of each graded narrow register equal the staged value
                  in a read of each of its words at its table offset (both words of
                  the 64-bit ``REQUIRED_SIGNERS`` and ``REQUIRED_ALGS``, whose draws
                  cover every used bit); reserved bits are logged.
                  Reach control on the same reads (``CTRL-REACH``): the word that
                  holds each marker returns the marker as the whole reserved field
                  of that word, and every other graded word of a marked register
                  (word 0 of ``REQUIRED_SIGNERS`` and ``REQUIRED_ALGS``, which the
                  plan stages non-zero) is non-zero, equal to no other staged word,
                  and reads back whole. A used value 0 of ``PUBK_REVOKE``, which has
                  no marker, proves only that no used bit reads 1.
  CHK-JTAGID      no sensed shadow word (probe and frontdoor) equals a 32-bit form of
                  the drawn ID; the same compare finds all 256 probe words equal to
                  the staged words, and all 256 frontdoor reads answer OKAY with the
                  staged word. Hook control: the DUT port ``jtag_id_i`` equals the
                  drawn ID (``CHK-HOOK FAIL`` otherwise).

  CHK-RSVD-SENSE  ``LC_STATE`` and ``LOCKS_SPARE`` read the staged word, their reserved
                  field all ones, after the first sense and again after a cold
                  reset senses the bank again (``sep_efuse_map.rdl``: a read returns
                  what the fuse word left in the reserved bits; the shadow holds
                  the sensed word, ``otp_fuse_controller.adoc``).
  CHK-RESENSE-CLEAR  on the last clock of the cold-reset hold, the ``LC_STATE`` and
                  ``LOCKS_SPARE`` words of ``efuse_shadow_probe_o`` equal their RDL
                  reset values (``SEP_EFUSE_MAP_*_REG_DEFAULT`` of
                  ``regs/gen/py/sep_reg.py``: reserved fields 0) and
                  ``sep_fuse_sense_done_o`` reads 0, so the re-sensed words come
                  from a new sense and not from a kept shadow word.

Log-only: the word-by-word compare of the 46 registers (``INFO-FIELD LOG``).
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_efuse_image import SHADOW_BASE, SepEfuseImage
from env.sep_efuse_plan import (
    DIGEST_FIELDS,
    FIELD_LAYOUT_REACH,
    FIELD_LAYOUT_REACH_FIELD,
    FIELD_LAYOUT_RSVD_ONES,
    SECRET_FIELDS,
    T_FIELD_LAYOUT,
    field_used_masks,
    plan,
)
from env.sep_efuse_test_lib import SepEfuseFd, hook_fail, log_line, probe_words, shadow_word
from env.sep_fcov_gate import close_graded_window, open_graded_window
from sep_base_test import sep_base_test
from sep_reg_meta import iter_register_fields, sep_reg

TEST = T_FIELD_LAYOUT

_N_REGS = 46
_N_WORDS = 256
_WORD = 0xFFFF_FFFF

_GRADED = (
    "LC_STATE",
    "SBOOT_DIS",
    "TRANSIENT_RMA_EN",
    "PUBK_REVOKE",
    "STATUS_RPT",
    "SYSCLK_FREQ_MHZ",
    "REQUIRED_SIGNERS",
    "REQUIRED_ALGS",
)
# Per-word used-bit masks, from the RDL field masks (contract step 6).
_USED_MASKS = {n: field_used_masks(n) for n in ("LOCKS_SPARE", *_GRADED)}


def offset_table() -> list[tuple[str, int, int]]:
    """(name, byte offset, words) of every register of the eFuse map, in map order.

    Offsets and widths both come from the generated register header: the width is the
    register size at the same address (0 words when the header has no register there).
    """
    size_bits = {a: w for a, w, _f in iter_register_fields()}
    return [
        (f.name, f.offset, size_bits.get(SHADOW_BASE + f.offset, 0) // 32)
        for f in SepEfuseImage.fields
    ]


def table_tiles(table: list[tuple[str, int, int]]) -> bool:
    """46 rows that cover words 0..255 with no gap and no overlap."""
    if len(table) != _N_REGS:
        return False
    nxt = 0
    for _n, off, words in sorted(table, key=lambda r: r[1]):
        if off % 4 or off // 4 != nxt or words <= 0:
            return False
        nxt += words
    return nxt == _N_WORDS


def _words_int(words: list[int]) -> int:
    return sum((w & _WORD) << (32 * k) for k, w in enumerate(words))


@pyuvm.test()
class sep_efuse_field_layout_rand_test(sep_base_test):
    """Narrow-field used bits at drawn edge values; the JTAG ID is in no shadow word."""

    required_evidence = ("CHK-FIELD-USED", "CHK-JTAGID", "CHK-RSVD-SENSE", "CHK-RESENSE-CLEAR")

    async def _rd(self, addr: int) -> tuple[int, bool]:
        """32-bit frontdoor read whose response the leaf grades: (rdata, OKAY)."""
        seq = await self.fd.access(SepAxiOp.READ, addr, ungraded_read=True)
        return seq.rdata & _WORD, bool(seq.resp_ok)

    def _hook_ok(self, port: int, where: str) -> bool:
        """Hook control of the ``jtag_id_i`` drive; a miss ends the leaf (CHK-HOOK FAIL)."""
        if port != self.jtag_id:
            hook_fail(self.chk, where=where, port=f"0x{port:08x}", drawn=f"0x{self.jtag_id:08x}")
        self.chk.ctrl("HOOK", True, where=where, port=f"0x{port:08x}")
        return True

    def _port(self) -> int:
        return self.rd_known(cocotb.top.jtag_id_probe_o)

    async def run_scenario(self) -> None:
        dut = cocotb.top
        seed = self.random_seed()

        # Step 1: offset table from the generated map; fails before any DUT access.
        table = offset_table()
        tiles = table_tiles(table)

        # Steps 2-4: the plan (prestaged image, drawn classes, jtag_id_i).
        p = plan(TEST, seed)
        for line in p.log_lines():
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        if not self.chk.ctrl("TABLE-TILE", tiles, rows=len(table)):
            self.logger.error(
                "SETUP FAIL seed=%d reason=table_tile rows=%d table=%s", seed, len(table), table
            )
            raise AssertionError(f"SETUP FAIL seed={seed} reason=table_tile")
        self.fd = SepEfuseFd(self)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        staged = list(p.image.words)
        self.jtag_id = int(p.leg["jtag_id"])
        classes = p.leg["classes"]
        close_graded_window(self.logger)

        # Step 5: preload, jtag_id_i from reset release on, strap 0, cold reset, sense.
        # The window spans the sense-done rise (field value and JTAG ID class points).
        self.write_efuse_image(p.image)
        dut.jtag_id_i.value = self.jtag_id
        open_graded_window(TEST, self.logger)
        await self.bring_up_no_cpu()
        close_graded_window(self.logger)
        self.suppress_host_axi_transaction_info()
        hook = self._hook_ok(self._port(), "sense_done")

        # Step 6: every register word by word at its table offset (control, logged).
        fd_words = [0] * _N_WORDS
        fd_ok = [False] * _N_WORDS
        for name, off, nw in table:
            got = []
            for k in range(nw):
                v, ok = await self._rd(SHADOW_BASE + off + 4 * k)
                got.append(v)
                fd_words[off // 4 + k] = v
                fd_ok[off // 4 + k] = ok
            exp = staged[off // 4 : off // 4 + nw]
            mask = _USED_MASKS.get(name, [_WORD])[0] if nw == 1 else (1 << (32 * nw)) - 1
            if name in SECRET_FIELDS or name in DIGEST_FIELDS:
                vals = {"exp_sha": word_digest(exp), "got_sha": word_digest(got)}
            else:
                vals = {
                    "exp": f"0x{_words_int(exp) & mask:x}",
                    "got": f"0x{_words_int(got) & mask:x}",
                }
            log_line(
                self.logger, "INFO-FIELD", seed, field=name, off=f"0x{off:x}", words=nw, **vals
            )
        hook = self._hook_ok(self._port(), "field_reads") and hook

        # Step 7: the eight graded narrow registers, one 32-bit read per word.
        offs = {n: off for n, off, _nw in table}
        open_graded_window(TEST, self.logger)
        n_lines = 0
        n_reach = 0
        for name in _GRADED:
            off = offs[name]
            masks = _USED_MASKS[name]
            w0 = off // 4
            reads = [await self._rd(SHADOW_BASE + off + 4 * k) for k in range(len(masks))]
            got = [v for v, _ok in reads]
            ok = all(r_ok for _v, r_ok in reads)
            mask = _words_int(masks)
            exp = _words_int(staged[w0 : w0 + len(masks)]) & mask
            got_int = _words_int(got)
            if name == "LC_STATE":
                cls = "TEST_DEV"
            elif name == "TRANSIENT_RMA_EN":
                cls = f"v{staged[w0] & masks[0]}"
            else:
                c = classes[name]
                cls = ".".join(str(x) for x in c) if isinstance(c, (tuple, list)) else str(c)
            self.chk.ok(
                "FIELD-USED",
                ok and (got_int & mask) == exp,
                field=name,
                **{"class": cls},
                words=len(masks),
                used_mask=f"0x{mask:x}",
                exp=f"0x{exp:x}",
                got=f"0x{got_int & mask:x}",
                rsvd_got=f"0x{got_int & ~mask:x}",
                resp_ok=int(ok),
            )
            n_lines += 1
            if name in FIELD_LAYOUT_REACH:
                w = (FIELD_LAYOUT_REACH[name].bit_length() - 1) // 32
                marker = FIELD_LAYOUT_REACH[name] >> (32 * w)
                field = (FIELD_LAYOUT_REACH_FIELD[name] >> (32 * w)) & _WORD
                # Every other word of the register is anchored by its own staged value:
                # non-zero and held by no other word of the image, read back whole.
                others = [k for k in range(len(masks)) if k != w]
                anchored = all(
                    staged[w0 + k] != 0
                    and staged.count(staged[w0 + k]) == 1
                    and got[k] == staged[w0 + k]
                    for k in others
                )
                self.chk.ctrl(
                    "REACH",
                    ok and (got[w] & field) == marker and anchored,
                    field=name,
                    word=w,
                    marker=f"0x{marker:08x}",
                    rsvd_mask=f"0x{field:08x}",
                    got=f"0x{got[w]:08x}",
                    anchor_words=",".join(
                        f"{k}:0x{got[k]:08x}/0x{staged[w0 + k]:08x}" for k in others
                    )
                    or "none",
                )
                n_reach += 1
        close_graded_window(self.logger)
        if n_lines != len(_GRADED):
            self.chk.ok("FIELD-USED", False, lines=n_lines, need=len(_GRADED))
        if n_reach != len(FIELD_LAYOUT_REACH):
            self.chk.ctrl("REACH", False, lines=n_reach, need=len(FIELD_LAYOUT_REACH))

        # Step 8: the port, and the 256 sensed words against the three ID forms.
        hook = self._hook_ok(self._port(), "probe_sample") and hook
        sensed = probe_words(self, dut.efuse_shadow_probe_o, _N_WORDS)
        f0 = (self.jtag_id << 1) & _WORD
        f1 = ((self.jtag_id << 1) | 1) & _WORD
        fz = self.jtag_id & 0x7FFF_FFFF
        forms = {f0, f1, fz}
        equal = sum(int(w in forms) for w in sensed)
        equal_fd = sum(int(w in forms) for w in fd_words)
        staged_equal = sum(int(s == g) for s, g in zip(sensed, staged))
        fd_staged_equal = sum(int(ok and w == g) for ok, w, g in zip(fd_ok, fd_words, staged))
        trap_ok = not any(w in forms for w in staged) and self.jtag_id != 0
        self.chk.ok(
            "JTAGID",
            hook
            and trap_ok
            and equal == 0
            and equal_fd == 0
            and staged_equal == _N_WORDS
            and fd_staged_equal == _N_WORDS,
            id=f"0x{self.jtag_id:08x}",
            port=f"0x{self._port():08x}",
            f0=f"0x{f0:08x}",
            f1=f"0x{f1:08x}",
            fz=f"0x{fz:08x}",
            words_checked=_N_WORDS,
            equal=equal,
            equal_frontdoor=equal_fd,
            staged_equal=staged_equal,
            frontdoor_okay=sum(fd_ok),
            frontdoor_staged_equal=fd_staged_equal,
        )

        # Step 9: the all-ones reserved fields, after this sense and after a cold reset
        # that senses the unchanged bank again.
        await self._check_rsvd(offs, staged, "sense")
        hold = cocotb.start_soon(self._sample_hold_end(offs))
        await self.resense()
        self._check_resense_clear(await hold)
        await self._check_rsvd(offs, staged, "resense")
        self.chk.finish()

    async def _sample_hold_end(self, offs: dict[str, int]) -> tuple[dict[str, int], int]:
        """Shadow words of ``FIELD_LAYOUT_RSVD_ONES`` and sense-done on the last ``rst_ni`` low clock."""
        dut = cocotb.top
        last: tuple[dict[str, int], int] | None = None
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd_known(dut.rst_ni) == 0:
                words = {n: shadow_word(self, offs[n] // 4) for n in FIELD_LAYOUT_RSVD_ONES}
                last = (words, self.rd_known(dut.sep_fuse_sense_done_o) & 1)
            elif last is not None:
                return last

    def _check_resense_clear(self, sample: tuple[dict[str, int], int]) -> None:
        """CHK-RESENSE-CLEAR: each word at its RDL reset value and done 0 at the hold end."""
        words, done = sample
        for name, field in FIELD_LAYOUT_RSVD_ONES.items():
            exp = getattr(sep_reg, f"SEP_EFUSE_MAP_{name}_REG_DEFAULT") & _WORD
            got = words[name]
            self.chk.ok(
                "RESENSE-CLEAR",
                got == exp and (got & field) == 0 and done == 0,
                field=name,
                rsvd_mask=f"0x{field:08x}",
                exp=f"0x{exp:08x}",
                got=f"0x{got:08x}",
                sense_done=done,
            )

    async def _check_rsvd(self, offs: dict[str, int], staged: list[int], phase: str) -> None:
        """CHK-RSVD-SENSE: each all-ones reserved field reads its staged word."""
        for name, field in FIELD_LAYOUT_RSVD_ONES.items():
            exp = staged[offs[name] // 4]
            got, ok = await self._rd(SHADOW_BASE + offs[name])
            self.chk.ok(
                "RSVD-SENSE",
                ok and got == exp and (got & field) == field,
                phase=phase,
                field=name,
                rsvd_mask=f"0x{field:08x}",
                exp=f"0x{exp:08x}",
                got=f"0x{got:08x}",
                resp_ok=int(ok),
            )
