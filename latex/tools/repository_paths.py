"""Validate repository-owned paths before filesystem reads, writes, or cleanup."""

from __future__ import annotations

import os
import stat
from pathlib import Path


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)
    )


def require_repository_path(root: Path, path: Path) -> None:
    """Check containment without normalizing away symlinks or NTFS junctions."""
    root = Path(os.path.abspath(root))
    path = path.absolute()
    try:
        relative = path.relative_to(root)
    except ValueError as error:
        raise ValueError(f"Path must be inside the repository: {path}") from error
    current = root
    for part in ("", *relative.parts):
        if part == "..":
            if current == root:
                raise ValueError(f"Path must be inside the repository: {path}")
            current = current.parent
        else:
            current /= part
        if _is_link(current):
            raise ValueError(f"Repository path must not contain a symlink or junction: {current}")


def require_repository_tree(root: Path, directory: Path) -> None:
    """Reject filesystem links in a managed directory and all cached files."""
    require_repository_path(root, directory)
    for path in directory.rglob("*"):
        if _is_link(path):
            raise ValueError(f"Repository path must not contain a symlink or junction: {path}")
