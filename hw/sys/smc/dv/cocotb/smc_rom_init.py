# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC CPU ROM init files: staging by the pre-sim hooks, and the checks tests run on them.

Each SMC CPU ROM (``prim_rom`` in ``OCAH4CORECluster_rom_ext``) loads its contents only
from its init file, a fixed name in the sim directory that the bench passes down as
``ROM_INIT_FILE``. Before the simulator starts, the SMC and SMU pre-sim hooks
(``dv_sim_prestage.py``) call :func:`stage` to write those files:

* ``smc_rom_init.hex`` for the single-target ``u_dut``, the dual ``u_dut`` and the SMU's
  SMC, from the image ``+smc_rom_image=<path>`` selects, or all zeros with no selector;
* ``smc_bfm_rom_init.hex`` for the dual ``u_bfm``, from ``+smc_bfm_rom_image=<path>``,
  or the ``u_dut`` image with no selector.

The bench does not read the selectors. ``smc_rom_init.sha256`` records, per instance,
the selector, the source and its sha256, and the staged file and its sha256; the base
tests copy it into the leaf log and fail the leaf when the selectors the simulator
received differ from the ones the hook staged (:func:`check_record`), which a selector
given on the ``run_dv.py`` command line causes because the hook does not see it.

Only the standard library is imported, so the hooks and the unit tests load this file
without cocotb.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import NamedTuple

# The SMC boot ROM holds 128 KiB as 64-bit words (hw/sys/smc/doc/cpu.adoc, rom.adoc).
ROM_WIDTH = 64
ROM_DEPTH = 128 * 1024 * 8 // ROM_WIDTH

DUT_SELECTOR = "smc_rom_image"
BFM_SELECTOR = "smc_bfm_rom_image"
DUT_INIT_FILE = "smc_rom_init.hex"
BFM_INIT_FILE = "smc_bfm_rom_init.hex"
RECORD_FILE = "smc_rom_init.sha256"

# Sources in $readmemb form; every other source is read in $readmemh form.
BINARY_SUFFIXES = (".bin64",)

_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
_ADDR = re.compile(r"@([0-9a-fA-F][0-9a-fA-F_]*)")
_WORD = {2: re.compile(r"[01][01_]*"), 16: re.compile(r"[0-9a-fA-F][0-9a-fA-F_]*")}


class Instance(NamedTuple):
    """One ROM init file a hook writes."""

    name: str
    selector: str
    init_file: str
    # Instance whose image this one takes with no selector; None gives all zeros.
    default_from: str | None = None


SMC_INSTANCES = (
    Instance("u_dut", DUT_SELECTOR, DUT_INIT_FILE),
    Instance("u_bfm", BFM_SELECTOR, BFM_INIT_FILE, default_from="u_dut"),
)
SMU_INSTANCES = (Instance("u_dut", DUT_SELECTOR, DUT_INIT_FILE),)


def memory_words(text: str, base: int, depth: int = ROM_DEPTH, width: int = ROM_WIDTH) -> list[int]:
    """The memory a ``$readmemh`` (``base`` 16) or ``$readmemb`` (``base`` 2) file describes.

    Comments are skipped and ``@<hex>`` sets the word address of the next word. A word
    no data line reaches is zero. A word past ``depth``, a word wider than ``width``
    bits, or a token that is neither a word nor an address record raises ``ValueError``.
    """
    words = [0] * depth
    addr = 0
    for tok in _COMMENT.sub(" ", text).split():
        m = _ADDR.fullmatch(tok)
        if m:
            addr = int(m.group(1).replace("_", ""), 16)
            continue
        if not _WORD[base].fullmatch(tok):
            raise ValueError(f"{tok!r} is not a base-{base} memory word or an address record")
        value = int(tok.replace("_", ""), base)
        if addr >= depth:
            raise ValueError(f"word {tok} at address 0x{addr:x} is past the ROM depth {depth}")
        if value >> width:
            raise ValueError(f"word {tok} at address 0x{addr:x} is wider than {width} bits")
        words[addr] = value
        addr += 1
    return words


def source_words(path: Path, data: bytes) -> list[int]:
    """The ROM words of one source image, read by its suffix's ``$readmem`` form."""
    base = 2 if path.name.endswith(BINARY_SUFFIXES) else 16
    return memory_words(data.decode("ascii"), base)


def init_text(words: list[int]) -> str:
    """A flat ``$readmemh`` file holding ``words``, one per line."""
    return "".join(f"{w:0{ROM_WIDTH // 4}x}\n" for w in words)


def staged_words(cwd=".", init_file: str = DUT_INIT_FILE) -> list[int]:
    """The words a staged init file in ``cwd`` loads into the ROM, by word address."""
    lines = (Path(cwd) / init_file).read_text(encoding="ascii").splitlines()
    return [int(line, 16) for line in lines]


def selector_value(sim_args, selector: str) -> str | None:
    """The value of ``+<selector>=`` in ``sim_args``; the last occurrence wins."""
    value = None
    for arg in sim_args or []:
        if arg == f"+{selector}" or arg.startswith(f"+{selector}="):
            value = arg.partition("=")[2]
    return value


def resolve(value: str, cwd: Path, root: Path | None) -> Path:
    """The file a selector value names: a relative value is tried in ``cwd``, then ``root``.

    Raises ``FileNotFoundError`` when no regular file matches.
    """
    path = Path(value).expanduser()
    if not path.is_absolute():
        for base in (cwd, root):
            if base is not None and (Path(base) / path).is_file():
                return Path(base) / path
        raise FileNotFoundError(f"{value} is not a file in {cwd} or {root}")
    if not path.is_file():
        raise FileNotFoundError(f"{value} is not a file")
    return path


def stage(item: str, cwd, sim_args, root, instances) -> list[str]:
    """Write each instance's init file and the record into ``cwd``; return the record lines.

    Every file this writes is removed first, so a failed stage leaves no init file and
    the bench ends the run at time 0.
    """
    cwd = Path(cwd)
    root = Path(root) if root is not None else None
    for name in (RECORD_FILE, *(inst.init_file for inst in instances)):
        (cwd / name).unlink(missing_ok=True)
    staged: dict[str, tuple[str, str, str, list[int]]] = {}
    for inst in instances:
        value = selector_value(sim_args, inst.selector)
        if value is not None:
            try:
                src = resolve(value, cwd, root)
                data = src.read_bytes()
            except OSError as exc:
                raise FileNotFoundError(f"+{inst.selector}={value}: {exc}") from exc
            words = source_words(src, data)
            staged[inst.name] = (value, str(src), hashlib.sha256(data).hexdigest(), words)
        elif inst.default_from is not None:
            _, src, digest, words = staged[inst.default_from]
            staged[inst.name] = ("-", src, digest, words)
        else:
            staged[inst.name] = ("-", "-", "-", [0] * ROM_DEPTH)
    lines = []
    for inst in instances:
        value, src, digest, words = staged[inst.name]
        text = init_text(words)
        tmp = cwd / f".{inst.init_file}.tmp.{os.getpid()}"
        tmp.write_text(text, encoding="ascii")
        os.replace(tmp, cwd / inst.init_file)
        lines.append(
            f"item={item} instance={inst.name} selector={value} source={src} "
            f"source_sha256={digest} staged={inst.init_file} "
            f"staged_sha256={hashlib.sha256(text.encode('ascii')).hexdigest()} words={len(words)}"
        )
    (cwd / RECORD_FILE).write_text("".join(f"{line}\n" for line in lines), encoding="ascii")
    return lines


def parse_record(text: str) -> dict[str, dict[str, str]]:
    """The record lines keyed by instance, each split into its ``key=value`` fields."""
    out: dict[str, dict[str, str]] = {}
    for line in text.splitlines():
        fields = dict(tok.split("=", 1) for tok in line.split() if "=" in tok)
        if "instance" in fields:
            out[fields["instance"]] = fields
    return out


def check_record(plusargs, cwd, instances) -> list[str]:
    """Check that the hook staged the selectors the simulator received; return the record.

    ``plusargs`` is ``cocotb.plusargs``. Raises ``AssertionError`` when the record is
    absent, misses an instance, or names a selector value other than the one
    ``plusargs`` carries (including a selector only one of them has).
    """
    path = Path(cwd) / RECORD_FILE
    if not path.is_file():
        raise AssertionError(
            f"ROM-IMAGE: {path} is absent: run the test through tools/dv/run_dv.py, "
            "whose pre-sim hook stages the SMC ROM init files"
        )
    text = path.read_text(encoding="ascii")
    record = parse_record(text)
    problems = []
    for inst in instances:
        fields = record.get(inst.name)
        if fields is None:
            problems.append(f"{inst.name} has no record line")
            continue
        got = plusargs.get(inst.selector)
        got = "-" if got is None else ("" if got is True else str(got))
        if fields.get("selector") != got:
            problems.append(
                f"{inst.name}: the hook staged +{inst.selector}={fields.get('selector')} but the "
                f"simulator received +{inst.selector}={got} (a selector given with run_dv.py "
                "--plusarg or --sim-arg never reaches the hook; put it in the testlist entry)"
            )
    if problems:
        raise AssertionError("ROM-IMAGE selector mismatch: " + "; ".join(problems))
    return [f"ROM-IMAGE {line}" for line in text.splitlines()]
