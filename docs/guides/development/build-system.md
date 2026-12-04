# Build System

[← Documentation](../README.md) · [Architecture](architecture.md) · [Building documents](../getting-started/building-documents.md) · [Validation, tests, and CI](tool-test-and-ci.md)

`latex/tools/build.py` is the repository's document build entry point. It discovers LaTeX documents, selects targets, compiles them into isolated output directories, updates generated README content, and verifies tracked generated fixtures.

`latex/tools/package_notes.py` packages complete course build outputs as release assets.

## Document discovery

The build system discovers independent `main.tex` entry points under:

```text
1/
2/
3/
latex/components/
latex/integration/
```

Each discovered `main.tex` is treated as one buildable document.

See [Review the output](../getting-started/building-documents.md#review-the-output) for output locations, course-PDF policy, and fixture replacement.

## Target selection

Exactly one selection mode is required:

| Mode | Selection |
|---|---|
| Explicit target | One or more document directories or `main.tex` files |
| `--all` | Every course, component example, and integration project |
| `--changed` | Documents affected by staged, unstaged, and non-ignored untracked changes relative to `HEAD` |
| `--changed-from REVISION` | Documents affected by changes from `REVISION` to `HEAD` |
| `--changed-file-list FILE` | Documents affected by NUL-terminated repository-relative paths listed in a file |

`--changed-to` may be used with `--changed-from` to change the end revision from its default of `HEAD`. Both revisions must be available locally. This selects from committed differences only; it does not discover staged, unstaged, or untracked edits. Compilation still reads the current working tree, not a checkout of the selected revision.

`--changed` compares local files with `HEAD`, not the last build. After committing, use an explicit target or a revision comparison. A clean working tree is a valid no-op. Git metadata must be readable; for linked worktrees outside the Docker mount, `make changed` collects paths on the host.

All changed-file modes preserve accented filenames, spaces, embedded newlines, and file-type changes. Moves are treated as a deletion plus an addition so both the original and receiving documents are selected. To prepare a file list outside the TeX container:

```bash
mkdir -p .build
git diff --no-renames --name-only -z --diff-filter=ACMRDT origin/main HEAD -- \
  > .build/changed-files.nul
```

This is a POSIX-shell example; use Git Bash on Windows to preserve binary output. Pass the file to `--changed-file-list .build/changed-files.nul`. Newline-delimited lists are rejected; an empty file is a valid no-op.

Add `--list-targets` to any selection command to print a JSON array of repository-relative `main.tex` paths without compiling, generating files, or cleaning outputs. CI uses this before starting the TeX container.

Changed-file selection is intentionally conservative:

| Changed area | Build impact |
|---|---|
| File inside one course | That course |
| File inside one component example | That example |
| File inside one integration example | That integration project |
| Shared class, `.sty` component package, `.otf`/`.ttf` font, `compose.yaml`, `build.py`, `latex_source.py`, `repository_paths.py`, `ci.yml`, or `publish-notes.yml` | Every document |
| Unrelated documentation or policy | No LaTeX document |

Complete archive publication uses `--all`; reduced selection is only an optimization for development and validation.

## Compilation

`latexmk` compiles each selected document with LuaLaTeX from its source directory into a mirrored `.build/` directory. Normal builds retain auxiliary files and the dependency database, so `latexmk` can skip unchanged targets and avoid unnecessary LaTeX or bibliography passes.

A successful build writes a compatibility fingerprint to `main.build-context`, derived from the build tools, `compose.yaml`, compiler and bundled-font file metadata, platform, command, and TeX-related environment. Missing or incompatible context triggers a fresh build. Failed or interrupted compilations retain their logs; the next attempt discards their document auxiliaries. Symlinks and NTFS junctions in output paths and cached files are rejected before cleanup or reuse.

The canonical container enables `UNIPD_TEXMF_CACHE=1`: `build.py` prepares a shared LuaLaTeX font cache under `.build/texmf-cache/<environment-key>/` and sets `TEXMFVAR` and `TEXMFCACHE` together. The key changes with the compiler, tools, configuration, or bundled-font metadata. Native builds retain their existing cache configuration unless explicitly opted in.

`--rebuild` and `--check-generated` discard the selected documents' auxiliary state, not the shared font cache. `--clean` removes all of `.build/`, including font caches. CI starts with an empty workspace and does not restore document or font caches from previous runs. Do not build the same target concurrently or clean `.build/` while another build is running.

This is not page-level caching: changing one `\input` can still require a complete document pass to update pagination, counters, references, and contents. Use `--rebuild` after native TeX changes not covered by the context or tracked inputs. Embedded generated inputs must overwrite their previous copies; for `filecontents`, use `[overwrite]` as in the [bibliography example](../../../latex/components/references/example/main.tex).

The effective compilation uses:

```text
latexmk
-lualatex
-Werror
-halt-on-error
-interaction=nonstopmode
-file-line-error
-outdir=<mirrored .build directory>
main.tex
```

`-Werror` makes latexmk fail when its final warning summary reports unresolved references or citations, multiply defined labels, or missing characters. Temporary first-pass reference warnings are allowed while latexmk reruns the document; other package warnings are not automatically fatal. A failed compilation does not replace tracked PDF fixtures or generated README content.

The environment adds `latex/` to `TEXINPUTS`, fixes the source-date environment, and uses UTC to reduce avoidable output differences.

Canonical builds use the pinned `texlive` service defined in `compose.yaml`.

After compilation, the generated PDF, table of contents, logs, and auxiliary files remain under:

```text
.build/<document>/
```

For course work, `.build/<year>/<course>/main.pdf` is the PDF to review locally.

## Generated README content

For courses and integration projects, `build.py` reads the compiled `main.toc` and generates a localized Markdown section between:

```html
<!-- GENERATED:START -->
<!-- GENERATED:END -->
```

Content outside those markers is preserved. If the complete README content is unchanged, its file and modification time are left untouched.

Course README sections link to the stable asset name in the rolling `notes-latest` release and include non-empty `course-code` and `channel` metadata. The link does not guarantee that the asset has been published or matches the local build. Integration projects link to their tracked local PDF. Component examples do not receive generated README content.

The README includes supported `.toc` entries, including unnumbered entries added with `\addcontentsline`. A literal preamble `\setcounter{tocdepth}{N}` filters entries to the requested depth; if several occur, the last is used.

Do not edit generated sections manually.

## Generated-state verification

`--check-generated` recompiles from scratch and compares README content and example PDFs byte for byte against the working-tree fixtures. It does not modify those fixtures or check whether a fixture is staged; repository and Git review handle tracking separately.

It checks:

- generated course and integration README sections;
- tracked component-example PDFs;
- tracked integration PDFs.

Course PDFs are deliberately excluded from tracked-PDF comparison because normal course output belongs only under `.build/`.

Repository validation separately rejects generated course PDFs that are forced into Git.

## Build options

| Option | Behavior |
|---|---|
| `--list-targets` | Print selected paths as JSON without compiling or modifying output |
| `--rebuild` | Discard auxiliary state for selected documents and compile from scratch |
| `--no-compile` | Reuse existing `.build/` PDF and `.toc` without checking freshness; examples may fall back to a source-adjacent PDF, and `.toc` may fall back to a source-adjacent file |
| `--no-readme` | Compile without updating generated README content |
| `--keep-going` | Continue through all selected documents and report failures afterward |
| `--clean` | Remove the repository-level `.build/` directory after success |
| `--check-generated` | Verify generated tracked state without replacing it |

`--check-generated` cannot be combined with `--no-compile` or `--no-readme`. `--rebuild` cannot be combined with `--no-compile`.

Without `--keep-going`, processing stops at the first failure.

## Release packaging

After a complete build, `latex/tools/package_notes.py` converts course PDFs into deterministic release assets under `.build/release/`. Invoke it with release metadata supplied by the publishing workflow:

```bash
python3 latex/tools/package_notes.py \
  --source-commit <40-character-sha> \
  --release-timestamp <iso-8601-timestamp-with-utc-offset> \
  --release-title "Latest compiled notes"
```

The source commit must be a full SHA. The release timestamp must include a UTC offset, for example `2026-08-04T12:00:00+00:00` or its equivalent `Z` form. Publishing uses the source commit timestamp so repeated packaging of the same source remains deterministic.

The packaging step:

- discovers direct course entry points under `1/`, `2/`, and `3/`;
- requires the matching compiled PDF under `.build/`;
- derives stable asset names such as `1-analisi-matematica-1.pdf`;
- rejects invalid paths, symlinked build inputs or staging paths, and naming collisions;
- copies the built PDF bytes without modifying them;
- reads canonical course metadata from `\unipdsetup`;
- creates a sorted manifest and release index;
- generates SHA-256 checksums;
- succeeds with an empty manifest and explanatory release index when the course archive is empty.

A discovered course with no matching compiled PDF, a missing or unreadable non-empty `course` name, or invalid release metadata causes packaging to fail. Full course-metadata validation is a separate earlier check.

Packaging clears `.build/release/` before assembling assets. It does not compile, verify PDF freshness, or prove that PDF bytes correspond to `--source-commit`; the publishing workflow ensures a clean checkout and complete build first.

The release staging directory contains:

```text
.build/release/
├── <year>-<course-slug>.pdf
├── manifest.json
├── SHA256SUMS.txt
└── RELEASE_NOTES.md
```

Packaging owns asset naming, metadata generation, checksums, and release staging. GitHub workflows publish these outputs but should not duplicate that logic.

For publication behavior, workflow permissions, CI artifacts, and rolling or snapshot releases, see [Validation, tests, and CI](tool-test-and-ci.md).

For local commands and normal student workflows, see [Building documents](../getting-started/building-documents.md) and [Docker builds](../getting-started/docker.md).
