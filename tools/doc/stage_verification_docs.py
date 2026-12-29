#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

"""Stage the Design Verification Guide for the Antora site.

    python3 tools/doc/stage_verification_docs.py

Each page in doc/verification/src includes a design verification document from the place
where the repository keeps it. Antora reads only files inside the book, so this tool copies
the pages, the files they include and their images into the book's staged module. It rewrites
the references between them:

* an include names the staged copy;
* a link to a file that a page of the book carries names that page;
* a link to any other repository file names that file on GitHub.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_URL = "https://github.com/tenstorrent/tt-oca-harness"
# The release build of the site sets this variable to the release tag.
GIT_REF = os.environ.get("OCAH_DOC_SNAPSHOT") or "main"

INCLUDE = re.compile(r"^include::(?P<path>[^\s\[\]:{$]+)\[", re.MULTILINE)
IMAGE = re.compile(r"\bimage::?(?P<path>[^\s\[\]:{]+)\[")
IMAGES_DIR = re.compile(r"^:imagesdir: (?P<path>\S+)\n", re.MULTILINE)
# A target with a colon is a URL or names another book of the site.
LINK = re.compile(r"\b(?P<macro>xref|link):(?P<path>[^\s\[\]:#{]+)(?P<anchor>#[^\s\[\]]*)?\[")


@dataclass(frozen=True)
class Book:
    """The repository root, and the page that carries each published file."""

    root: Path
    page_of: dict[Path, str]


def resolve_target(source: Path, target: str) -> Path:
    """Return the existing file or directory that ``target`` names in ``source``."""
    path = (source.parent / target).resolve()
    if not path.exists():
        raise SystemExit(f"error: {source}: the target {target!r} does not exist")
    return path


def list_included_files(source: Path) -> list[Path]:
    """Return ``source`` and every file it includes, directly or through another file."""
    files = [source]
    for match in INCLUDE.finditer(source.read_text(encoding="utf-8")):
        files += list_included_files(resolve_target(source, match["path"]))
    return files


def read_book(root: Path, page_dir: Path) -> Book:
    page_of: dict[Path, str] = {}
    for page in sorted(page_dir.glob("*.adoc")):
        for path in list_included_files(page):
            if path in page_of:
                raise SystemExit(f"error: {path} is in both {page_of[path]} and {page.name}")
            page_of[path] = page.name
    return Book(root, page_of)


def link_to_file(book: Book, path: Path, anchor: str) -> str:
    """Return the AsciiDoc macro and target that open ``path`` from a page of the book."""
    if path in book.page_of:
        return f"xref:{book.page_of[path]}{anchor}"
    view = "tree" if path.is_dir() else "blob"
    return f"{REPOSITORY_URL}/{view}/{GIT_REF}/{path.relative_to(book.root).as_posix()}{anchor}"


def list_images(source: Path, text: str) -> list[Path]:
    images_dir = IMAGES_DIR.search(text)
    prefix = f"{images_dir['path']}/" if images_dir else ""
    return [resolve_target(source, prefix + match["path"]) for match in IMAGE.finditer(text)]


def rewrite_references(book: Book, source: Path, text: str) -> str:
    """Return ``text`` with each include, image and link in its staged form."""

    def rewrite_include(match: re.Match[str]) -> str:
        included = resolve_target(source, match["path"]).relative_to(book.root)
        return f"include::partial${included.as_posix()}["

    def rewrite_image(match: re.Match[str]) -> str:
        return match[0].replace(match["path"], Path(match["path"]).name)

    def rewrite_link(match: re.Match[str]) -> str:
        is_anchor_id = match["macro"] == "xref" and not match["path"].endswith(".adoc")
        if is_anchor_id:
            return match[0]
        path = resolve_target(source, match["path"])
        return link_to_file(book, path, match["anchor"] or "") + "["

    text = IMAGES_DIR.sub("", text)
    text = INCLUDE.sub(rewrite_include, text)
    text = IMAGE.sub(rewrite_image, text)
    return LINK.sub(rewrite_link, text)


def copy_images(images: Sequence[Path], image_dir: Path) -> None:
    """Copy the images into one directory, where a page finds an image by its file name."""
    image_of: dict[str, Path] = {}
    for image in images:
        if image_of.setdefault(image.name, image) != image:
            raise SystemExit(f"error: {image} and {image_of[image.name]} have the same file name")
    image_dir.mkdir(parents=True, exist_ok=True)
    for name, image in image_of.items():
        shutil.copyfile(image, image_dir / name)


def check_staged_pages(book: Book, staged_page_dir: Path) -> None:
    """Stop when a staged page has no source in the book, because Antora publishes that page."""
    for page in sorted(staged_page_dir.glob("*.adoc")):
        if page.name not in book.page_of.values():
            raise SystemExit(
                f"error: {page} is not a page of the book; "
                "run 'make ocah-doc-verification-clean' and build again"
            )


def stage_book(root: Path, page_dir: Path, module_dir: Path) -> Book:
    """Write the staged pages, partials and images of the book into ``module_dir``."""
    book = read_book(root, page_dir)
    check_staged_pages(book, module_dir / "pages")
    images: list[Path] = []
    for source in book.page_of:
        text = source.read_text(encoding="utf-8")
        images += list_images(source, text)
        if source.parent == page_dir:
            staged = module_dir / "pages" / source.name
        else:
            staged = module_dir / "partials" / source.relative_to(root)
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_text(rewrite_references(book, source, text), encoding="utf-8")
    copy_images(images, module_dir / "assets" / "images")
    return book


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage the Design Verification Guide for Antora.")
    parser.add_argument(
        "--book-dir",
        type=Path,
        default=ROOT / "doc" / "verification",
        help="directory of the book (default: doc/verification)",
    )
    book_dir = parser.parse_args(argv).book_dir.resolve()
    book = stage_book(ROOT, book_dir / "src", book_dir / "modules" / "ROOT")
    print(f"Staged {len(set(book.page_of.values()))} pages under {book_dir}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
