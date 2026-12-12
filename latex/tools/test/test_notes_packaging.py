"""Test deterministic packaging of compiled course-note releases."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import package_notes as package_notes_module
from package_notes import (
    CHECKSUMS_NAME,
    MANIFEST_NAME,
    RELEASE_NOTES_NAME,
    asset_filename,
    course_identity,
    course_metadata,
    package_release,
    sha256_file,
)


class NotesPackagingTests(unittest.TestCase):
    SOURCE_COMMIT = "a" * 40
    TIMESTAMP = "2026-08-04T12:00:00+00:00"

    @staticmethod
    def create_course(
        root: Path, year: int, slug: str, name: str, pdf: bytes | None = b"pdf"
    ) -> Path:
        course = root / str(year) / slug
        course.mkdir(parents=True)
        main = course / "main.tex"
        main.write_text(
            "\\documentclass{unipd-notes}\n"
            "\\unipdsetup{\n"
            f"  course = {{{name}}},\n"
            f"  degree-year = {{{year}}}\n"
            "}\n"
            "\\begin{document}\\end{document}\n",
            encoding="utf-8",
        )
        if pdf is not None:
            built = root / ".build" / str(year) / slug / "main.pdf"
            built.parent.mkdir(parents=True)
            built.write_bytes(pdf)
        return main

    def test_asset_names_preserve_validated_slugs_and_reject_unsafe_names(self) -> None:
        for year in (1, 2, 3):
            for slug in ("calculus-1", "probabilita-e-statistica", "a0-b2", "x"):
                with self.subTest(year=year, slug=slug):
                    self.assertEqual(asset_filename(year, slug), f"{year}-{slug}.pdf")
        for invalid in ("Invalid Course", "probabilità", "../course", "a--b", "-a", ""):
            with self.subTest(slug=invalid), self.assertRaisesRegex(ValueError, "kebab-case"):
                asset_filename(1, invalid)
        with self.assertRaisesRegex(ValueError, "degree year"):
            asset_filename(4, "course")

    def test_course_metadata_ignores_comments_and_preserves_escaped_percent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            main = Path(temporary_directory) / "main.tex"
            main.write_text(
                "% \\unipdsetup{course = {Commented course}}\n"
                "\\unipdsetup{course = {Systems \\% Design}}\n",
                encoding="utf-8",
            )

            self.assertEqual(
                course_metadata(main), {"course": r"Systems \% Design"}
            )

    def test_packaging_rejects_missing_or_malformed_course_metadata(self) -> None:
        for source in (
            "\\documentclass{unipd-notes}\n\\begin{document}\\end{document}\n",
            "\\unipdsetup{course = {Unclosed}\n",
            "\\unipdsetup{course = {}}\n",
        ):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                main = self.create_course(root, 1, "malformed", "Temporary")
                main.write_text(source, encoding="utf-8")

                with self.assertRaisesRegex(
                    ValueError, "missing or malformed non-empty course metadata"
                ):
                    package_release(
                        root,
                        root / ".build/release",
                        self.SOURCE_COMMIT,
                        self.TIMESTAMP,
                    )

    def test_release_timestamp_must_be_an_iso_datetime_with_offset(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            output = root / ".build" / "release"

            package_release(
                root,
                output,
                self.SOURCE_COMMIT,
                " 2026-08-04T12:00:00Z ",
            )
            manifest = json.loads((output / MANIFEST_NAME).read_text(encoding="utf-8"))
            self.assertEqual(manifest["release_timestamp"], "2026-08-04T12:00:00Z")

            for invalid in (
                "",
                "2026-08-04",
                "2026-08-04T12:00:00",
                "not-a-timestamp",
            ):
                with self.subTest(timestamp=invalid), self.assertRaisesRegex(
                    ValueError, "Release timestamp"
                ):
                    package_release(
                        root,
                        output,
                        self.SOURCE_COMMIT,
                        invalid,
                    )

    def test_manifest_checksums_and_ordering_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            self.create_course(root, 2, "zoology", "Zoology", b"second")
            self.create_course(root, 1, "linear-algebra", "Linear Algebra", b"first-b")
            self.create_course(root, 1, "calculus-1", "Calculus 1", b"first-a")
            output = root / ".build" / "release"

            assets = package_release(
                root,
                output,
                self.SOURCE_COMMIT,
                self.TIMESTAMP,
                "Snapshot",
                "Test description.",
            )
            first_contents = {
                path.name: path.read_bytes() for path in sorted(output.iterdir())
            }
            package_release(
                root,
                output,
                self.SOURCE_COMMIT,
                self.TIMESTAMP,
                "Snapshot",
                "Test description.",
            )
            second_contents = {
                path.name: path.read_bytes() for path in sorted(output.iterdir())
            }

            self.assertEqual(first_contents, second_contents)
            self.assertEqual(
                [asset.asset_filename for asset in assets],
                ["1-calculus-1.pdf", "1-linear-algebra.pdf", "2-zoology.pdf"],
            )
            manifest = json.loads((output / MANIFEST_NAME).read_text(encoding="utf-8"))
            self.assertEqual(manifest["source_commit"], self.SOURCE_COMMIT)
            self.assertEqual(manifest["release_timestamp"], self.TIMESTAMP)
            self.assertEqual(
                [course["course_name"] for course in manifest["courses"]],
                ["Calculus 1", "Linear Algebra", "Zoology"],
            )
            first_course = manifest["courses"][0]
            self.assertEqual(first_course["degree_year"], 1)
            self.assertEqual(first_course["course_slug"], "calculus-1")
            self.assertEqual(first_course["source_directory"], "1/calculus-1")
            self.assertEqual(first_course["file_size"], len(b"first-a"))
            self.assertEqual(
                first_course["sha256"], sha256_file(output / "1-calculus-1.pdf")
            )
            checksums = (output / CHECKSUMS_NAME).read_text(
                encoding="utf-8"
            ).splitlines()
            self.assertEqual(checksums, sorted(checksums, key=lambda line: line[66:]))
            for filename in (
                "1-calculus-1.pdf",
                "1-linear-algebra.pdf",
                "2-zoology.pdf",
                MANIFEST_NAME,
                RELEASE_NOTES_NAME,
            ):
                expected = f"{sha256_file(output / filename)}  {filename}"
                self.assertIn(expected, checksums)
            release_notes = (output / RELEASE_NOTES_NAME).read_text(encoding="utf-8")
            self.assertIn("# Snapshot", release_notes)
            self.assertIn("Test description.", release_notes)
            self.assertIn(self.SOURCE_COMMIT, release_notes)
            self.assertLess(
                release_notes.index("1-calculus-1.pdf"),
                release_notes.index("2-zoology.pdf"),
            )

    def test_annotation_pdfs_do_not_enter_clean_release_packages(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.create_course(root, 1, "calculus", "Calculus", b"clean PDF")
            output = root / ".build/release"
            package_release(root, output, self.SOURCE_COMMIT, self.TIMESTAMP)
            before = {path.name: path.read_bytes() for path in output.iterdir()}
            exports = (
                "annotations/1/calculus/annotated.pdf",
                "annotations/1/calculus/1-calculus.pdf",
            )
            for name in exports:
                pdf = root / name
                pdf.parent.mkdir(parents=True, exist_ok=True)
                pdf.write_bytes(b"handwriting")

            package_release(root, output, self.SOURCE_COMMIT, self.TIMESTAMP)

            self.assertEqual(
                {path.name: path.read_bytes() for path in output.iterdir()}, before
            )
            self.assertEqual((output / "1-calculus.pdf").read_bytes(), b"clean PDF")
            for name in exports:
                self.assertEqual((root / name).read_bytes(), b"handwriting")

    def test_cli_main_packages_description_and_explicit_release_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            self.create_course(root, 1, "calculus", "Calculus")
            description = root / "description.md"
            description.write_text("Reviewed notes.\n", encoding="utf-8")
            arguments = argparse.Namespace(
                root=root,
                source_commit=self.SOURCE_COMMIT,
                release_timestamp=self.TIMESTAMP,
                release_title="Semester release",
                description_file=Path("description.md"),
            )

            with (
                patch.object(
                    package_notes_module, "parse_arguments", return_value=arguments
                ),
                patch("builtins.print"),
            ):
                self.assertEqual(package_notes_module.main(), 0)

            notes = (root / ".build/release/RELEASE_NOTES.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("Reviewed notes.", notes)

    def test_missing_compiled_pdf_fails_without_partial_assets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            self.create_course(root, 1, "missing", "Missing", None)
            output = root / ".build" / "release"
            output.mkdir(parents=True)
            (output / "stale.pdf").write_bytes(b"stale")

            with self.assertRaisesRegex(FileNotFoundError, "Missing compiled course PDFs"):
                package_release(
                    root, output, self.SOURCE_COMMIT, self.TIMESTAMP
                )

            self.assertEqual(list(output.iterdir()), [])

    def test_invalid_course_paths_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            nested = root / "1" / "course" / "nested" / "main.tex"
            nested.parent.mkdir(parents=True)
            nested.write_text("source\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "expected <year>/<course>/main.tex"):
                course_identity(root, nested)
            with self.assertRaisesRegex(ValueError, "Invalid course path"):
                package_release(
                    root,
                    root / ".build" / "release",
                    self.SOURCE_COMMIT,
                    self.TIMESTAMP,
                )

    def test_duplicate_asset_names_are_rejected_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            self.create_course(root, 1, "course-a", "Course A")
            self.create_course(root, 1, "course-b", "Course B")
            output = root / ".build" / "release"

            with (
                patch(
                    "package_notes.asset_filename",
                    return_value="1-collision.pdf",
                ),
                self.assertRaisesRegex(ValueError, "Duplicate release asset name"),
            ):
                package_release(root, output, self.SOURCE_COMMIT, self.TIMESTAMP)

            self.assertFalse((output / "1-collision.pdf").exists())

    def test_output_outside_owned_release_staging_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            unsafe = root / "release"
            unsafe.mkdir()
            marker = unsafe / "keep.txt"
            marker.write_text("keep\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "refusing to clean"):
                package_release(
                    root, unsafe, self.SOURCE_COMMIT, self.TIMESTAMP
                )

            self.assertTrue(marker.is_file())

    def test_symlinked_build_input_is_not_copied_into_release(self) -> None:
        for relative in (".build/1", ".build/1/course", ".build/1/course/main.pdf"):
            with self.subTest(path=relative), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "repository"
                self.create_course(root, 1, "course", "Course", None)
                external = Path(tmp) / "external"
                external.mkdir()
                if relative == ".build/1":
                    pdf = external / "course/main.pdf"
                else:
                    pdf = external / "main.pdf"
                pdf.parent.mkdir(parents=True, exist_ok=True)
                pdf.write_bytes(b"not a repository build")
                link = root / relative
                link.parent.mkdir(parents=True, exist_ok=True)
                file_link = relative.endswith(".pdf")
                try:
                    link.symlink_to(pdf if file_link else external, target_is_directory=not file_link)
                except OSError as error:
                    self.skipTest(f"Symbolic links unavailable: {error}")
                output = root / ".build/release"
                with self.assertRaisesRegex(ValueError, "symlink"):
                    package_release(root, output, self.SOURCE_COMMIT, self.TIMESTAMP)
                self.assertFalse((output / "1-course.pdf").exists())
                self.assertEqual(pdf.read_bytes(), b"not a repository build")

    def test_empty_course_archive_generates_metadata_assets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            output = root / ".build" / "release"

            assets = package_release(
                root, output, self.SOURCE_COMMIT, self.TIMESTAMP
            )

            self.assertEqual(assets, [])
            manifest = json.loads((output / MANIFEST_NAME).read_text(encoding="utf-8"))
            self.assertEqual(manifest["courses"], [])
            self.assertIn(
                "No course PDFs are available",
                (output / RELEASE_NOTES_NAME).read_text(encoding="utf-8"),
            )
            self.assertTrue((output / CHECKSUMS_NAME).is_file())


if __name__ == "__main__":
    unittest.main()
