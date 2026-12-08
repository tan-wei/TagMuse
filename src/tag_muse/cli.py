from __future__ import annotations

import argparse
import json
import runpy
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    ProgressColumn,
    SpinnerColumn,
    Task,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
)
from rich.text import Text

from tag_muse.audit import TrackReport, audit_records, directory_album_key
from tag_muse.classical import Policy
from tag_muse.snapshot import export_tags, read_snapshot


class FileSpeedColumn(ProgressColumn):
    def render(self, task: Task) -> Text:
        return Text(f"{(task.speed or 0):,.1f} files/s")


def file_progress(console: Console) -> Progress:
    return Progress(
        SpinnerColumn(),
        TextColumn("{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TextColumn("{task.completed:.0f} files"),
        FileSpeedColumn(),
        TimeRemainingColumn(),
        console=console,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tag-muse",
        description="Audit and normalize music tag metadata.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan_parser = subparsers.add_parser(
        "scan",
        help="Scan a music library and inspect tag quality.",
    )
    scan_parser.add_argument(
        "library",
        nargs="?",
        default=".",
        help="Path to the music library.",
    )
    scan_parser.add_argument(
        "--source",
        type=Path,
        help="Read a previously exported TagMuse snapshot instead of a directory.",
    )
    scan_parser.add_argument(
        "--audit", action="store_true", help="Run Python track and album checks on --source."
    )
    scan_parser.add_argument(
        "--json",
        dest="json_report",
        action="store_true",
        help="Emit a machine-readable audit report.",
    )
    scan_parser.add_argument(
        "--details", action="store_true", help="Include parsed track results in the JSON report."
    )
    scan_parser.add_argument(
        "--config", type=Path, help="Execute a trusted Python file defining policy = Policy(...)."
    )
    scan_parser.add_argument(
        "--album-scope",
        choices=("directory", "disc-directories"),
        default="disc-directories",
        help="How snapshot paths determine album members.",
    )
    scan_parser.add_argument(
        "--max-diagnostics",
        type=int,
        default=20,
        help="Maximum diagnostic lines in a text audit report.",
    )

    export_parser = subparsers.add_parser(
        "export-tags", help="Export audio tags to a compressed, reusable snapshot."
    )
    export_parser.add_argument("library", type=Path, help="Music library directory.")
    export_parser.add_argument("output", type=Path, help="Destination .jsonl.gz file.")
    export_parser.add_argument("--force", action="store_true", help="Replace an existing snapshot.")

    suggest_parser = subparsers.add_parser(
        "suggest",
        help="Preview normalization suggestions for a music library.",
    )
    suggest_parser.add_argument(
        "library",
        nargs="?",
        default=".",
        help="Path to the music library.",
    )

    return parser


def _audit_source(args: argparse.Namespace, console: Console) -> int:
    policy = Policy()
    if args.config is not None:
        namespace = runpy.run_path(str(args.config))
        configured = namespace.get("policy")
        if not isinstance(configured, Policy):
            raise ValueError("Python configuration must define policy = Policy(...).")
        policy = configured

    def album_key(track: TrackReport) -> str:
        return directory_album_key(
            track.path, fold_disc_directories=args.album_scope == "disc-directories"
        )

    source = cast(Path, args.source)
    if args.json_report:
        report = audit_records(read_snapshot(source), policy=policy, album_key=album_key)
        print(json.dumps(report.to_dict(details=args.details), ensure_ascii=False))
    else:
        with file_progress(Console(stderr=True)) as progress:
            task = progress.add_task("Auditing snapshot", total=None)
            report = audit_records(
                read_snapshot(source),
                policy=policy,
                album_key=album_key,
                on_track=lambda: progress.advance(task),
            )
        counts = report.counts
        console.print(
            f"Audited {counts['tracks']} tracks ({counts['tracks_passed']} passed), "
            f"{counts['albums']} albums ({counts['albums_passed']} passed); "
            f"{counts['failed']} failures, {counts['blocked']} blocked checks",
            markup=False,
        )
        issues = sorted(report.diagnostics, key=lambda issue: issue.status == "blocked")
        for issue in issues[: args.max_diagnostics]:
            console.print(
                f"{issue.path}: {issue.check} [{issue.code}] {issue.message}", markup=False
            )
        if len(issues) > args.max_diagnostics:
            console.print(
                f"{len(issues) - args.max_diagnostics} more diagnostics; "
                "use --json for the complete report."
            )
        # The per-track diagnostics above print one line per fault, which buries
        # the album it belongs to when every track of a release shares a credit.
        # This repeats them grouped by album and counted, so one bad credit
        # across a whole disc reads as one line.
        with_faults = [
            (album, album.composers.value) for album in report.albums if album.composers.value
        ]
        if with_faults:
            console.print(f"{len(with_faults)} albums have composer faults:", markup=False)
            for album, faults in with_faults[: args.max_diagnostics]:
                console.print(f"  {album.key}", markup=False)
                for line in faults:
                    console.print(f"      {line}", markup=False)
            if len(with_faults) > args.max_diagnostics:
                console.print(
                    f"  {len(with_faults) - args.max_diagnostics} more albums; "
                    "use --json for the complete report."
                )
    return int(
        any(not track.info.passed for track in report.tracks)
        or any(not album.passed for album in report.albums)
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    console = Console()

    if args.command == "scan":
        if args.audit:
            if args.source is None:
                parser.error("--audit currently requires --source SNAPSHOT")
            if args.details and not args.json_report:
                parser.error("--details requires --json")
            if args.max_diagnostics < 0:
                parser.error("--max-diagnostics must be nonnegative")
            try:
                return _audit_source(args, console)
            except (OSError, ValueError, EOFError, StopIteration) as exc:
                parser.error(f"Cannot audit snapshot: {exc}")
        if args.json_report or args.details or args.config is not None:
            parser.error("--json, --details and --config require --audit")
        if args.source is not None:
            try:
                tracks = errors = 0
                with file_progress(console) as progress:
                    task = progress.add_task("Reading snapshot", total=None)
                    for record in read_snapshot(args.source):
                        if "error" in record:
                            errors += 1
                        else:
                            tracks += 1
                        progress.advance(task)
            except (OSError, ValueError, EOFError, StopIteration) as exc:
                parser.error(f"Cannot read snapshot: {exc}")
            console.print(f"Snapshot: {tracks} tracks, {errors} read errors")
            return 0
        print(f"scan command placeholder for {args.library}")
        return 0

    if args.command == "export-tags":
        try:
            with file_progress(console) as progress:
                task = progress.add_task("Counting files", total=None)
                counts = export_tags(
                    args.library,
                    args.output,
                    overwrite=args.force,
                    on_total=lambda total: progress.update(
                        task, total=total, description="Exporting"
                    ),
                    on_file=lambda: progress.advance(task),
                )
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        console.print(
            f"Exported {counts['tracks']} tracks to {args.output} "
            f"({counts['errors']} errors, {counts['unsupported']} unsupported files)"
        )
        return 0

    if args.command == "suggest":
        print(f"suggest command placeholder for {args.library}")
        return 0

    parser.error(f"unsupported command: {args.command}")
    return 2
