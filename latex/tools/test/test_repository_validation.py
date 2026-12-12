"""Test course layout and LaTeX source validation errors."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_repository as check_repository_module
from check_repository import (
    markdown_anchors,
    validate_components,
    validate_course,
    validate_integration_examples,
    validate_markdown_links,
    validate_source,
    validate_tracked_course_pdfs,
)
from git_test_case import GitTestCase


class RepositoryValidationTests(GitTestCase):
    @staticmethod
    def write_course(
        root: Path,
        *,
        year: str = "1",
        source: str | None = None,
        readme: str = "# Course\n\n<!-- GENERATED:START -->\n<!-- GENERATED:END -->\n",
    ) -> Path:
        main = root / year / "course" / "main.tex"
        main.parent.mkdir(parents=True)
        if source is None:
            academic_start = 2026 + int(year) - 1
            source = (
                "\\documentclass[italian]{unipd-notes}\n"
                "\\unipdsetup{\n"
                "  course = {Course},\n"
                "  course-code = {IN0000225},\n"
                "  channel = {B},\n"
                "  author = {Ada Lovelace},\n"
                f"  academic-year = {{{academic_start}--{academic_start + 1}}},\n"
                f"  degree-year = {{{year}}},\n"
                "  semester = {1},\n"
                "  date = {},\n"
                "  version = {0.1.0}\n"
                "}\n"
                "\\begin{document}\nContent.\n\\end{document}\n"
            )
        main.write_text(source, encoding="utf-8", newline="\n")
        (main.parent / "README.md").write_text(readme, encoding="utf-8")
        return main

    def test_valid_course_entry_point_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            main = self.write_course(root)

            self.assertEqual(validate_course(main, root), [])

    def test_source_only_course_has_no_tracked_pdf_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            subprocess.run(("git", "init", "--quiet"), cwd=root, check=True)
            main = self.write_course(root)
            exports = (
                "annotations/1/course/annotated.pdf",
                "annotations/2/algorithms/annotated.PDF",
                "annotations/3/networks/annotated.pdf",
            )
            for name in exports:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"study copy")
            subprocess.run(
                ("git", "add", "--", "1/course/main.tex", *exports), cwd=root, check=True
            )

            self.assertEqual(validate_course(main, root), [])
            self.assertEqual(validate_tracked_course_pdfs(root), [])

    def test_tracked_generated_course_pdf_is_rejected_with_removal_guidance(self) -> None:
        for year in (1, 2, 3):
            with self.subTest(year=year), tempfile.TemporaryDirectory() as temporary_directory:
                root = Path(temporary_directory)
                subprocess.run(("git", "init", "--quiet"), cwd=root, check=True)
                relative = f"{year}/algorithms/main.pdf"
                pdf = root / relative
                pdf.parent.mkdir(parents=True)
                pdf.write_bytes(b"pdf")
                subprocess.run(("git", "add", "-f", relative), cwd=root, check=True)

                errors = validate_tracked_course_pdfs(root)

                self.assertEqual(len(errors), 1)
                self.assertIn(relative, errors[0])
                self.assertIn("must not be committed", errors[0])
                self.assertIn("build the PDF locally", errors[0])
                self.assertIn("notes-latest release", errors[0])
                self.assertIn(f"git rm --cached -- {relative}", errors[0])

    def test_invalid_course_location_and_incomplete_document_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            nested = root / "1" / "course" / "nested" / "main.tex"
            nested.parent.mkdir(parents=True)
            nested.write_text("content\n", encoding="utf-8")
            invalid = root / "2" / "course" / "main.tex"
            invalid.parent.mkdir(parents=True)
            invalid.write_text("content\n", encoding="utf-8")

            self.assertTrue(validate_course(nested, root))
            errors = validate_course(invalid, root)
            self.assertTrue(any("documentclass" in error for error in errors))
            self.assertTrue(any("document environment" in error for error in errors))

            uppercase = root / "3" / "Invalid Course" / "main.tex"
            uppercase.parent.mkdir(parents=True)
            uppercase.write_text(
                "\\documentclass{unipd-notes}\n"
                "\\begin{document}\n\\end{document}\n",
                encoding="utf-8",
            )
            errors = validate_course(uppercase, root)
            self.assertTrue(any("lowercase kebab-case" in error for error in errors))

    def test_optional_course_code_and_channel_formats_are_validated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            main = self.write_course(
                root,
                source=(
                    "\\documentclass[italian]{unipd-notes}\n"
                    "\\unipdsetup{\n"
                    "  course = {Course},\n"
                    "  course-code = {in0000225},\n"
                    "  channel = {channel B},\n"
                    "  author = {Ada Lovelace},\n"
                    "  academic-year = {2026--2027},\n"
                    "  degree-year = {1},\n"
                    "  semester = {1},\n"
                    "  date = {},\n"
                    "  version = {0.1.0}\n"
                    "}\n"
                    "\\begin{document}\nContent.\n\\end{document}\n"
                ),
            )

            errors = validate_course(main, root)

            self.assertTrue(any("course-code must contain" in error for error in errors))
            self.assertTrue(any("channel must use" in error for error in errors))

    def test_generated_latex_escapes_are_valid_metadata_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            main = self.write_course(
                root,
                source=(
                    "\\documentclass[english]{unipd-notes}\n"
                    "\\unipdsetup{\n"
                    "  course = {Signals \\& Systems},\n"
                    "  author = {Ada \\textbackslash{} Lovelace},\n"
                    "  academic-year = {2026--2027},\n"
                    "  degree-year = {1},\n"
                    "  semester = {1},\n"
                    "  date = {3 September 2026},\n"
                    "  version = {0.1.0}\n"
                    "}\n"
                    "\\begin{document}\nContent.\n\\end{document}\n"
                ),
            )

            self.assertEqual(validate_course(main, root), [])

    def test_course_metadata_and_readme_requirements_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            main = self.write_course(
                root,
                year="2",
                source=(
                    "\\documentclass[italian,english]{unipd-notes}\n"
                    "\\unipdsetup{\n"
                    "  course = {},\n"
                    "  author = {Your Name},\n"
                    "  academic-year = {2026--2027},\n"
                    "  degree-year = {1},\n"
                    "  semester = {3},\n"
                    "  version = {}\n"
                    "}\n"
                    "\\begin{document}\\end{document}\n"
                ),
                readme="# Course\n<!-- GENERATED:START -->\n",
            )

            errors = validate_course(main, root)

            expected_messages = (
                "exactly one supported language",
                "must define date",
                "course metadata must not be empty",
                "author metadata must be non-empty and not a placeholder",
                "degree-year must match directory year 2",
                "semester must be 1 or 2",
                "academic-year must be 2027--2028",
                "version metadata must not be empty",
                "generated README markers",
            )
            for message in expected_messages:
                self.assertTrue(
                    any(message in error for error in errors),
                    f"missing validation error containing: {message}",
                )

    def test_course_requires_readme_setup_and_supported_class(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            main = root / "1" / "course" / "main.tex"
            main.parent.mkdir(parents=True)
            main.write_text(
                "\\documentclass{article}\n"
                "\\begin{document}Content.\\end{document}\n",
                encoding="utf-8",
            )

            errors = validate_course(main, root)

            self.assertTrue(any("using unipd-notes" in error for error in errors))
            self.assertTrue(any("must declare \\unipdsetup" in error for error in errors))
            self.assertTrue(any("missing required course README" in error for error in errors))

    def test_repository_main_reports_partial_course_structures(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "1").write_text("not a directory\n", encoding="utf-8")
            (root / "2" / "partial-course").mkdir(parents=True)
            with (
                patch.object(
                    check_repository_module, "repository_root", return_value=root
                ),
                patch.object(
                    check_repository_module,
                    "validate_tracked_course_pdfs",
                    return_value=[],
                ),
                patch.object(
                    check_repository_module, "validate_components", return_value=[]
                ),
                patch.object(
                    check_repository_module,
                    "validate_integration_examples",
                    return_value=[],
                ),
                patch("builtins.print") as print_mock,
            ):
                self.assertEqual(check_repository_module.main(), 1)

            diagnostics = "\n".join(
                str(call.args[0]) for call in print_mock.call_args_list if call.args
            )
            self.assertIn("expected a course-year directory", diagnostics)
            self.assertIn("course directory is missing main.tex", diagnostics)

    def test_repository_main_accepts_empty_archive_with_valid_shared_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            context = root / ".context"
            context.mkdir()
            (context / "reference.tex").write_bytes(b"not UTF-8: \xff")
            (context / "reference.md").write_text(
                "[Private local target](missing.md)\n", encoding="utf-8"
            )
            with (
                patch.object(
                    check_repository_module, "repository_root", return_value=root
                ),
                patch.object(
                    check_repository_module,
                    "validate_tracked_course_pdfs",
                    return_value=[],
                ),
                patch.object(
                    check_repository_module, "validate_components", return_value=[]
                ),
                patch.object(
                    check_repository_module,
                    "validate_integration_examples",
                    return_value=[],
                ),
                patch("builtins.print"),
            ):
                self.assertEqual(check_repository_module.main(), 0)

    def test_local_environments_are_ignored_but_new_sources_are_checked(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            main = self.write_course(root)
            local_directories = (
                ".venv", "venv", ".mypy_cache", ".ruff_cache", ".pytest_cache",
                "__pycache__", "htmlcov", ".ipynb_checkpoints", ".vscode", ".idea",
                "latex/tools/.venv",
            )
            for relative in local_directories:
                dependency = root / relative / "lib/site-packages/example"
                dependency.mkdir(parents=True)
                (dependency / "README.md").write_text(
                    "[Upstream documentation](docs/missing.md)\n", encoding="utf-8"
                )
                (dependency / "sample.tex").write_bytes(b"invalid UTF-8: \xff")

            with (
                patch.object(check_repository_module, "repository_root", return_value=root),
                patch.object(
                    check_repository_module, "validate_tracked_course_pdfs", return_value=[]
                ),
                patch.object(check_repository_module, "validate_components", return_value=[]),
                patch.object(
                    check_repository_module, "validate_integration_examples", return_value=[]
                ),
                patch("builtins.print") as print_mock,
            ):
                status = check_repository_module.main()
                self.assertEqual(status, 0, str(print_mock.call_args_list))
                # New, unstaged course sources and documentation must still be checked.
                (main.parent / "new-lecture.tex").write_bytes(b"\tBad indentation\n")
                (root / "new-guide.md").write_text(
                    "[Missing](missing.md)\n", encoding="utf-8"
                )
                print_mock.reset_mock()
                self.assertEqual(check_repository_module.main(), 1)

            diagnostics = "\n".join(
                str(call.args[0]) for call in print_mock.call_args_list if call.args
            )
            self.assertIn("new-lecture.tex", diagnostics)
            self.assertIn("new-guide.md", diagnostics)
            self.assertNotIn("site-packages", diagnostics)

    def test_component_validation_requires_exact_package_and_example_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            component = root / "latex" / "components" / "code"
            example = component / "example"
            example.mkdir(parents=True)
            (component / "code.sty").write_text("package\n", encoding="utf-8")
            (example / "main.tex").write_text("source\n", encoding="utf-8")
            (example / "main.pdf").write_bytes(b"pdf")

            self.assertEqual(validate_components(root), [])

            invalid_component = root / "latex" / "components" / "Invalid Component"
            invalid_example = invalid_component / "example"
            invalid_example.mkdir(parents=True)
            (invalid_component / "Invalid Component.sty").write_text(
                "package\n", encoding="utf-8"
            )
            (invalid_example / "main.tex").write_text("source\n", encoding="utf-8")
            (invalid_example / "main.pdf").write_bytes(b"pdf")
            errors = validate_components(root)
            self.assertTrue(any("lowercase kebab-case" in error for error in errors))

            (example / "main.log").write_text("temporary\n", encoding="utf-8")
            errors = validate_components(root)
            self.assertTrue(any("unexpected component example" in error for error in errors))

    def test_integration_projects_require_source_pdf_and_readme(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            integration = root / "latex" / "integration"
            english = integration / "english"
            english.mkdir(parents=True)
            (english / "main.tex").write_text(
                "\\documentclass[english]{unipd-notes}\n", encoding="utf-8"
            )

            errors = validate_integration_examples(root)
            self.assertTrue(any("missing required file" in error for error in errors))
            self.assertTrue(
                any("missing integration example" in error for error in errors)
            )

            (english / "main.pdf").write_bytes(b"pdf")
            (english / "README.md").write_text("# English\n", encoding="utf-8")
            italian = integration / "italian"
            italian.mkdir()
            (italian / "main.tex").write_text(
                "\\documentclass[italian]{unipd-notes}\n", encoding="utf-8"
            )
            (italian / "main.pdf").write_bytes(b"pdf")
            (italian / "README.md").write_text("# Italiano\n", encoding="utf-8")
            self.assertEqual(validate_integration_examples(root), [])

            (english / "main.log").write_text("log\n", encoding="utf-8")
            errors = validate_integration_examples(root)
            self.assertTrue(
                any("unexpected integration entry" in error for error in errors)
            )

    def test_markdown_link_validation_reports_missing_local_targets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            docs = root / "docs"
            docs.mkdir()
            (docs / "target.md").write_text("# Section\n", encoding="utf-8")
            page = docs / "page.md"
            page.write_text(
                "# Local heading\n"
                "[Valid](target.md#section)\n"
                "[Local](#local-heading)\n"
                "[External](https://example.com)\n"
                "[Missing](missing.md)\n"
                "[Missing anchor](target.md#renamed)\n",
                encoding="utf-8",
            )

            errors = validate_markdown_links(page, root)

            self.assertEqual(len(errors), 2)
            self.assertIn("page.md:5", errors[0])
            self.assertIn("missing.md", errors[0])
            self.assertIn("page.md:6", errors[1])
            self.assertIn("broken Markdown anchor", errors[1])

    def test_markdown_links_decode_paths_after_parsing_urls(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "part#one.md").write_text("# Target\n", encoding="utf-8")
            (root / "literal%23.md").write_text("# Target\n", encoding="utf-8")
            page = root / "page.md"
            page.write_text(
                "[Hash in filename](part%23one.md#target)\n"
                "[Literal percent](literal%2523.md#target)\n"
                "[Encoded anchor](part%23one.md#%74arget)\n"
                "[Missing anchor](part%23one.md#absent)\n",
                encoding="utf-8",
            )
            self.assertEqual(
                validate_markdown_links(page, root),
                ["page.md:4: broken Markdown anchor: part%23one.md#absent"],
            )

    def test_markdown_anchor_generation_handles_duplicates_and_fences(self) -> None:
        anchors = markdown_anchors(
            "# Installation & setup\n"
            "## Repeated\n"
            "## Repeated\n"
            "```markdown\n# Not a heading\n```\n"
        )

        self.assertEqual(
            anchors, {"installation--setup", "repeated", "repeated-1"}
        )

    def test_markdown_fences_ignore_examples_and_preserve_link_line_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            for marker in ("`", "~"):
                with self.subTest(marker=marker):
                    page = root / "page.md"
                    page.write_text(
                        "# Page\n"
                        f"{marker * 4}markdown\n"
                        f"{marker * 3}\n"
                        "# Example heading\n"
                        "[Example](absent.md)\n"
                        f"{marker * 3}\n"
                        f"{marker * 4}not-a-closing-fence\n"
                        "[Still an example](absent.md)\n"
                        f"{marker * 5}\n"
                        "## Actual heading\n"
                        "[Valid](#actual-heading)\n"
                        "[Missing](missing.md)\n",
                        encoding="utf-8",
                    )

                    self.assertEqual(
                        markdown_anchors(page.read_text(encoding="utf-8")),
                        {"page", "actual-heading"},
                    )
                    self.assertEqual(
                        validate_markdown_links(page, root),
                        ["page.md:12: broken Markdown link: missing.md"],
                    )

    def test_markdown_anchor_suffixes_do_not_collide_with_literal_headings(self) -> None:
        self.assertEqual(
            markdown_anchors("# A\n# A\n# A-1\n# A\n# A-1\n"),
            {"a", "a-1", "a-1-1", "a-2", "a-1-2"},
        )
        self.assertEqual(
            markdown_anchors("# A-1\n# A\n# A\n"),
            {"a-1", "a", "a-2"},
        )

    def test_source_hygiene_errors_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source.tex"
            source.write_bytes(b"<<<<<<< HEAD\r\n\tcontent  ")

            errors = validate_source(source, root)

            self.assertTrue(any("LF line endings" in error for error in errors))
            self.assertTrue(any("end with a newline" in error for error in errors))
            self.assertTrue(any("merge-conflict" in error for error in errors))
            self.assertTrue(any("tab characters" in error for error in errors))
            self.assertTrue(any("trailing whitespace" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
