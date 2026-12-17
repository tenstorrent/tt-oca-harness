#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Convert a SEP eFuse TOML to the VP fuse preload, or check a committed preload against it.

The VP's SEP eFuse model takes a 256-word ``$readmemh`` image with ``//`` comments. The model
repository commits its PROD and TEST_DEV images; ``--check`` fails when one no longer matches
the TOML the RTL benches load, so a TOML change cannot leave the VP on stale fuses.

    efuse_toml_to_vp_preload.py <toml> -o <preload>
    efuse_toml_to_vp_preload.py <toml> --check <preload>
"""

import argparse
import sys
from pathlib import Path

OCAH_ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(OCAH_ROOT / "virtual_platform"))

from sepvp.fuses import load_toml_image  # noqa: E402


def preload_words(path: Path) -> list:
    """The data words of a preload, without comments or blank lines."""
    words = []
    for line in path.read_text().splitlines():
        text = line.split("//", 1)[0].strip()
        if text:
            words.append(int(text, 16))
    return words


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("toml", type=Path, help="SEP eFuse configuration TOML")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("-o", "--output", type=Path, help="write the preload here")
    action.add_argument("--check", type=Path, metavar="PRELOAD", help="compare with this preload")
    args = parser.parse_args()

    words = [w & 0xFFFFFFFF for w in load_toml_image(args.toml).words]

    if args.output:
        rel = args.toml.resolve().relative_to(OCAH_ROOT)
        header = (
            "// SPDX-License-Identifier: Apache-2.0\n"
            "// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.\n"
            f"// SEP eFuse image, {len(words)} words, word 0 first. Generated from tt-oca-harness\n"
            f"// {rel} by hw/sys/smu/bl1/test/efuse_toml_to_vp_preload.py.\n"
        )
        args.output.write_text(header + "".join(f"{w:08x}\n" for w in words))
        return 0

    committed = preload_words(args.check)
    if len(committed) != len(words):
        print(f"{args.check}: {len(committed)} words, {args.toml} gives {len(words)}")
        return 1
    for idx, (have, want) in enumerate(zip(committed, words)):
        if have != want:
            print(f"{args.check}: word {idx} is {have:#010x}; {args.toml} gives {want:#010x}")
            return 1
    print(f"{args.check}: matches {args.toml}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
