"""Test repository ignore rules and binary PDF tracking."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from git_test_case import GitTestCase


class GitignoreTests(GitTestCase):
    def test_local_context_and_only_generated_course_main_pdfs_are_ignored(self) -> None:
        repository_root = Path(__file__).resolve().parents[3]
        rules = (repository_root / ".gitignore").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / ".gitignore").write_text(rules, encoding="utf-8")
            subprocess.run(("git", "init", "--quiet"), cwd=root, check=True)
            paths = (
                "1/calculus/main.pdf",
                "2/algorithms/main.pdf",
                "3/networks/main.pdf",
                ".context/reference.md",
                "1/calculus/reference.pdf",
                "latex/components/code/example/main.pdf",
            )
            for relative in paths:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"reference" if path.suffix == ".md" else b"pdf")

            ignored = subprocess.run(
                ("git", "check-ignore", *paths),
                cwd=root,
                check=False,
                stdout=subprocess.PIPE,
                text=True,
            ).stdout.splitlines()

            self.assertEqual(ignored, list(paths[:4]))

    def test_annotation_pdfs_are_trackable_and_preserved_as_binary(self) -> None:
        repository_root = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in (".gitignore", ".gitattributes"):
                (root / name).write_bytes((repository_root / name).read_bytes())
            subprocess.run(("git", "init", "--quiet"), cwd=root, check=True)
            exports = (
                "annotations/1/calculus/annotated.pdf",
                "annotations/2/algorithms/Study copy.PDF",
                "annotations/3/networks/annotated.PdF",
            )
            content = b"%PDF-1.7\r\n\x00handwriting  \r\n%%EOF\r\n"
            for name in exports:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            result = subprocess.run(
                ("git", "check-ignore", *exports), cwd=root,
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            subprocess.run(("git", "add", "--", *exports), cwd=root, check=True)
            for name in exports:
                with self.subTest(path=name):
                    attributes = subprocess.check_output(
                        ("git", "check-attr", "-z", "diff", "merge", "text", "--", name),
                        cwd=root,
                    ).split(b"\0")
                    self.assertEqual(attributes[2:-1:3], [b"unset"] * 3)
                    self.assertEqual(
                        subprocess.check_output(("git", "show", f":{name}"), cwd=root),
                        content,
                    )


if __name__ == "__main__":
    unittest.main()
