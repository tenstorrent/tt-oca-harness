# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

"""The Design Verification Guide carries every guide page and links to every plan.

Run from the repository root:

    python3 -m unittest discover tools/doc/tests
"""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stage_verification_docs as stage  # noqa: E402

BOOK_DIR = stage.ROOT / "doc" / "verification"
GITHUB_FILES = f"{stage.REPOSITORY_URL}/blob/{stage.GIT_REF}/"


class StagingTest(unittest.TestCase):
    """Stage a small repository that has one page, one included file and one other file."""

    def setUp(self) -> None:
        temporary_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_dir.cleanup)
        self.root = Path(temporary_dir.name).resolve()
        self.page_dir = self.root / "doc" / "src"
        self.module_dir = self.root / "doc" / "modules" / "ROOT"
        self.write("doc/src/bench.adoc", "include::../../dv/BENCH.adoc[leveloffset=-1]\n")
        self.write("dv/BENCH.adoc", "== Bench\n")
        self.write("dv/PLAN.adoc", "== Plan\n")
        self.write("dv/assets/bench.svg", "<svg/>")

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def stage_bench(self, text: str) -> str:
        """Return the staged form of the included file when it holds ``text``."""
        self.write("dv/BENCH.adoc", text)
        stage.stage_book(self.root, self.page_dir, self.module_dir)
        return (self.module_dir / "partials" / "dv" / "BENCH.adoc").read_text(encoding="utf-8")

    def test_page_includes_the_staged_copy(self) -> None:
        self.stage_bench("== Bench\n")
        page = (self.module_dir / "pages" / "bench.adoc").read_text(encoding="utf-8")
        self.assertEqual(page, "include::partial$dv/BENCH.adoc[leveloffset=-1]\n")

    def test_link_to_a_published_file_names_its_page(self) -> None:
        self.write("doc/src/index.adoc", "link:../../dv/BENCH.adoc#run[Run]\n")
        self.stage_bench("== Bench\n")
        index = (self.module_dir / "pages" / "index.adoc").read_text(encoding="utf-8")
        self.assertEqual(index, "xref:bench.adoc#run[Run]\n")

    def test_link_to_another_file_names_it_on_github(self) -> None:
        self.assertEqual(
            self.stage_bench("xref:PLAN.adoc#goal[Plan] link:../dv[Files]\n"),
            f"{GITHUB_FILES}dv/PLAN.adoc#goal[Plan] "
            f"{stage.REPOSITORY_URL}/tree/{stage.GIT_REF}/dv[Files]\n",
        )

    def test_anchors_urls_and_other_books_stay_unchanged(self) -> None:
        text = "xref:goal[Goal] xref:#goal[Goal] xref:other::index.adoc[Book] link:https://a.b/c[Site]\n"
        self.assertEqual(self.stage_bench(text), text)

    def test_images_are_copied_and_found_by_file_name(self) -> None:
        self.assertEqual(
            self.stage_bench("image::assets/bench.svg[Bench]\n"), "image::bench.svg[Bench]\n"
        )
        self.assertEqual(
            self.stage_bench(":imagesdir: assets\n\nimage::bench.svg[Bench]\n"),
            "\nimage::bench.svg[Bench]\n",
        )
        self.assertTrue((self.module_dir / "assets" / "images" / "bench.svg").is_file())

    def test_two_images_with_one_file_name_are_an_error(self) -> None:
        self.write("dv/other/bench.svg", "<svg></svg>")
        with self.assertRaisesRegex(SystemExit, "have the same file name"):
            self.stage_bench("image::assets/bench.svg[A]\nimage::other/bench.svg[B]\n")

    def test_missing_targets_are_errors(self) -> None:
        for text in ("xref:GONE.adoc[Gone]", "link:gone/[Gone]", "image::gone.svg[Gone]"):
            with self.subTest(text=text), self.assertRaisesRegex(SystemExit, "does not exist"):
                self.stage_bench(text)

    def test_a_staged_page_without_a_source_is_an_error(self) -> None:
        self.write("doc/modules/ROOT/pages/renamed.adoc", "= Bench\n")
        with self.assertRaisesRegex(SystemExit, "renamed.adoc is not a page of the book"):
            self.stage_bench("== Bench\n")

    def test_a_file_in_two_pages_is_an_error(self) -> None:
        self.write("doc/src/copy.adoc", "include::../../dv/BENCH.adoc[]\n")
        with self.assertRaisesRegex(SystemExit, "is in both bench.adoc and copy.adoc"):
            self.stage_bench("== Bench\n")


class BookTest(unittest.TestCase):
    """The book in this repository."""

    def setUp(self) -> None:
        self.book = stage.read_book(stage.ROOT, BOOK_DIR / "src")

    def test_every_page_is_in_the_navigation(self) -> None:
        navigation = (BOOK_DIR / "modules" / "ROOT" / "nav.adoc").read_text(encoding="utf-8")
        listed = re.findall(r"xref:([\w-]+\.adoc)\[", navigation)
        self.assertEqual(sorted(listed), sorted(set(self.book.page_of.values())))

    def test_every_guide_page_and_testbench_document_is_published(self) -> None:
        documents = set((stage.ROOT / "tools" / "dv" / "doc").glob("*.adoc"))
        documents.remove(stage.ROOT / "tools" / "dv" / "doc" / "index.adoc")
        documents |= set(stage.ROOT.glob("hw/common/dv/docs/*.adoc"))
        documents |= set(stage.ROOT.glob("hw/sys/*/dv/docs/*_TB_ARCH.adoc"))
        self.assertEqual(documents - self.book.page_of.keys(), set())

    def test_the_index_links_to_every_plan(self) -> None:
        index = BOOK_DIR / "src" / "index.adoc"
        text = stage.rewrite_references(self.book, index, index.read_text(encoding="utf-8"))
        for name in ("*_VPLAN.adoc", "*_FCOV.adoc", "*_DEFERRED_DISPOSITION.adoc"):
            for plan in sorted(stage.ROOT.glob(f"hw/**/dv/docs/{name}")):
                with self.subTest(plan=plan.name):
                    self.assertIn(f"{GITHUB_FILES}{plan.relative_to(stage.ROOT).as_posix()}[", text)


if __name__ == "__main__":
    unittest.main()
