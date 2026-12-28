# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

from pathlib import Path

import pytest
from sepvp.inifile import stage_base_config

pytestmark = pytest.mark.hostonly


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_includes_from_other_directories_are_staged_by_basename(tmp_path):
    base = _write(tmp_path / "cfg/smu/base.ini", "@include ../sep/efuse.ini\n@include local.ini\n")
    _write(tmp_path / "cfg/sep/efuse.ini", "@include  ./deeper/lc.ini  \n[bool]\na.b : true\n")
    _write(tmp_path / "cfg/sep/deeper/lc.ini", "[bool]\nc.d : false\n")
    _write(tmp_path / "cfg/smu/local.ini", "[bool]\ne.f : true\n")
    run = tmp_path / "run"
    run.mkdir()

    assert stage_base_config(base, run) == "base.ini"

    assert (run / "base.ini").read_text() == "@include efuse.ini\n@include local.ini\n"
    assert (run / "efuse.ini").read_text() == "@include lc.ini\n[bool]\na.b : true\n"
    assert (run / "lc.ini").read_text() == "[bool]\nc.d : false\n"
    assert (run / "local.ini").read_text() == "[bool]\ne.f : true\n"


def test_two_includes_with_one_basename_are_refused(tmp_path):
    base = _write(tmp_path / "cfg/base.ini", "@include a/x.ini\n@include b/x.ini\n")
    _write(tmp_path / "cfg/a/x.ini", "")
    _write(tmp_path / "cfg/b/x.ini", "")
    run = tmp_path / "run"
    run.mkdir()

    with pytest.raises(ValueError, match="x.ini"):
        stage_base_config(base, run)
