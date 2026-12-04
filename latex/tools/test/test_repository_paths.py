"""Check the shared boundary used before repository-owned filesystem operations."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repository_paths import require_repository_path, require_repository_tree


class RepositoryPathTests(unittest.TestCase):
    def test_containment_checks_do_not_create_paths_or_touch_external_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repository"
            root.mkdir()
            external = Path(tmp) / "keep.txt"
            external.write_bytes(b"keep")
            for path in (root, root / "new/target.txt", root / "nested/../target.txt"):
                require_repository_path(root, path)
            for path in (external, root / "../keep.txt"):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "inside the repository"):
                    require_repository_path(root, path)
            self.assertEqual(list(root.iterdir()), [])
            self.assertEqual(external.read_bytes(), b"keep")

    def test_parent_segments_do_not_hide_a_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repository"
            root.mkdir()
            external = Path(tmp) / "external/nested"
            external.mkdir(parents=True)
            sentinel = external.parent / "keep.txt"
            sentinel.write_bytes(b"keep")
            try:
                (root / "linked").symlink_to(external, target_is_directory=True)
            except OSError as error:
                self.skipTest(f"Symbolic links unavailable: {error}")
            with self.assertRaisesRegex(ValueError, "symlink"):
                require_repository_path(root, root / "linked/../keep.txt")
            self.assertEqual(sentinel.read_bytes(), b"keep")

    @unittest.skipUnless(os.name == "nt", "NTFS junctions require Windows")
    def test_ntfs_junctions_are_rejected_in_paths_and_cached_trees(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repository"
            root.mkdir()
            external = Path(tmp) / "external"
            external.mkdir()
            sentinel = external / "keep.txt"
            sentinel.write_bytes(b"keep")
            link = root / ".build"
            try:
                subprocess.run(
                    [os.environ.get("COMSPEC", "cmd.exe"), "/c", "mklink", "/J", str(link), str(external)],
                    check=True, capture_output=True,
                )
            except (OSError, subprocess.CalledProcessError) as error:
                self.skipTest(f"NTFS junctions unavailable: {error}")
            with self.assertRaisesRegex(ValueError, "symlink|junction"):
                require_repository_path(root, link / "keep.txt")
            with self.assertRaisesRegex(ValueError, "symlink|junction"):
                require_repository_tree(root, root)
            self.assertEqual(sentinel.read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
