# TagMuse

[![CI](https://github.com/tan-wei/TagMuse/actions/workflows/ci.yml/badge.svg)](https://github.com/tan-wei/TagMuse/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/tan-wei/TagMuse/branch/main/graph/badge.svg)](https://codecov.io/gh/tan-wei/TagMuse)

TagMuse is a local-first Python application for auditing and normalizing music tag metadata.

The project starts with two goals:

1. Scan a music library, read tag metadata, and surface missing fields, typos, and unmatched values.
2. Learn formatting patterns from the existing library and apply consistent suggestions to new files.

## Project Standards

- `uv` manages dependencies, environments, and lockfiles.
- `src/` layout keeps application code isolated from project tooling.
- `pytest`, `ruff`, and `mypy` enforce a clean baseline before feature work starts.

## Runtime Stack

- Python 3.12 (project version tracked in `.python-version` and `pyproject.toml`)

- `rich` provides rich terminal output and scan progress displays.
- `structlog` provides structured application logging.
- `mutagen` reads audio metadata across common tagging formats.
- `rapidfuzz` provides fuzzy matching for typo detection and candidate selection.
- `ftfy` repairs mojibake and other broken Unicode text.

## Python Rules

TagMuse uses ordinary Python functions rather than a standalone rule DSL.
[requirements.md](requirements.md) consolidates the current requirements, failure
semantics, open questions, and implementation roadmap. Earlier DSL samples and
discussion files are historical reference only.

The Python pipeline now maps native MP4/ID3 fields, parses classical titles,
catalogues and names, matches instrumentation to performer credits, checks complete
album membership and playback order, and derives expected album names from tracks.
Immutable results distinguish failures from blocked dependencies and preserve
successfully parsed values when a business check fails.

Policies are explicit local configuration, not a universal music knowledge base.
Unknown composer catalogue systems and ambiguous performer types are reported,
not guessed. No audio tags are modified.

## Getting Started

Install dependencies (requires `uv` and `just`):

```bash
just sync
```

Export tags and reuse the snapshot:

```bash
just export-tags /path/to/music-library /path/to/library-tags.jsonl.gz
just scan /path/to/library-tags.jsonl.gz
```

Run `just export-force LIBRARY OUTPUT` to replace a snapshot, `just help` for CLI
help, or `just` to list all tasks. The equivalent commands without `just` are
`uv run tag-muse export-tags LIBRARY OUTPUT` and
`uv run tag-muse scan --source OUTPUT`.

`export-tags` reads the library without modifying audio files. It streams a versioned,
gzip-compressed JSON Lines snapshot with relative paths, format-specific tag keys,
text values (including multiple values), and per-file read errors. Embedded artwork
and other binary tags are omitted; their tag keys are recorded instead. Files that
Mutagen does not recognize are skipped and counted. Existing snapshots are not
overwritten unless you pass `--force`. Snapshots may contain personal metadata and
are ignored by Git by default.

`scan --source` preserves the basic snapshot count mode. Enable track and album
auditing explicitly:

```bash
uv run tag-muse scan --source library-tags.jsonl.gz --audit
uv run tag-muse scan --source library-tags.jsonl.gz --audit --json --details
uv run tag-muse scan --source library-tags.jsonl.gz --audit --config local_rules.py
```

Text output limits diagnostics to 20 lines by default (`--max-diagnostics N`). JSON
contains all diagnostics, album expectations and check states; `--details` also
includes parsed track results. JSON output contains no progress display. Exit codes
are 0 for no failed/blocked track or album results, 1 for audit issues, and 2 for
invalid arguments, configuration values or snapshot input. Arbitrary bugs in user
Python functions are not converted into metadata failures.

Albums are grouped by snapshot path, never by the tag being verified. The default
`--album-scope disc-directories` folds `CD 1`/`Disc 1` subdirectories and directory
suffixes such as ` (CD 1)`; `--album-scope directory` keeps parent directories
separate. Choose a scope matching the library layout. A `--config` file must define
`policy = Policy(...)` from `tag_muse.classical`; it executes **trusted local Python
code**. See [requirements.md](requirements.md) for configuration examples and limits.

Direct directory scanning and `suggest` remain placeholders. Export a snapshot
first; version 1 can be audited without accessing the original audio files.
Both export and snapshot reading show processed files and files per second using
Rich. Export also shows a percentage and remaining time after counting files;
snapshot reading has no known total, so it shows an indeterminate progress bar.

Run quality checks:

```bash
just test                   # Unit tests; accepts paths, e.g. just test tests/test_snapshot.py
just lint                   # Ruff lint
just format-check           # Verify formatting without changing files
just typecheck              # mypy
just check                  # Run all four checks above
```

`just format` changes code formatting; `just coverage` generates a separate
coverage report. Commit messages are checked independently by the commit-msg hook
or `just commitlint-message`. Without `just`, use `uv sync --all-groups`,
`uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, and
`uv run mypy`.

Install both Python and npm dependencies and enable the commit-message hook:

```bash
just setup
just install-hooks
```

Commit subjects start with an uppercase letter. Use Conventional Commits syntax,
for example `feat(cli): Add snapshot summary` or, for a breaking change,
`feat(cli)!: Change snapshot format`. Test a message locally with
`just commitlint-message 'feat(cli): Add snapshot summary'`.

GitHub Actions checks new commits with commitlint, runs lint, format and type
checks on Linux, and runs the unit tests with coverage on Linux, Windows, and
macOS. `just coverage` runs the same coverage command locally and writes
`coverage.xml`; CI uploads a coverage XML artifact for each platform.
Dependabot checks `uv`, npm, and GitHub Actions dependencies weekly.
