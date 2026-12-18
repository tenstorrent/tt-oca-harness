# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A shadow file preloaded with ``+sep_shadow_reg_preload`` reads back the staged image.

With ``+skip_fuse_sense`` the shadow registers do not sense the fuse bank. The
``+sep_shadow_reg_preload=<file>`` plusarg names a 256-word ``$readmemh`` image that the
shadow file takes in place of the sense (``doc/integrator/src/defines.adoc``, ``SIMULATION``,
the ``+sep_shadow_reg_preload`` row). The testlist entry stages the committed default image.

``CHK-PRELOAD-MAP`` grades every software-readable shadow word over AXI against the
preloaded file word, verbatim. No text states an encoding on the preload path, so the
staged ``LC_STATE`` word is already in the ``{~raw, raw}`` form of a sensed shadow
(``hw/sys/sep/doc/otp_fuse_controller.adoc``, fuse fields table, row ``LC_STATE``), and
the leaf fails as a test bug when a golden word differs from its file word. A verbatim
copy and an encoding copy give the same value for that word, so the check does not grade
the encoding. The same check requires ``sep_fuse_sense_done_o`` = 1 and at least one
graded word whose golden differs from the zero fill of a skip without a preload, so a run
in which the preload did not load cannot pass.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
import pyuvm
from env.sep_efuse_image import SepEfuseImage
from sep_base_test import sep_base_test
from seq_lib.sep_efuse_shadow_check_seq import sep_efuse_shadow_check_seq

_PLUSARG = "sep_shadow_reg_preload"


def _golden(path: Path) -> SepEfuseImage:
    """The golden of the staged preload file."""
    return SepEfuseImage().load(path)


@pyuvm.test()
class sep_efuse_shadow_preload_test(sep_base_test):
    """Every readable shadow word equals the preloaded image golden."""

    async def run_scenario(self) -> None:
        for name in ("skip_fuse_sense", _PLUSARG):
            assert name in cocotb.plusargs, f"CHK-PRELOAD-MAP FAIL: +{name} is not set"
        path = Path(str(cocotb.plusargs[_PLUSARG]))
        img = _golden(path)
        raw = img.words
        recoded = [i for i in range(len(raw)) if img.shadow_word(i) != raw[i] & 0xFFFF_FFFF]
        assert not recoded, (
            f"test bug: {path.name} words {recoded} are not in their shadow form, so the "
            "golden is not the file word"
        )
        fill = SepEfuseImage()
        seq = sep_efuse_shadow_check_seq(img, name="preload_check_seq", check_sense_status=False)
        words = sum(len(img.expected_field(n)) for n in seq.field_names)
        changed = sum(
            want != zero
            for n in seq.field_names
            for (_, want), (_, zero) in zip(img.expected_field(n), fill.expected_field(n))
        )
        assert changed, (
            f"CHK-PRELOAD-MAP FAIL: the graded words of {path.name} equal the zero fill, so "
            "they cannot show the load"
        )
        await self.bring_up_no_cpu()

        mark = self.sb_mark()
        await self.start_seq(seq)
        judged = self.assert_sb_judged(mark, "CHK-PRELOAD-MAP", expected=words)
        done = int(self.rd(cocotb.top.sep_fuse_sense_done_o))
        assert done == 1, f"CHK-PRELOAD-MAP FAIL: sep_fuse_sense_done_o={done}"
        self.logger.info(
            "CHK-PRELOAD-MAP PASS: file=%s judged=%d of %d shadow words "
            "graded words differing from the zero fill=%d sep_fuse_sense_done_o=%d",
            path.name,
            judged,
            words,
            changed,
            done,
        )
