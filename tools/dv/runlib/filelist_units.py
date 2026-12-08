# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Find the design units a Verilator build reaches only through its include directories.

Verilator resolves a module or interface that no listed file declares by searching the
`+incdir` directories for a file named after it, so a build can pass on a filelist that VCS
and Xcelium reject. slang run over the same sources with `--single-unit` and no library
search reports such a unit as unknown.
"""

from __future__ import annotations

import re
import shlex
import subprocess
from collections.abc import Iterable
from pathlib import Path

_UNRESOLVED = re.compile(r": error: unknown (?:module|interface|class or package) '[^']+'")
_LOCATED_ERROR = re.compile(r"^\S+:\d+:\d+: error: ", re.MULTILINE)
# Verilator options whose value is not a SystemVerilog source, define or include directory.
_SKIP_VALUE = {"-f", "-CFLAGS", "-LDFLAGS"}


def slang_argv(
    slang: str,
    build_args: Iterable[str],
    filelist: Path,
    top: str,
    leading: Iterable[str] = (),
) -> list[str]:
    """Return the slang command over the defines, include directories and sources of a build.

    `build_args` are the Verilator build arguments; only their defines and include
    directories carry over. `leading` sources and options precede the filelist's entries.
    The filelist's Verilator configuration files are left out.
    """
    argv = [slang, "--single-unit", "--error-limit", "0", "--quiet", "--diag-abs-paths"]
    argv += ["--top", top]
    skip = False
    for arg in build_args:
        if skip:
            skip = False
        elif arg in _SKIP_VALUE:
            skip = True
        elif arg.startswith(("+define+", "+incdir+")):
            argv.append(arg)
        elif arg.startswith("-D"):
            argv.append("+define+" + arg[2:])
        elif arg.startswith("-I"):
            argv.append("+incdir+" + arg[2:])
    argv.extend(leading)
    for line in filelist.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.endswith(".vlt"):
            argv.extend(shlex.split(line))
    return argv


def unresolved_units(argv: list[str], cwd: Path) -> list[str]:
    """Return each slang diagnostic naming a design unit no listed source declares.

    slang reports other errors on sources Verilator and the commercial simulators accept, so
    only these diagnostics decide the result. A slang run that fails without a located
    diagnostic raises RuntimeError.
    """
    proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False)
    text = proc.stdout + proc.stderr
    if proc.returncode and not _LOCATED_ERROR.search(text):
        raise RuntimeError(f"slang exited {proc.returncode}: {text.strip()[-2000:]}")
    prefix = f"{cwd}/"
    return sorted(
        {
            line.strip().removeprefix(prefix)
            for line in text.splitlines()
            if _UNRESOLVED.search(line)
        }
    )
