"""Test document selection, compilation state, and generated outputs."""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build as build_module
from build import (
    TocEntry,
    affected_documents,
    course_identifiers,
    course_release_pdf_target,
    discover_documents,
    document_language,
    generated_file_error,
    parse_toc,
    process_document,
    process_documents,
    render_generated_markdown,
    resolve_document,
    validate_arguments,
)
from git_test_case import GitTestCase


class BuildSelectionTests(GitTestCase):
    @staticmethod
    def create_document(root: Path, relative: str) -> Path:
        document = root / relative / "main.tex"
        document.parent.mkdir(parents=True)
        document.write_text("\\begin{document}\\end{document}\n", encoding="utf-8")
        return document.resolve()

    @staticmethod
    def arguments(**overrides: object) -> argparse.Namespace:
        values: dict[str, object] = {
            "targets": ["1/course"],
            "all": False,
            "changed": False,
            "changed_from": None,
            "changed_to": "HEAD",
            "changed_file_list": None,
            "list_targets": False,
            "no_compile": False,
            "no_readme": False,
            "rebuild": False,
            "clean": False,
            "keep_going": False,
            "check_generated": False,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_build_argument_validation_rejects_conflicting_modes(self) -> None:
        invalid_arguments = (
            self.arguments(no_compile=True, check_generated=True),
            self.arguments(no_readme=True, check_generated=True),
            self.arguments(no_compile=True, rebuild=True),
            self.arguments(changed=True),
            self.arguments(targets=[], changed=True, changed_from="HEAD~1"),
            self.arguments(targets=[], changed=True, changed_file_list="paths.nul"),
            self.arguments(targets=[], all=True, changed=True),
            self.arguments(targets=[], all=False),
            self.arguments(all=True),
        )
        for arguments in invalid_arguments:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                validate_arguments(arguments)

    def test_incremental_compilation_preserves_auxiliary_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            document = self.create_document(root, "1/course")
            output = build_module.build_directory(root, document)
            invocations = 0

            def latexmk(command: list[str], **kwargs: object) -> None:
                nonlocal invocations
                if invocations:
                    self.assertEqual((output / "main.aux").read_bytes(), b"auxiliary")
                    self.assertEqual((output / "main.fdb_latexmk").read_bytes(), b"database")
                (output / "main.pdf").write_bytes(b"PDF")
                (output / "main.aux").write_bytes(b"auxiliary")
                (output / "main.fdb_latexmk").write_bytes(b"database")
                invocations += 1

            with (
                patch.object(build_module.shutil, "which", return_value="latexmk"),
                patch.object(build_module.subprocess, "run", side_effect=latexmk),
            ):
                build_module.compile_document(root, document, publish=False)
                with patch.dict(os.environ, {"HOSTNAME": "another-container"}):
                    build_module.compile_document(root, document, publish=False)
                document.write_text("Edited source.\n", encoding="utf-8")
                build_module.compile_document(root, document, publish=False)
            self.assertEqual(invocations, 3)
            self.assertFalse((document.parent / "main.pdf").exists())

    def test_rebuild_and_generated_check_discard_only_selected_auxiliaries(self) -> None:
        for mode in ("rebuild", "check-generated"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                document = self.create_document(root, "1/course")
                output = build_module.build_directory(root, document)
                other_output = root / ".build/2/other/main.aux"
                other_output.parent.mkdir(parents=True)
                other_output.write_bytes(b"unrelated")

                def latexmk(
                    command: list[str], output: Path = output, **kwargs: object,
                ) -> None:
                    self.assertFalse((output / "main.aux").exists())
                    (output / "main.pdf").write_bytes(b"PDF")
                    (output / "main.toc").write_text("", encoding="utf-8")
                    (output / "main.aux").write_bytes(b"auxiliary")

                with (
                    patch.object(build_module.shutil, "which", return_value="latexmk"),
                    patch.object(build_module.subprocess, "run", side_effect=latexmk),
                ):
                    process_document(root, document, True, True, False)
                    process_document(
                        root, document, True, True, mode == "check-generated",
                        rebuild=mode == "rebuild",
                    )
                self.assertEqual(other_output.read_bytes(), b"unrelated")

    def test_incompatible_compilation_context_discards_auxiliary_state(self) -> None:
        for change in ("compose", "environment", "tool", "missing-marker", "invalid-marker"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                document = self.create_document(root, "1/course")
                compose = root / "compose.yaml"
                compose.write_text("image: original\n", encoding="utf-8")
                output = build_module.build_directory(root, document)
                executable = root / "latexmk"
                executable.write_bytes(b"original compiler")

                def latexmk(
                    command: list[str], output: Path = output, **kwargs: object,
                ) -> None:
                    self.assertFalse((output / "main.aux").exists())
                    (output / "main.pdf").write_bytes(b"PDF")
                    (output / "main.aux").write_bytes(b"auxiliary")

                with (
                    patch.dict(os.environ, {"TEXINPUTS": "original"}),
                    patch.object(build_module.shutil, "which", return_value=str(executable)),
                    patch.object(build_module.subprocess, "run", side_effect=latexmk),
                ):
                    build_module.compile_document(root, document, publish=False)
                    if change == "compose":
                        compose.write_text("image: updated\n", encoding="utf-8")
                    elif change == "environment":
                        os.environ["TEXINPUTS"] = "updated"
                    elif change == "tool":
                        executable.write_bytes(b"updated compiler version")
                    elif change == "missing-marker":
                        (output / "main.build-context").unlink()
                    else:
                        (output / "main.build-context").write_bytes(b"\xffinvalid")
                    build_module.compile_document(root, document, publish=False)

    def test_compilation_rejects_symlinked_cached_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            document = self.create_document(root, "1/course")
            output = build_module.build_directory(root, document)
            output.mkdir(parents=True)
            external = root / "keep.txt"
            external.write_bytes(b"keep")
            try:
                (output / "main.aux").symlink_to(external)
            except OSError as error:
                self.skipTest(f"Symbolic links unavailable: {error}")
            with (
                patch.object(build_module.shutil, "which", return_value="latexmk"),
                patch.object(build_module.subprocess, "run") as run,
                self.assertRaisesRegex(ValueError, "symlink"),
            ):
                build_module.compile_document(root, document, publish=False)
            run.assert_not_called()
            self.assertEqual(external.read_bytes(), b"keep")

    def test_container_font_cache_is_shared_and_invalidated_with_its_environment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            first = self.create_document(root, "2/first")
            second = self.create_document(root, "2/second")
            compose = root / "compose.yaml"
            compose.write_text("image: original\n", encoding="utf-8")
            font = root / "latex/fonts/test.otf"
            font.parent.mkdir(parents=True)
            font.write_bytes(b"first font")
            caches: list[Path] = []

            def latexmk(
                command: list[str], *, cwd: Path, env: dict[str, str], **kwargs: object,
            ) -> None:
                cache = Path(env["TEXMFCACHE"])
                self.assertEqual(env["TEXMFVAR"], str(cache))
                self.assertTrue(cache.is_relative_to(root / ".build/texmf-cache"))
                self.assertTrue(cache.is_dir())
                (cache / "keep.txt").write_bytes(b"font cache")
                caches.append(cache)
                (build_module.build_directory(root, cwd / "main.tex") / "main.pdf").write_bytes(b"PDF")

            with (
                patch.dict(os.environ, {
                    "UNIPD_TEXMF_CACHE": "1", "TEXMFVAR": "native-cache", "TEXMFCACHE": "native-cache",
                }),
                patch.object(build_module.shutil, "which", return_value="latexmk"),
                patch.object(build_module.subprocess, "run", side_effect=latexmk),
            ):
                build_module.compile_document(root, first, publish=False)
                build_module.compile_document(root, second, publish=False)
                build_module.compile_document(root, first, publish=False, rebuild=True)
                self.assertEqual(caches[:3], [caches[0]] * 3)
                compose.write_text("image: updated\n", encoding="utf-8")
                build_module.compile_document(root, first, publish=False)
                self.assertNotEqual(caches[-1], caches[0])
                font.write_bytes(b"replacement font with different metrics")
                build_module.compile_document(root, first, publish=False)
                self.assertNotEqual(caches[-1], caches[-2])
            self.assertTrue(all((cache / "keep.txt").is_file() for cache in caches))

    def test_container_font_cache_rejects_linked_output_before_compilation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "repository"
            document = self.create_document(root, "2/course")
            external = Path(tmp) / "external"
            external.mkdir()
            cache = root / ".build/texmf-cache"
            cache.parent.mkdir()
            try:
                cache.symlink_to(external, target_is_directory=True)
            except OSError as error:
                self.skipTest(f"Symbolic links unavailable: {error}")
            with (
                patch.dict(os.environ, {"UNIPD_TEXMF_CACHE": "1"}),
                patch.object(build_module.shutil, "which", return_value="latexmk"),
                patch.object(build_module.subprocess, "run") as run,
                self.assertRaisesRegex(ValueError, "symlink"),
            ):
                build_module.compile_document(root, document, publish=False)
            run.assert_not_called()
            self.assertEqual(list(external.iterdir()), [])

    def test_native_tex_cache_configuration_is_left_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            document = self.create_document(root, "2/course")

            def latexmk(command: list[str], *, env: dict[str, str], **kwargs: object) -> None:
                self.assertEqual(env["TEXMFVAR"], "native-var")
                self.assertEqual(env["TEXMFCACHE"], "native-cache")
                (build_module.build_directory(root, document) / "main.pdf").write_bytes(b"PDF")

            with (
                patch.dict(os.environ, {
                    "UNIPD_TEXMF_CACHE": "0", "TEXMFVAR": "native-var", "TEXMFCACHE": "native-cache",
                }),
                patch.object(build_module.shutil, "which", return_value="latexmk"),
                patch.object(build_module.subprocess, "run", side_effect=latexmk),
            ):
                build_module.compile_document(root, document, publish=False)
            self.assertFalse((root / ".build/texmf-cache").exists())

    def test_failed_incremental_compilation_is_retried_from_clean_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            document = self.create_document(root, "1/course")
            output = build_module.build_directory(root, document)
            invocations = 0

            def latexmk(command: list[str], **kwargs: object) -> None:
                nonlocal invocations
                invocations += 1
                if invocations == 2:
                    (output / "main.aux").write_bytes(b"broken")
                    raise subprocess.CalledProcessError(12, command)
                self.assertFalse((output / "main.aux").exists())
                (output / "main.pdf").write_bytes(b"PDF")
                (output / "main.aux").write_bytes(b"auxiliary")

            with (
                patch.object(build_module.shutil, "which", return_value="latexmk"),
                patch.object(build_module.subprocess, "run", side_effect=latexmk),
            ):
                build_module.compile_document(root, document, publish=False)
                with self.assertRaises(subprocess.CalledProcessError):
                    build_module.compile_document(root, document, publish=False)
                self.assertEqual((output / "main.aux").read_bytes(), b"broken")
                build_module.compile_document(root, document, publish=False)

    def test_unchanged_generated_readme_is_not_rewritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            build_module.update_readme(directory, "Contents")
            readme = directory / "README.md"
            os.utime(readme, ns=(1_000_000_000, 1_000_000_000))
            before = readme.stat().st_mtime_ns
            build_module.update_readme(directory, "Contents")
            self.assertEqual(readme.stat().st_mtime_ns, before)
            self.assertFalse((directory / ".README.md.tmp").exists())

    def test_symlinked_readme_paths_do_not_replace_external_content(self) -> None:
        for name in ("README.md", ".README.md.tmp"):
            with self.subTest(path=name), tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp) / "document"
                directory.mkdir()
                external = Path(tmp) / "keep.md"
                original = "# Keep\n<!-- GENERATED:START -->\nOld\n<!-- GENERATED:END -->\n"
                external.write_text(original, encoding="utf-8")
                try:
                    (directory / name).symlink_to(external)
                except OSError as error:
                    self.skipTest(f"Symbolic links unavailable: {error}")
                with self.assertRaisesRegex(ValueError, "symlink"):
                    build_module.update_readme(directory, "New contents")
                self.assertEqual(external.read_text(encoding="utf-8"), original)

    def test_symlinked_fixture_temporary_file_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repository"
            document = self.create_document(root, "latex/components/code/example")
            output = build_module.build_directory(root, document)
            external = Path(tmp) / "keep.pdf"
            external.write_bytes(b"keep")
            try:
                (document.parent / "main.pdf.tmp").symlink_to(external)
            except OSError as error:
                self.skipTest(f"Symbolic links unavailable: {error}")

            def latexmk(command: list[str], **kwargs: object) -> None:
                (output / "main.pdf").write_bytes(b"new fixture")

            with (
                patch.object(build_module.shutil, "which", return_value="latexmk"),
                patch.object(build_module.subprocess, "run", side_effect=latexmk),
                self.assertRaisesRegex(ValueError, "symlink"),
            ):
                build_module.compile_document(root, document)
            self.assertEqual(external.read_bytes(), b"keep")
            self.assertFalse((document.parent / "main.pdf").exists())

    def test_compilation_rejects_symlinked_output_ancestors_before_cleanup(self) -> None:
        for relative in (".build", ".build/2", ".build/2/course"):
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve() / "repo"
                document = self.create_document(root, "2/course")
                external = Path(tmp) / "external"
                external.mkdir()
                link = root / relative
                link.parent.mkdir(parents=True, exist_ok=True)
                try:
                    link.symlink_to(external, target_is_directory=True)
                except OSError as error:
                    self.skipTest(f"Symbolic links unavailable: {error}")
                output = root / ".build/2/course"
                output.mkdir(parents=True, exist_ok=True)
                sentinel = output / "keep.txt"
                sentinel.write_text("keep\n", encoding="utf-8")
                with (
                    patch.object(build_module.shutil, "which", return_value="latexmk"),
                    patch.object(build_module.subprocess, "run") as run,
                    self.assertRaisesRegex(ValueError, "symlink"),
                ):
                    build_module.compile_document(root, document)
                run.assert_not_called()
                self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep\n")

    def test_keep_going_collects_partial_build_failures(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            first = self.create_document(root, "1/first")
            second = self.create_document(root, "1/second")
            arguments = self.arguments(keep_going=True, rebuild=True)

            with patch.object(
                build_module,
                "process_document",
                side_effect=[OSError("broken output"), None],
            ) as process:
                failures = process_documents(root, [first, second], arguments)
                self.assertEqual(
                    [call.args[1] for call in process.call_args_list], [first, second]
                )
                self.assertTrue(all(call.kwargs["rebuild"] for call in process.call_args_list))

            self.assertEqual(len(failures), 1)
            self.assertEqual(failures[0][0], Path("1/first/main.tex"))
            self.assertIn("broken output", str(failures[0][1]))

            with (
                patch.object(
                    build_module, "process_document", side_effect=OSError("stop here")
                ) as process,
                self.assertRaisesRegex(OSError, "stop here"),
            ):
                process_documents(root, [first, second], self.arguments())
            self.assertEqual([call.args[1] for call in process.call_args_list], [first])

    def test_list_targets_uses_selection_without_compiling_or_cleaning_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            document = self.create_document(root, "2/continuità course")
            cached = root / ".build/keep.pdf"
            cached.parent.mkdir()
            cached.write_bytes(b"keep")
            changed = root / ".build/changed.nul"
            for paths, expected in (
                (b"2/continuit\xc3\xa0 course/section.tex\0", [document.relative_to(root).as_posix()]),
                (b"README.md\0", []),
            ):
                with self.subTest(paths=paths):
                    changed.write_bytes(paths)
                    buffer = io.BytesIO()
                    output = io.TextIOWrapper(buffer, encoding="ascii", write_through=True)
                    with (
                        patch.object(sys, "argv", [
                            "build.py", "--changed-file-list", str(changed),
                            "--list-targets", "--clean",
                        ]),
                        patch.object(build_module, "repository_root", return_value=root),
                        patch.object(build_module, "process_documents") as process,
                        patch.object(sys, "stdout", output),
                    ):
                        self.assertEqual(build_module.main(), 0)
                    self.assertEqual(json.loads(buffer.getvalue()), expected)
                    process.assert_not_called()
                    self.assertEqual(cached.read_bytes(), b"keep")

    def test_build_main_cleans_outputs_after_success(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            document = self.create_document(root, "1/course")
            build_directory = root / ".build"
            build_directory.mkdir()
            arguments = self.arguments(clean=True)
            with (
                patch.object(build_module, "parse_arguments", return_value=arguments),
                patch.object(build_module, "repository_root", return_value=root),
                patch.object(
                    build_module, "select_documents", return_value=[document]
                ),
                patch.object(
                    build_module, "process_documents", return_value=[]
                ),
            ):
                self.assertEqual(build_module.main(), 0)

            self.assertFalse(build_directory.exists())

    def test_build_main_reports_failures_and_empty_selection(self) -> None:
        arguments = self.arguments()
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            document = self.create_document(root, "1/course")
            with (
                patch.object(build_module, "parse_arguments", return_value=arguments),
                patch.object(build_module, "repository_root", return_value=root),
                patch.object(
                    build_module, "select_documents", return_value=[document]
                ),
                patch.object(
                    build_module,
                    "process_documents",
                    return_value=[(Path("1/course/main.tex"), OSError("failed"))],
                ),
                patch.object(build_module, "report_failures") as report,
            ):
                self.assertEqual(build_module.main(), 1)
                report.assert_called_once()

            with (
                patch.object(build_module, "parse_arguments", return_value=arguments),
                patch.object(build_module, "repository_root", return_value=root),
                patch.object(build_module, "select_documents", return_value=[]),
                self.assertRaisesRegex(RuntimeError, "No main.tex"),
            ):
                build_module.main()

    def test_changed_file_selection_can_be_a_valid_no_op(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            changed = root / "changed.txt"
            changed.write_bytes(b"README.md\0")
            arguments = self.arguments(
                targets=[], changed_file_list=str(changed)
            )

            self.assertIsNone(build_module.select_documents(root, arguments))

    @staticmethod
    def git(root: Path, *arguments: str) -> bytes:
        environment = os.environ.copy()
        environment.update({
            "GIT_AUTHOR_DATE": "2026-08-01T09:00:00Z",
            "GIT_COMMITTER_DATE": "2026-08-01T09:00:00Z",
        })
        return subprocess.run(
            ["git", *arguments], cwd=root, env=environment,
            check=True, capture_output=True,
        ).stdout

    def initialize_git(self, root: Path) -> None:
        self.git(root, "init", "--quiet")
        for key, value in {
            "user.name": "Test Author", "user.email": "test@example.com",
            "core.autocrlf": "false", "core.quotepath": "true",
            "diff.renames": "true", "commit.gpgsign": "false",
        }.items():
            self.git(root, "config", key, value)
        self.git(root, "add", ".")
        self.git(root, "commit", "--quiet", "-m", "Initial sources")

    def test_local_changes_select_staged_unstaged_untracked_and_deleted_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            documents = {
                name: self.create_document(root, f"1/{name}")
                for name in ("staged", "unstaged", "untracked", "deleted", "ignored")
            }
            (root / ".gitignore").write_text("*.cache\n", encoding="utf-8")
            removed = documents["deleted"].parent / "old.tex"
            removed.write_text("Old input.\n", encoding="utf-8")
            self.initialize_git(root)
            documents["staged"].write_text("Staged.\n", encoding="utf-8")
            self.git(root, "add", "1/staged/main.tex")
            documents["unstaged"].write_text("Unstaged.\n", encoding="utf-8")
            (documents["untracked"].parent / "continuità 1.tex").write_text(
                "New input.\n", encoding="utf-8",
            )
            removed.unlink()
            (documents["ignored"].parent / "ignored.cache").write_bytes(b"ignored")
            (root / "README.md").write_text("Unrelated.\n", encoding="utf-8")

            with (
                patch.object(sys, "argv", ["build.py", "--changed", "--rebuild"]),
                patch.object(build_module, "repository_root", return_value=root),
                patch.object(build_module, "process_document") as process,
            ):
                self.assertEqual(build_module.main(), 0)
            self.assertEqual(
                [call.args[1] for call in process.call_args_list],
                sorted(path for name, path in documents.items() if name != "ignored"),
            )
            self.assertTrue(all(call.kwargs["rebuild"] for call in process.call_args_list))

    def test_local_change_selection_handles_moves_shared_inputs_and_no_op(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            first = self.create_document(root, "1/first")
            second = self.create_document(root, "2/second")
            source = first.parent / "figure.tex"
            source.write_text("Diagram.\n", encoding="utf-8")
            self.initialize_git(root)
            arguments = self.arguments(targets=[], changed=True)
            self.assertIsNone(build_module.select_documents(root, arguments))
            (root / "README.md").write_text("Documentation only.\n", encoding="utf-8")
            self.assertIsNone(build_module.select_documents(root, arguments))
            source.rename(second.parent / source.name)
            self.assertEqual(
                build_module.select_documents(root, arguments), sorted([first, second])
            )
            self.git(root, "add", "-A")
            self.git(root, "commit", "--quiet", "-m", "Move input")
            shared = root / "latex/components/code/code.sty"
            shared.parent.mkdir(parents=True)
            shared.write_text("Shared package.\n", encoding="utf-8")
            self.assertEqual(
                build_module.select_documents(root, arguments), sorted([first, second])
            )

    def test_changed_selection_includes_both_courses_after_an_input_moves(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            first = self.create_document(root, "1/first")
            second = self.create_document(root, "1/second")
            source = first.parent / "figure.tex"
            source.write_text("A diagram.\n", encoding="utf-8", newline="\n")
            self.initialize_git(root)
            source.rename(second.parent / source.name)
            self.git(root, "add", "-A")
            self.git(root, "commit", "--quiet", "-m", "Move diagram")

            arguments = self.arguments(targets=[], changed_from="HEAD~1")
            self.assertEqual(
                build_module.select_documents(root, arguments), sorted([first, second])
            )
            changed = root / "changed-files.nul"
            changed.write_bytes(self.git(
                root, "diff", "--no-renames", "--name-only", "-z",
                "--diff-filter=ACMRDT", "HEAD~1", "HEAD", "--",
            ))
            arguments = self.arguments(targets=[], changed_file_list=changed.name)
            self.assertEqual(
                build_module.select_documents(root, arguments), sorted([first, second])
            )

    def test_file_type_changes_select_the_owning_document(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            document = self.create_document(root, "2/course")
            source = document.parent / "section.tex"
            source.write_text("Original input.\n", encoding="utf-8")
            (document.parent / "replacement.tex").write_text("Replacement.\n", encoding="utf-8")
            self.initialize_git(root)
            self.git(root, "config", "core.symlinks", "true")
            source.unlink()
            try:
                source.symlink_to("replacement.tex")
            except OSError as error:
                self.skipTest(f"Symbolic links unavailable: {error}")
            self.assertEqual(
                build_module.select_documents(root, self.arguments(targets=[], changed=True)),
                [document],
            )
            self.git(root, "add", "2/course/section.tex")
            self.git(root, "commit", "--quiet", "-m", "Change input file type")
            self.assertEqual(
                build_module.select_documents(root, self.arguments(targets=[], changed_from="HEAD~1")),
                [document],
            )

    def test_git_and_file_list_preserve_accented_and_spaced_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            document = self.create_document(root, "1/course")
            self.initialize_git(root)
            expected = [Path("1/course/continuità.tex"), Path("1/course/figure 1.tex")]
            for relative in expected:
                (root / relative).write_text("Content.\n", encoding="utf-8", newline="\n")
            self.git(root, "add", ".")
            self.git(root, "commit", "--quiet", "-m", "Add inputs")

            paths = build_module.changed_files(root, "HEAD~1", "HEAD")
            self.assertEqual(paths, expected)
            self.assertEqual(affected_documents(root, paths), [document])
            changed = root / "changed-files.nul"
            changed.write_bytes(self.git(
                root, "diff", "--no-renames", "--name-only", "-z",
                "--diff-filter=ACMRDT", "HEAD~1", "HEAD", "--",
            ))
            self.assertEqual(build_module.read_changed_files(root, changed.name), expected)

    def test_changed_file_list_preserves_newlines_inside_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            changed = root / "changed-files.nul"
            changed.write_bytes(b"1/course/line\nbreak.tex\0README.md\0")
            self.assertEqual(
                build_module.read_changed_files(root, changed.name),
                [Path("1/course/line\nbreak.tex"), Path("README.md")],
            )
            changed.write_bytes(b"")
            self.assertEqual(build_module.read_changed_files(root, changed.name), [])

    def test_changed_file_list_rejects_legacy_or_truncated_records(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            changed = root / "changed-files.nul"
            for content in (b"README.md\n", b"README.md\0unfinished"):
                with self.subTest(content=content):
                    changed.write_bytes(content)
                    with self.assertRaisesRegex(ValueError, "NUL"):
                        build_module.read_changed_files(root, changed.name)

    def test_reference_warning_failure_preserves_published_outputs(self) -> None:
        for target in ("1/course", "latex/components/code/example"):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                document = self.create_document(root, target)
                readme = document.parent / "README.md"
                readme.write_text("Original README\n", encoding="utf-8")
                fixture = document.parent / "main.pdf"
                fixture.write_bytes(b"original fixture")
                output = build_module.build_directory(root, document)

                def latexmk(
                    command: list[str], output: Path = output, **kwargs: object
                ) -> None:
                    (output / "main.pdf").write_bytes(b"unresolved reference")
                    (output / "main.toc").write_text("", encoding="utf-8")
                    # Model latexmk's default success versus strict failure
                    # when references remain unresolved after the final pass.
                    if "-Werror" in command:
                        raise subprocess.CalledProcessError(12, command)

                with (
                    patch.object(build_module.shutil, "which", return_value="latexmk"),
                    patch.object(build_module.subprocess, "run", side_effect=latexmk),
                    self.assertRaises(subprocess.CalledProcessError),
                ):
                    process_document(root, document, True, True, False)

                self.assertEqual(fixture.read_bytes(), b"original fixture")
                self.assertEqual(readme.read_text(encoding="utf-8"), "Original README\n")

    def test_successful_strict_build_keeps_course_pdf_in_build_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            document = self.create_document(root, "1/course")
            output = build_module.build_directory(root, document)

            def latexmk(command: list[str], **kwargs: object) -> None:
                self.assertIn("-Werror", command)
                (output / "main.pdf").write_bytes(b"resolved PDF")
                (output / "main.toc").write_text("", encoding="utf-8")

            with (
                patch.object(build_module.shutil, "which", return_value="latexmk"),
                patch.object(build_module.subprocess, "run", side_effect=latexmk),
            ):
                process_document(root, document, True, True, False)
                process_document(root, document, True, True, True)

            self.assertTrue((output / "main.pdf").is_file())
            self.assertFalse((document.parent / "main.pdf").exists())

    def test_example_build_publishes_fixture_but_generated_check_is_read_only(self) -> None:
        for target in ("latex/components/code/example", "latex/integration/english"):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                document = self.create_document(root, target)
                output = build_module.build_directory(root, document)
                payloads = iter((b"current fixture", b"changed fixture"))

                def latexmk(
                    command: list[str], output: Path = output,
                    payloads: Iterator[bytes] = payloads, **kwargs: object,
                ) -> None:
                    self.assertIn("-Werror", command)
                    (output / "main.pdf").write_bytes(next(payloads))
                    (output / "main.toc").write_text("", encoding="utf-8")

                with (
                    patch.object(build_module.shutil, "which", return_value="latexmk"),
                    patch.object(build_module.subprocess, "run", side_effect=latexmk),
                ):
                    process_document(root, document, True, True, False)
                    fixture = document.parent / "main.pdf"
                    self.assertEqual(fixture.read_bytes(), b"current fixture")
                    readme = document.parent / "README.md"
                    original_readme = readme.read_bytes() if readme.exists() else None

                    with self.assertRaisesRegex(RuntimeError, "Generated outputs do not match"):
                        process_document(root, document, True, True, True)

                self.assertEqual(fixture.read_bytes(), b"current fixture")
                self.assertEqual((output / "main.pdf").read_bytes(), b"changed fixture")
                self.assertEqual(
                    readme.read_bytes() if readme.exists() else None, original_readme
                )
                self.assertFalse((document.parent / "main.pdf.tmp").exists())

    def test_generated_readme_respects_last_preamble_tocdepth(self) -> None:
        levels = (
            ("part", -1), ("chapter", 0), ("section", 1),
            ("subsection", 2), ("subsubsection", 3),
        )
        for depth in (-1, 0, 1, 2, 3):
            with self.subTest(depth=depth), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                document = self.create_document(root, "1/course")
                document.write_text(
                    "\\documentclass[english]{unipd-notes}\n"
                    "\\setcounter{tocdepth}{3}\n"
                    f"\\setcounter{{tocdepth}}{{{depth}}}\n"
                    "% \\setcounter{tocdepth}{-2}\n"
                    "\\begin{document}\n\\setcounter{tocdepth}{-2}\n"
                    "\\end{document}\n",
                    encoding="utf-8",
                )
                output = build_module.build_directory(root, document)
                output.mkdir(parents=True)
                (output / "main.pdf").write_bytes(b"synthetic PDF")
                (output / "main.toc").write_text(
                    "".join(
                        f"\\contentsline {{{level}}}{{Title-{level}}}{{1}}{{{level}.1}}\n"
                        for level, _ in levels
                    ),
                    encoding="utf-8",
                )
                process_document(root, document, False, True, False)
                readme = (document.parent / "README.md").read_text(encoding="utf-8")
                for level, level_depth in levels:
                    self.assertEqual(f"- Title-{level} — p. 1" in readme, level_depth <= depth)

    def test_document_discovery_finds_courses_and_component_examples(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            course = self.create_document(root, "1/course")
            example = self.create_document(root, "latex/components/code/example")
            integration = self.create_document(root, "latex/integration/english")

            self.assertEqual(
                discover_documents(root), sorted([course, example, integration])
            )

    def test_explicit_document_must_remain_inside_repository(self) -> None:
        with (
            tempfile.TemporaryDirectory() as repository_directory,
            tempfile.TemporaryDirectory() as external_directory,
        ):
            root = Path(repository_directory)
            external = self.create_document(Path(external_directory), "document")

            with self.assertRaisesRegex(ValueError, "inside the repository"):
                resolve_document(root, str(external))

    def test_course_change_selects_only_that_course(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            selected = self.create_document(root, "1/selected")
            self.create_document(root, "2/unaffected")

            affected = affected_documents(root, [Path("1/selected/sections/topic.tex")])

            self.assertEqual(affected, [selected])

    def test_shared_changes_select_every_document(self) -> None:
        shared_paths = (
            Path("compose.yaml"),
            Path(".github/workflows/ci.yml"),
            Path(".github/workflows/publish-notes.yml"),
            Path("latex/tools/build.py"),
            Path("latex/tools/latex_source.py"),
            Path("latex/tools/repository_paths.py"),
            Path("latex/unipd-notes.cls"),
            Path("latex/components/code/code.sty"),
            Path("latex/fonts/Example/font.otf"),
        )
        for changed_path in shared_paths:
            with self.subTest(path=changed_path), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                course = self.create_document(root, "1/course")
                component = self.create_document(
                    root, "latex/components/code/example"
                )
                integration = self.create_document(root, "latex/integration/english")

                affected = affected_documents(root, [changed_path])

                self.assertEqual(
                    affected, sorted([course, component, integration])
                )

    def test_component_change_selects_only_its_example(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            component = self.create_document(root, "latex/components/code/example")
            self.create_document(root, "latex/components/lists/example")

            affected = affected_documents(
                root, [Path("latex/components/code/example/main.tex")]
            )

            self.assertEqual(affected, [component])

    def test_unrelated_change_selects_no_documents(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            self.create_document(root, "1/course")

            for name in ("README.md", "annotations/1/course/annotated.pdf"):
                with self.subTest(path=name):
                    self.assertEqual(affected_documents(root, [Path(name)]), [])

    def test_generated_readme_uses_document_language(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            document = Path(temporary_directory) / "main.tex"
            document.write_text(
                "\\documentclass[bibliography,english]{unipd-notes}\n",
                encoding="utf-8",
            )
            entries = [TocEntry("chapter", "Introduction", "1")]

            language = document_language(document)
            markdown = render_generated_markdown(entries, language)

            self.assertEqual(language, "english")
            self.assertIn("[Open the compiled PDF](main.pdf)", markdown)
            self.assertIn("## Table of contents", markdown)
            self.assertIn("Introduction — p. 1", markdown)

            italian = render_generated_markdown(entries, "italian")
            self.assertIn("[Apri il PDF compilato](main.pdf)", italian)
            self.assertIn("## Indice dei contenuti", italian)
            self.assertIn("Introduction — p. 1", italian)

            self.assertIn(
                "- No numbered entries.",
                render_generated_markdown([], "english"),
            )
            self.assertIn(
                "- Nessuna voce numerata.",
                render_generated_markdown([], "italian"),
            )

    def test_document_language_ignores_commented_class_declarations(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            document = Path(temporary_directory) / "main.tex"
            document.write_text(
                "% \\documentclass[english]{unipd-notes}\n"
                "\\documentclass[italian]{unipd-notes}\n",
                encoding="utf-8",
            )

            self.assertEqual(document_language(document), "italian")

    def test_toc_parser_handles_nested_formatting_and_ignores_unknown_levels(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            toc = Path(temporary_directory) / "main.toc"
            toc.write_text(
                "\\contentsline {chapter}{\\numberline {1}"
                "A \\textbf{formatted} \\& escaped title}{7}{chapter.1}%\n"
                "\\contentsline {paragraph}{Ignored}{8}{paragraph.1}%\n",
                encoding="utf-8",
            )

            self.assertEqual(
                parse_toc(toc),
                [TocEntry("chapter", "1 A formatted & escaped title", "7")],
            )

    def test_generated_file_comparison_detects_missing_and_stale_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            generated = root / "generated.pdf"
            committed = root / "committed.pdf"
            generated.write_bytes(b"current")

            missing_error = generated_file_error(generated, committed)
            self.assertIsNotNone(missing_error)
            assert missing_error is not None
            self.assertIn("missing", missing_error)
            committed.write_bytes(b"stale")
            stale_error = generated_file_error(generated, committed)
            self.assertIsNotNone(stale_error)
            assert stale_error is not None
            self.assertIn("stale", stale_error)
            committed.write_bytes(b"current")
            self.assertIsNone(generated_file_error(generated, committed))

    def test_integration_build_generates_localized_readme(self) -> None:
        cases = (
            ("english", "Open the compiled PDF", "Table of contents", "Introduction"),
            (
                "italian",
                "Apri il PDF compilato",
                "Indice dei contenuti",
                "Introduzione",
            ),
        )
        for language, pdf_label, contents_label, chapter in cases:
            with tempfile.TemporaryDirectory() as tmp, self.subTest(language=language):
                root = Path(tmp)
                document = self.create_document(root, f"latex/integration/{language}")
                document.write_text(
                    f"\\documentclass[{language}]{{unipd-notes}}\n",
                    encoding="utf-8",
                )
                (document.parent / "main.pdf").write_bytes(b"pdf")
                toc = root / f".build/latex/integration/{language}/main.toc"
                toc.parent.mkdir(parents=True)
                toc.write_text(
                    f"\\contentsline {{chapter}}"
                    f"{{\\numberline {{1}}{chapter}}}{{1}}{{chapter.1}}%\n",
                    encoding="utf-8",
                )

                process_document(
                    root,
                    document,
                    compile_enabled=False,
                    readme_enabled=True,
                    check_generated=False,
                )

                readme = (document.parent / "README.md").read_text(encoding="utf-8")
                self.assertIn(f"[{pdf_label}](main.pdf)", readme)
                self.assertIn(f"## {contents_label}", readme)
                self.assertIn(f"{chapter} — p. 1", readme)

    def test_no_compile_preserves_readme_when_toc_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            document = self.create_document(root, "1/course")
            built_pdf = root / ".build/1/course/main.pdf"
            built_pdf.parent.mkdir(parents=True)
            built_pdf.write_bytes(b"pdf")
            readme = document.parent / "README.md"
            original = (
                "# Course\n\n<!-- GENERATED:START -->\n"
                "Existing index\n<!-- GENERATED:END -->\n"
            )
            readme.write_text(original, encoding="utf-8")

            with self.assertRaisesRegex(FileNotFoundError, "Table of contents"):
                process_document(
                    root,
                    document,
                    compile_enabled=False,
                    readme_enabled=True,
                    check_generated=False,
                )

            self.assertEqual(readme.read_text(encoding="utf-8"), original)

    def test_course_readme_links_to_rolling_release_asset(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            document = self.create_document(root, "2/algorithms-and-data-structures")
            document.write_text(
                "\\documentclass[english]{unipd-notes}\n"
                "\\unipdsetup{\n"
                "  course-code = {IN0000225},\n"
                "  channel = {B}\n"
                "}\n"
                "\\begin{document}\n"
                "course-code = {SHOULDNOTMATCH}\n"
                "\\end{document}\n",
                encoding="utf-8",
            )
            built = root / ".build/2/algorithms-and-data-structures"
            built.mkdir(parents=True)
            (built / "main.pdf").write_bytes(b"pdf")
            (built / "main.toc").write_text(
                "\\contentsline {chapter}{Introduction}{1}{chapter.1}%\n",
                encoding="utf-8",
            )

            process_document(
                root,
                document,
                compile_enabled=False,
                readme_enabled=True,
                check_generated=False,
            )

            target = course_release_pdf_target(root, document)
            self.assertEqual(
                target,
                "https://github.com/simonesiega/unipd-computer-engineering/"
                "releases/download/notes-latest/"
                "2-algorithms-and-data-structures.pdf",
            )
            self.assertEqual(
                course_identifiers(document),
                {"course-code": "IN0000225", "channel": "B"},
            )
            readme = (document.parent / "README.md").read_text(encoding="utf-8")
            self.assertIn(f"]({target})", readme)
            self.assertIn("- **Course code:** IN0000225", readme)
            self.assertIn("- **Channel:** B", readme)
            self.assertFalse((document.parent / "main.pdf").exists())

    def test_integration_change_selects_its_document(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            integration = self.create_document(root, "latex/integration/english")

            affected = affected_documents(
                root, [Path("latex/integration/english/main.tex")]
            )

            self.assertEqual(affected, [integration])


if __name__ == "__main__":
    unittest.main()
