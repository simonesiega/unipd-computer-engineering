"""Test course metadata, naming, and skeleton creation."""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import create_course as create_course_module
from build import (
    affected_documents,
    build_directory,
    course_release_pdf_target,
    discover_documents,
    process_document,
)
from check_repository import validate_course
from create_course import (
    Course,
    academic_year,
    author_name,
    channel,
    course_code,
    create_course,
    escape_latex,
    iso_date,
    kebab_case,
    localized_date,
)
from package_notes import discover_courses, package_release


class CourseCreationTests(unittest.TestCase):
    def test_kebab_case_normalizes_names(self) -> None:
        self.assertEqual(kebab_case("  Analisi Matematica 1  "), "analisi-matematica-1")
        self.assertEqual(
            kebab_case("Probabilità e Statistica"), "probabilita-e-statistica"
        )

    def test_latex_metadata_characters_are_escaped(self) -> None:
        replacements = {
            "\\": r"\textbackslash{}",
            "{": r"\{",
            "}": r"\}",
            "$": r"\$",
            "&": r"\&",
            "#": r"\#",
            "%": r"\%",
            "_": r"\_",
            "~": r"\textasciitilde{}",
            "^": r"\textasciicircum{}",
        }
        for character, escaped in replacements.items():
            with self.subTest(character=character):
                self.assertEqual(escape_latex(character), escaped)
        self.assertEqual(escape_latex("Probabilità"), "Probabilità")

    def test_author_names_reject_blank_and_known_placeholders(self) -> None:
        self.assertEqual(author_name("  Ada Lovelace  "), "Ada Lovelace")
        for invalid in ("", "Your Name", "Nome Cognome", "TODO", "TBD"):
            with self.subTest(value=invalid), self.assertRaises(
                argparse.ArgumentTypeError
            ):
                author_name(invalid)

    def test_optional_course_identifiers_are_validated(self) -> None:
        self.assertEqual(course_code("  IN0000225  "), "IN0000225")
        self.assertEqual(course_code("INP9087560"), "INP9087560")
        self.assertEqual(course_code("IN10100190"), "IN10100190")
        self.assertEqual(channel("  B  "), "B")
        self.assertEqual(channel("A-K"), "A-K")
        for invalid in ("in0000225", "IN225", "IN 0000225"):
            with self.subTest(course_code=invalid), self.assertRaises(
                argparse.ArgumentTypeError
            ):
                course_code(invalid)
        for invalid in ("channel B", "a-k", "A K"):
            with self.subTest(channel=invalid), self.assertRaises(
                argparse.ArgumentTypeError
            ):
                channel(invalid)

    def test_course_start_dates_are_validated_and_localized(self) -> None:
        self.assertEqual(iso_date("2026-09-28"), "2026-09-28")
        self.assertEqual(localized_date("2026-09-28", "italian"), "28 settembre 2026")
        self.assertEqual(localized_date("2026-09-28", "english"), "28 September 2026")
        for invalid in ("tomorrow", "TODO", "2026-02-30", "28 September 2026"):
            with self.subTest(value=invalid), self.assertRaises(
                argparse.ArgumentTypeError
            ):
                iso_date(invalid)

    def test_academic_year_follows_degree_year(self) -> None:
        self.assertEqual(academic_year(1), "2026--2027")
        self.assertEqual(academic_year(2), "2027--2028")
        self.assertEqual(academic_year(3), "2028--2029")

    def test_standard_layout_and_metadata_are_created(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            course = Course(
                1,
                "Analisi Matematica 1",
                "Analisi 1",
                "Name",
                1,
                "3 agosto 2026",
                "italian",
                "Ada Lovelace",
                "IN0000225",
                "B",
            )

            directory = create_course(root, course)

            self.assertEqual(directory, root / "1" / "analisi-matematica-1")
            self.assertTrue((directory / "main.tex").is_file())
            self.assertTrue((directory / "README.md").is_file())
            self.assertTrue((directory / "sections").is_dir())
            self.assertTrue((directory / "sections" / ".gitkeep").is_file())
            self.assertTrue((directory / "assets").is_dir())
            self.assertTrue((directory / "assets" / ".gitkeep").is_file())
            main = (directory / "main.tex").read_text(encoding="utf-8")
            readme = (directory / "README.md").read_text(encoding="utf-8")
            self.assertIn(r"\documentclass[italian]{unipd-notes}", main)
            self.assertIn("academic-year = {2026--2027}", main)
            self.assertIn("degree-year = {1}", main)
            self.assertIn("course-code = {IN0000225}", main)
            self.assertIn("channel = {B}", main)
            self.assertIn("author = {Ada Lovelace}", main)
            self.assertIn("date = {3 agosto 2026}", main)
            self.assertNotIn(r"\today", main)
            self.assertIn("document-type = {Appunti delle lezioni}", main)
            self.assertIn(r"\makecoursefrontmatter", main)
            self.assertIn(r"\makecoursemainmatter", main)
            self.assertIn(r"\chapter{Introduzione}", main)
            self.assertIn("Aggiungere qui i contenuti del corso.", main)
            self.assertIn("contenuti generati del corso", readme)

    def test_english_course_scaffold_is_localized(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            course = Course(
                1,
                "Computer Architecture",
                "Architecture",
                "Name",
                1,
                "3 August 2026",
                "english",
                "Grace Hopper",
            )

            directory = create_course(root, course)
            main = (directory / "main.tex").read_text(encoding="utf-8")
            readme = (directory / "README.md").read_text(encoding="utf-8")

            self.assertIn(r"\documentclass[english]{unipd-notes}", main)
            self.assertIn("author = {Grace Hopper}", main)
            self.assertIn("course-code = {}", main)
            self.assertIn("channel = {}", main)
            self.assertIn("document-type = {Lecture notes}", main)
            self.assertIn(r"\chapter{Introduction}", main)
            self.assertIn("Add the course content here.", main)
            self.assertIn("generated course contents", readme)

    def test_new_courses_integrate_without_registration_for_all_supported_metadata(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            documents: list[Path] = []
            expected_assets: dict[str, str] = {}
            for year, semester, language in product(
                (1, 2, 3), (1, 2), ("italian", "english")
            ):
                with self.subTest(year=year, semester=semester, language=language):
                    start = (
                        f"{2025 + year}-09-28" if semester == 1
                        else f"{2026 + year}-03-01"
                    )
                    directory = create_course(
                        root,
                        Course(
                            year=year,
                            name=f"Test Course {year} {semester} {language}",
                            short_name="Test Course",
                            professor="Test Professor",
                            semester=semester,
                            course_start_date=localized_date(start, language),
                            language=language,
                            author="Test Author",
                        ),
                    )
                    document = directory / "main.tex"
                    documents.append(document)
                    self.assertEqual(validate_course(document, root), [])

                    relative = directory.relative_to(root)
                    for filename in (
                        "main.tex", "sections/topic.tex", "assets/data.csv",
                        "references.bib", "notation.tex",
                    ):
                        self.assertEqual(
                            affected_documents(root, [relative / filename]),
                            [document],
                        )

                    # Synthetic build outputs exercise tool interoperability,
                    # not TeX compilation or the visual quality of a document.
                    output = build_directory(root, document)
                    self.assertEqual(output, root / ".build" / relative)
                    output.mkdir(parents=True)
                    (output / "main.pdf").write_bytes(b"synthetic PDF fixture")
                    (output / "main.toc").write_text(
                        "\\contentsline {chapter}{Topic}{1}{chapter.1}%\n",
                        encoding="utf-8", newline="\n",
                    )
                    with patch("builtins.print"):
                        process_document(
                            root, document, compile_enabled=False,
                            readme_enabled=True, check_generated=False,
                        )

                    filename = f"{year}-{directory.name}.pdf"
                    expected_assets[filename] = relative.as_posix()
                    target = course_release_pdf_target(root, document)
                    self.assertTrue(target.endswith(f"/notes-latest/{filename}"))
                    readme = (directory / "README.md").read_text(encoding="utf-8")
                    heading = (
                        "Indice dei contenuti" if language == "italian"
                        else "Table of contents"
                    )
                    self.assertIn(f"## {heading}", readme)
                    self.assertIn(f"]({target})", readme)
                    self.assertIn("Topic — p. 1", readme)
                    self.assertFalse((directory / "main.pdf").exists())

            self.assertEqual(discover_documents(root), sorted(documents))
            self.assertEqual(discover_courses(root), sorted(documents))
            assets = package_release(
                root, root / ".build/release", "a" * 40, "2026-08-04T12:00:00Z"
            )
            self.assertEqual(len(assets), 12)
            self.assertEqual(
                {asset.asset_filename: asset.source_directory for asset in assets},
                expected_assets,
            )
            for asset in assets:
                self.assertEqual(
                    (root / ".build/release" / asset.asset_filename).read_bytes(),
                    b"synthetic PDF fixture",
                )

    def test_symlinked_year_is_rejected_without_writing_outside_repository(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repository"
            root.mkdir()
            external = Path(tmp) / "external"
            external.mkdir()
            try:
                (root / "2").symlink_to(external, target_is_directory=True)
            except OSError as error:
                self.skipTest(f"Symbolic links unavailable: {error}")
            course = Course(
                2, "Operating Systems", "Systems", "Test Professor", 1,
                "3 August 2027", "english", "Test Author",
            )
            with self.assertRaisesRegex(ValueError, "symlink"):
                create_course(root, course)
            self.assertEqual(list(external.iterdir()), [])

    def test_partial_course_is_removed_when_scaffolding_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            course = Course(
                1,
                "Operating Systems",
                "Systems",
                "Name",
                1,
                "3 August 2026",
                "english",
                "Ada Lovelace",
            )
            original_write_text = Path.write_text

            def fail_on_readme(
                path: Path,
                data: str,
                encoding: str | None = None,
                errors: str | None = None,
                newline: str | None = None,
            ) -> int:
                if path.name == "README.md":
                    raise OSError("simulated write failure")
                return original_write_text(
                    path,
                    data,
                    encoding=encoding,
                    errors=errors,
                    newline=newline,
                )

            with (
                patch.object(Path, "write_text", fail_on_readme),
                self.assertRaisesRegex(OSError, "simulated write failure"),
            ):
                create_course(root, course)

            self.assertFalse((root / "1" / "operating-systems").exists())

    def test_cli_main_creates_course_with_explicit_author(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            arguments = [
                "create_course.py",
                "--year", "1",
                "--course", "Operating Systems",
                "--short-course", "Systems",
                "--professor", "Name",
                "--course-code", "IN0000225",
                "--channel", "B",
                "--semester", "1",
                "--author", "Ada Lovelace",
                "--date", "2026-08-03",
                "--language", "english",
            ]
            with (
                patch.object(sys, "argv", arguments),
                patch.object(
                    create_course_module, "repository_root", return_value=root
                ),
                patch("builtins.print") as printed,
            ):
                self.assertEqual(create_course_module.main(), 0)

            self.assertIn(
                "Next step: docker compose run --rm texlive "
                "python3 latex/tools/build.py 1/operating-systems",
                [str(call.args[0]) for call in printed.call_args_list],
            )
            source = (root / "1" / "operating-systems" / "main.tex").read_text(
                encoding="utf-8"
            )
            self.assertIn("course-code = {IN0000225}", source)
            self.assertIn("channel = {B}", source)
            self.assertIn("author = {Ada Lovelace}", source)
            self.assertIn("date = {3 August 2026}", source)

            arguments_without_identifiers = [
                "create_course.py",
                "--year", "1",
                "--course", "Computer Networks",
                "--short-course", "Networks",
                "--professor", "Name",
                "--semester", "1",
                "--author", "Ada Lovelace",
                "--date", "2026-08-03",
                "--language", "english",
            ]
            with (
                patch.object(sys, "argv", arguments_without_identifiers),
                patch.object(
                    create_course_module, "repository_root", return_value=root
                ),
                patch("builtins.print"),
            ):
                self.assertEqual(create_course_module.main(), 0)

            optional_source = (
                root / "1" / "computer-networks" / "main.tex"
            ).read_text(encoding="utf-8")
            self.assertIn("course-code = {}", optional_source)
            self.assertIn("channel = {}", optional_source)

    def test_duplicate_slug_is_rejected_across_years(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            create_course(
                root,
                Course(
                    1,
                    "Analisi Matematica 1",
                    "Analisi 1",
                    "Name",
                    1,
                    "3 agosto 2026",
                    "italian",
                    "Ada Lovelace",
                ),
            )

            with self.assertRaises(FileExistsError):
                create_course(
                    root,
                    Course(
                        2,
                        "Analisi Matematica 1",
                        "Analisi 1",
                        "Name",
                        1,
                        "3 agosto 2026",
                        "italian",
                        "Ada Lovelace",
                    ),
                )

    def test_invalid_course_values_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            with self.assertRaises(ValueError):
                create_course(
                    root,
                    Course(
                        4,
                        "Course",
                        "Course",
                        "Name",
                        1,
                        "3 agosto 2026",
                        "italian",
                        "Ada Lovelace",
                    ),
                )
            with self.assertRaises(ValueError):
                create_course(
                    root,
                    Course(
                        1,
                        "Course",
                        "Course",
                        "Name",
                        3,
                        "3 agosto 2026",
                        "italian",
                        "Ada Lovelace",
                    ),
                )
            with self.assertRaises(ValueError):
                create_course(
                    root,
                    Course(
                        1,
                        "Course",
                        "Course",
                        "Name",
                        1,
                        "3 agosto 2026",
                        "german",
                        "Ada Lovelace",
                    ),
                )
            with self.assertRaisesRegex(ValueError, "placeholder"):
                create_course(
                    root,
                    Course(
                        1,
                        "Course",
                        "Course",
                        "Name",
                        1,
                        "3 agosto 2026",
                        "italian",
                        "Your Name",
                    ),
                )

        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "create_course.py"),
                "--year",
                "1",
                "--course",
                "Course",
                "--short-course",
                "Course",
                "--professor",
                "Name",
                "--semester",
                "1",
                "--author",
                "Ada Lovelace",
                "--date",
                " ",
                "--language",
                "italian",
            ],
            capture_output=True,
            check=False,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("argument --date: date must use ISO YYYY-MM-DD format", result.stderr)

        for invalid_language in ("", "german"):
            with self.subTest(language=invalid_language):
                result = subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve().parents[1] / "create_course.py"),
                        "--year",
                        "1",
                        "--course",
                        "Course",
                        "--short-course",
                        "Course",
                        "--professor",
                        "Name",
                        "--semester",
                        "1",
                        "--author",
                        "Ada Lovelace",
                        "--date",
                        "2026-08-03",
                        "--language",
                        invalid_language,
                    ],
                    capture_output=True,
                    check=False,
                    text=True,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("argument --language: invalid choice", result.stderr)


if __name__ == "__main__":
    unittest.main()
