from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from tag_muse.cli import main
from tag_muse.snapshot import HEADER


def test_scan_command_placeholder(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    exit_code = main(["scan", str(tmp_path)])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "scan command placeholder" in captured.out


def test_suggest_command_placeholder(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    exit_code = main(["suggest", str(tmp_path)])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "suggest command placeholder" in captured.out


@pytest.fixture
def audit_source(tmp_path: Path) -> Path:
    cases = json.loads(
        (Path(__file__).parent / "data" / "snapshot_cases.json").read_text(encoding="utf-8")
    )
    record = cases["quintet"]
    record["tags"]["trkn"] = [[1, 1]]
    record["tags"]["\xa9alb"] = ["Brahms J: Clarinet Quintet - Mozgovenko, Borodin Quartet (1969)"]
    source = tmp_path / "audit.jsonl.gz"
    with gzip.open(source, "wt", encoding="utf-8") as stream:
        for value in (HEADER, record):
            stream.write(json.dumps(value) + "\n")
    return source


def test_audit_json_and_success_exit_code(
    audit_source: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["scan", "--source", str(audit_source), "--audit", "--json", "--details"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["albums_passed"] == 1
    assert payload["tracks"][0]["work"]["family"] == "clarinet_quintet"


def test_audit_python_config_is_loaded(
    audit_source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "rules.py"
    config.write_text(
        "from tag_muse.classical import Policy\npolicy = Policy(catalogues={})\n",
        encoding="utf-8",
    )
    assert (
        main(["scan", "--source", str(audit_source), "--audit", "--json", "--config", str(config)])
        == 1
    )
    payload = json.loads(capsys.readouterr().out)
    assert any(issue["code"] == "catalogue_config_missing" for issue in payload["diagnostics"])


def test_audit_text_summary(audit_source: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["scan", "--source", str(audit_source), "--audit", "--max-diagnostics", "0"]) == 0
    assert "Audited 1 tracks" in capsys.readouterr().out


def test_audit_text_summary_groups_composer_faults_by_album(
    audit_source: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One bad credit reads as one album line, not one line per track."""
    # A snapshot whose only track carries an illegal composer credit.
    cases = json.loads(
        (Path(__file__).parent / "data" / "snapshot_cases.json").read_text(encoding="utf-8")
    )
    record = cases["quintet"]
    record["tags"]["trkn"] = [[1, 1]]
    record["tags"]["\xa9alb"] = ["Reger: Clarinet Quintet - Mozgovenko, Borodin Quartet (1969)"]
    record["tags"]["\xa9nam"] = ["Reger: Clarinet Quintet, Op.146 - 1. Movement"]
    record["tags"]["\xa9wrt"] = ["Max Reger (1873 - 1916) "]
    source = audit_source.parent / "reger.jsonl.gz"
    with gzip.open(source, "wt", encoding="utf-8") as stream:
        for value in (HEADER, record):
            stream.write(json.dumps(value) + "\n")

    assert main(["scan", "--source", str(source), "--audit"]) == 1
    output = capsys.readouterr().out
    assert "1 albums have composer faults" in output
    assert "1 of 1 tracks: 'Max Reger (1873 - 1916) ' [invalid_person_name]" in output


@pytest.mark.parametrize("arguments", [["scan", "--audit"], ["scan", "--json"]])
def test_audit_rejects_missing_mode_or_source(arguments: list[str]) -> None:
    with pytest.raises(SystemExit, match="2"):
        main(arguments)
