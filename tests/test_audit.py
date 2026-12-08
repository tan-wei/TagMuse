from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any, cast

import pytest

from tag_muse.audit import audit_records, audit_track, directory_album_key
from tag_muse.classical import (
    ParseError,
    Person,
    Policy,
    Work,
    abbreviate_person,
    catalogue_note,
    composer_identity_conflict,
    extract_catalogues,
    movement_duplicate_fault,
    movement_fault,
    parse_composer,
    parse_group,
    parse_lifespan,
    parse_person,
    parse_title,
    parse_work,
    person_prefix,
)
from tag_muse.metadata import Field, map_metadata, parse_date, presence_errors


@pytest.fixture
def snapshot_cases() -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json.loads(
            (Path(__file__).parent / "data" / "snapshot_cases.json").read_text(encoding="utf-8")
        ),
    )


def test_mapping_preserves_missing_empty_and_invalid() -> None:
    metadata = map_metadata(
        {
            "path": "01.m4a",
            "format": "MP4",
            "tags": {"\xa9nam": [""], "\xa9wrt": ["One", "Two"], "disk": [[1, 2]]},
        }
    )
    assert metadata.title.state == "present" and metadata.title.value == ""
    assert metadata.composer.state == "invalid"
    assert metadata.album.state == "missing"
    assert metadata.disc_number.value == 1 and metadata.disc_total.value == 2


def test_mapping_explicit_artist_split_and_no_native_flattening() -> None:
    track: dict[str, object] = {
        "path": "01.m4a",
        "format": "MP4",
        "tags": {"\xa9ART": ["Ivan Mozgovenko, Borodin Quartet"]},
    }
    assert map_metadata(track).performers.value == ("Ivan Mozgovenko", "Borodin Quartet")
    track["tags"] = {"\xa9ART": ["One", "Two"]}
    assert map_metadata(track).performers.state == "invalid"
    track["tags"] = {"trkn": [[True, 2]]}
    assert map_metadata(track).track_number.state == "invalid"


def test_id3_mapping_and_totals() -> None:
    metadata = map_metadata(
        {
            "path": "01.mp3",
            "format": "MP3",
            "tags": {"TIT2": ["Title"], "TPE1": ["One, Two"], "TRCK": ["2/10"], "TPOS": ["1"]},
        }
    )
    assert metadata.title.value == "Title"
    assert metadata.performers.value == ("One", "Two")
    assert metadata.track_number.value == 2 and metadata.track_total.value == 10
    assert metadata.disc_number.value == 1 and metadata.disc_total.state == "missing"


@pytest.mark.parametrize(
    ("text", "precision"), [("2024", "year"), ("2024-02", "month"), ("2024-02-29", "day")]
)
def test_date_precision(text: str, precision: str) -> None:
    assert parse_date(text).precision == precision


@pytest.mark.parametrize("text", ["2023-02-29", "2024-13", "24", " 2024"])
def test_invalid_dates(text: str) -> None:
    with pytest.raises(ValueError):
        parse_date(text)


@pytest.mark.parametrize(
    "case", ["winterreise", "arrangement", "version", "quintet", "danzi", "excerpt"]
)
def test_real_snapshot_work_parsing(snapshot_cases: dict[str, Any], case: str) -> None:
    metadata = map_metadata(snapshot_cases[case])
    policy = Policy()
    assert metadata.title.value and metadata.composer.value
    composer = parse_person(metadata.composer.value, policy)
    title = parse_title(metadata.title.value, policy.catalogues[composer.identity])
    work = parse_work(title, composer, policy)
    assert work.catalogues and work.name
    if case == "winterreise":
        assert work.text_author == "Wilhelm M\u00fcller"
        assert work.label == "Winterreise" and work.catalogues == ("Op.89", "D.911")
    elif case == "arrangement":
        assert work.arrangement_source == "Harpsichord Concerto No.4 in A Major, BWV 1055"
        assert work.arranger == "Milan Munclinger" and work.catalogues == ("BWV 1055R",)
    elif case == "version":
        assert work.version == "second" and work.label == "Cantata No.82 (second version)"
    elif case == "quintet":
        assert work.family == "clarinet_quintet" and work.composer_prefix == "Brahms"
    elif case == "danzi":
        assert work.catalogues == ("Op.50 No.1", "P.276 No.1")
        assert work.source_note == "from 3 Quintets, Op.31; P.276"
    else:
        assert work.is_excerpt and title.movement_number == 2


def test_name_functions_and_particles() -> None:
    policy = Policy()
    bach = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    assert abbreviate_person(bach) == "Bach JS"
    assert person_prefix(bach, False) == "Bach"
    assert person_prefix(bach, True) == "J.S.Bach"
    assert parse_person("Herbert von Karajan", policy).family == "von Karajan"
    assert parse_person("Sir David Willcocks", policy).family == "Willcocks"
    assert (
        abbreviate_person(parse_person("Jakob Ludwig Felix Mendelssohn-Bartholdy", policy))
        == "Mendelssohn F"
    )


def test_a_work_issued_with_all_its_movements_on_one_track() -> None:
    """A short work on one track names every movement, and that is not a fault.

    The numbers climb by one, so the title describes one work heard through.
    Reading them as competing cuts rejected the track instead.
    """
    title = parse_title("Work - 1. One - 2. Two - 3. Three")
    assert title.work == "Work"
    assert [movement.number for movement in title.movements] == [1, 2, 3]
    assert [movement.title for movement in title.movements] == ["One", "Two", "Three"]
    # The flat fields mirror the first movement, so a reader that only wants
    # "the movement" keeps working unchanged.
    assert title.movement_number == 1 and title.movement_title == "One"


def test_movements_that_do_not_climb_are_still_reported() -> None:
    """Out-of-order numbers cannot describe one work, so they are a fault."""
    with pytest.raises(ParseError) as captured:
        parse_title("Work - 3. Presto - 2. Andante")
    assert captured.value.code == "ambiguous_movement"
    with pytest.raises(ParseError) as captured:
        parse_title("Work - 3. Grave - 3. Fandango")
    assert captured.value.code == "ambiguous_movement"


def test_a_track_holding_one_late_movement_is_accepted() -> None:
    """A track may hold part of a work, so the run need not start at one."""
    title = parse_title("Orchestral Suite No.2 in B Minor, BWV 1067 - 5a. Polonaise -")
    assert title.movement_number == 5
    assert title.movements[0].part == "a"
    assert title.movements[0].continues


def test_ambiguous_movement_does_not_fall_back() -> None:
    assert parse_title("Unstructured").movement_number is None
    unnumbered = parse_title("Concerto, BWV 1 - Adagio", ("BWV ",))
    assert unnumbered.movement_title == "Adagio" and unnumbered.movement_number is None


def test_group_nested_parentheses() -> None:
    assert parse_group("Stabat Mater (2 Choirs (SATB and SATB))") == (
        "Stabat Mater",
        "2 Choirs (SATB and SATB)",
    )
    with pytest.raises(ParseError):
        parse_group("String Quartet")


@pytest.mark.parametrize(
    "case", ["winterreise", "arrangement", "version", "quintet", "danzi", "excerpt"]
)
def test_real_track_pipeline(snapshot_cases: dict[str, Any], case: str) -> None:
    report = audit_track(snapshot_cases[case])
    assert report.info.passed, report.diagnostics
    assert report.info.value is not None
    if case == "quintet":
        assert report.performers.value is not None
        assert report.performers.value.kinds == ("person", "ensemble")


def test_business_failure_keeps_parsed_value_and_blocks_track(
    snapshot_cases: dict[str, Any],
) -> None:
    record = snapshot_cases["quintet"]
    record["tags"]["\xa9nam"][0] = record["tags"]["\xa9nam"][0].replace(" - 1. ", " - 0. ")
    report = audit_track(record)
    assert report.work.value is not None and report.work.value.title.movement_number == 0
    assert report.work.status == "failed" and report.info.status == "blocked"
    assert report.performers.passed


def test_unknown_catalogue_configuration_is_not_a_fallback(snapshot_cases: dict[str, Any]) -> None:
    record = snapshot_cases["winterreise"]
    # A well-formed composer identity that no catalogue table mentions: the
    # lifespan parses, so the failure is specifically the missing configuration.
    record["tags"]["\xa9wrt"] = ["Unknown Composer (1900 - 1990)"]
    report = audit_track(record)
    assert report.composer.passed and report.title.passed and report.performers.passed
    assert report.work.diagnostics[0].code == "catalogue_config_missing"


def test_composer_without_lifespan_is_reported(snapshot_cases: dict[str, Any]) -> None:
    """A composer value with no lifespan cannot identify anyone, so it is reported."""
    record = snapshot_cases["winterreise"]
    record["tags"]["\xa9wrt"] = ["Unknown Composer"]
    report = audit_track(record)
    assert report.composer.diagnostics[0].code == "missing_lifespan"
    assert report.work.status == "blocked"


def test_read_error_and_missing_required_field_are_reported(snapshot_cases: dict[str, Any]) -> None:
    report = audit_track({"path": "broken.m4a", "error": "OSError: unreadable"})
    assert report.field_diagnostics[0].code == "read_error"
    record = snapshot_cases["winterreise"]
    del record["tags"]["\xa9alb"]
    report = audit_track(record)
    assert report.work.passed and report.info.status == "blocked"
    assert any(issue.code == "field_missing" for issue in report.field_diagnostics)


def album_records(snapshot_cases: dict[str, Any], count: int = 4) -> list[dict[str, Any]]:
    import copy

    records = []
    for number in range(1, count + 1):
        record: dict[str, Any] = copy.deepcopy(snapshot_cases["quintet"])
        record["path"] = f"album/{number:02}.m4a"
        record["tags"]["trkn"] = [[number, count]]
        record["tags"]["\xa9nam"] = [
            f"Brahms: Clarinet Quintet in B Minor, Op.115 - {number}. Movement"
        ]
        record["tags"]["\xa9alb"] = [
            "Brahms J: Clarinet Quintet - Mozgovenko, Borodin Quartet (1969)"
        ]
        records.append(record)
    return records


def test_complete_album_is_computed_from_tracks(snapshot_cases: dict[str, Any]) -> None:
    report = audit_records(album_records(snapshot_cases))
    assert report.albums[0].passed, report.to_dict()
    assert report.albums[0].program.value == "Brahms J: Clarinet Quintet"
    assert report.counts["albums_passed"] == 1


def test_album_failure_does_not_destroy_expected_name(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases)
    records[0]["tags"]["\xa9alb"] = ["Wrong album"]
    album = audit_records(records).albums[0]
    assert album.name.status == "failed" and album.name.value is not None
    assert album.name.value[0].startswith("Brahms J: Clarinet Quintet")
    assert album.continuity.passed


def test_failed_member_blocks_whole_album_without_filtering(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases)
    del records[0]["tags"]["\xa9alb"]
    album = audit_records(records).albums[0]
    assert len(album.members) == 4
    assert album.inputs.status == album.program.status == album.name.status == "blocked"


@pytest.mark.parametrize("numbers", [(1, 3), (1, 1), (2, 1), (2, 3)])
def test_movement_continuity_controls(
    snapshot_cases: dict[str, Any], numbers: tuple[int, int]
) -> None:
    records = album_records(snapshot_cases, 2)
    for record, number in zip(records, numbers, strict=True):
        record["tags"]["\xa9nam"] = [
            f"Brahms: Clarinet Quintet in B Minor, Op.115 - {number}. Movement"
        ]
    album = audit_records(records).albums[0]
    assert album.continuity.status == "failed"
    assert album.name.passed


def test_dynamic_work_count_uses_generic_family_policy(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases, 7)
    for number, record in enumerate(records, 1):
        record["tags"]["\xa9nam"] = [
            f"Brahms: Clarinet Quintet in B Minor, Op.{100 + number} - 1. Allegro"
        ]
        record["tags"]["\xa9alb"] = [
            "Brahms J: 7 Clarinet Quintets - Mozgovenko, Borodin Quartet (1969)"
        ]
    album = audit_records(records).albums[0]
    assert album.program.value == "Brahms J: 7 Clarinet Quintets"
    assert album.passed


def test_performer_surname_disambiguation_and_typo_preservation(
    snapshot_cases: dict[str, Any],
) -> None:
    records = album_records(snapshot_cases, 1)
    tags = records[0]["tags"]
    tags["\xa9grp"] = ["Clarinet Quintet (Piano and Piano)"]
    tags["\xa9ART"] = ["Artur Schnabel, Karl Ulrich Schnabel"]
    album = audit_records(records).albums[0]
    assert album.name.value is not None and "A.Schnabel, K.U.Schnabel" in album.name.value[0]
    tags["\xa9ART"] = ["Artur Schnabel, Karl Ulrich Schanbel"]
    album = audit_records(records).albums[0]
    assert album.name.value is not None and " - Schnabel, Schanbel " in album.name.value[0]
    tags["\xa9ART"] = ["Artur Schnabel, Anton Schnabel"]
    album = audit_records(records).albums[0]
    assert album.name.diagnostics[0].code == "performer_name_collision"


def test_disc_grouping_is_explicit_and_does_not_use_album_tag() -> None:
    assert directory_album_key("recording (CD 1)/01.m4a") == "recording"
    assert directory_album_key("recording/CD 2/01.m4a") == "recording"
    assert (
        directory_album_key("recording/CD 2/01.m4a", fold_disc_directories=False)
        == "recording/CD 2"
    )


def test_json_report_is_serializable(snapshot_cases: dict[str, Any]) -> None:
    report = audit_records(album_records(snapshot_cases))
    payload = json.loads(json.dumps(report.to_dict(details=True)))
    assert payload["summary"]["tracks_passed"] == 4
    assert len(payload["tracks"]) == 4


def real_album(snapshot_cases: dict[str, Any], name: str) -> list[dict[str, Any]]:
    import copy

    albums = json.loads(
        (Path(__file__).parent / "data" / "album_tracks.json").read_text(encoding="utf-8")
    )
    dataset = albums[name]
    records = []
    for row in dataset["tracks"]:
        record: dict[str, Any] = copy.deepcopy(snapshot_cases[dataset["base"]])
        record["path"] = str(PurePosixPath(record["path"]).parent / f"{row['track'][0]:02}.m4a")
        record["tags"]["trkn"] = [row["track"]]
        for field, key in (
            ("title", "\xa9nam"),
            ("composer", "\xa9wrt"),
            ("grouping", "\xa9grp"),
            ("performers", "\xa9ART"),
        ):
            if field in row:
                record["tags"][key] = [row[field]]
        records.append(record)
    return records


def test_real_eight_track_mixed_album_passes(snapshot_cases: dict[str, Any]) -> None:
    report = audit_records(real_album(snapshot_cases, "mixed"))
    assert len(report.tracks) == 8 and report.albums[0].passed
    assert (
        report.albums[0].program.value
        == "Brahms J: Clarinet Quintet; Mozart WA: String Quartet No.15"
    )


def test_real_winterreise_album_passes_with_declared_abbreviation(
    snapshot_cases: dict[str, Any],
) -> None:
    report = audit_records(real_album(snapshot_cases, "winterreise"))
    assert report.counts["tracks_passed"] == 24
    album = report.albums[0]
    assert album.positions.passed and album.continuity.passed
    assert album.program.value == "Schubert F: Winterreise"
    assert album.passed


def test_real_combined_movement_title_names_every_movement() -> None:
    """The real titles that were 'ambiguous' are works held on one track.

    They were parked in this fixture as unresolved. The numbers climb by one, so
    they are the multi-movement form and are now read as such rather than
    rejected, which is what the fixture was recording.
    """
    albums = json.loads(
        (Path(__file__).parent / "data" / "album_tracks.json").read_text(encoding="utf-8")
    )
    for title in albums["multi_movement_titles"]:
        parsed = parse_title(title)
        assert len(parsed.movements) >= 2, title
        numbers = [movement.number for movement in parsed.movements]
        assert None not in numbers, title
        first = numbers[0]
        assert first is not None
        assert numbers == list(range(first, first + len(numbers))), title


def test_required_optional_deny_and_nonempty_are_distinct() -> None:
    missing: Field[str] = Field("missing", None, "tag")
    invalid: Field[str] = Field("invalid", None, "tag")
    empty = Field("present", "", "tag")
    assert presence_errors(missing) == ("field_missing",)
    assert presence_errors(missing, presence="optional") == ()
    assert presence_errors(invalid, presence="optional") == ("field_invalid",)
    assert presence_errors(invalid, presence="deny") == ("field_denied",)
    assert presence_errors(missing, presence="deny") == ()
    assert presence_errors(empty) == ()
    assert presence_errors(empty, nonempty=True) == ("field_empty",)
    assert presence_errors(Field("present", 0, "tag"), nonempty=True) == ()


def test_real_approximate_lifespan_is_not_part_of_person_name() -> None:
    person = parse_person("Giovanni Pierluigi da Palestrina (ca.1525 - 1594)", Policy())
    assert person.family == "da Palestrina" and person.given_names == ("Giovanni", "Pierluigi")


def test_multi_disc_suffix_and_positions(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases, 2)
    for disc, record in enumerate(records, 1):
        record["path"] = f"album (CD {disc})/01.m4a"
        record["tags"]["trkn"] = [[1, 1]]
        record["tags"]["disk"] = [[disc, 2]]
        record["tags"]["\xa9alb"][0] += f" (CD {disc})"
    album = audit_records(records).albums[0]
    assert len(album.members) == 2 and album.passed
    records[1]["tags"]["disk"] = [[3, 2]]
    report = audit_records(records)
    assert any(issue.code == "disc_out_of_range" for issue in report.diagnostics)


def test_excerpts_relax_start_but_not_duplicates(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases, 2)
    for number, record in enumerate(records, 2):
        record["tags"]["\xa9nam"] = [
            f"Brahms: Clarinet Quintet in B Minor [excerpts], Op.115 - {number}. Movement"
        ]
    assert audit_records(records).albums[0].continuity.passed
    records[1]["tags"]["\xa9nam"] = records[0]["tags"]["\xa9nam"][:]
    assert audit_records(records).albums[0].continuity.diagnostics[0].code == "duplicate_movement"


def test_same_surname_composers_use_album_context(snapshot_cases: dict[str, Any]) -> None:
    from dataclasses import replace

    records = album_records(snapshot_cases, 2)
    composers = ("Johann Sebastian Bach (1685 - 1750)", "Johann Christian Bach (1735 - 1782)")
    policy = replace(Policy(), catalogues={composers[0]: ("BWV ",), composers[1]: ("Op.",)})
    for record, composer, prefix, catalogue in zip(
        records, composers, ("J.S.Bach", "J.C.Bach"), ("BWV 1", "Op.1"), strict=True
    ):
        record["tags"]["\xa9wrt"] = [composer]
        record["tags"]["\xa9nam"] = [f"{prefix}: Clarinet Quintet, {catalogue} - 1. Allegro"]
    assert audit_records(records, policy=policy).albums[0].prefixes.passed
    records[0]["tags"]["\xa9nam"][0] = records[0]["tags"]["\xa9nam"][0].replace(
        "J.S.Bach:", "Bach:"
    )
    assert (
        audit_records(records, policy=policy).albums[0].prefixes.diagnostics[0].code
        == "composer_prefix_context"
    )


def test_various_composers_policy_is_dynamic(snapshot_cases: dict[str, Any]) -> None:
    from dataclasses import replace

    records = album_records(snapshot_cases, 4)
    catalogues = {}
    for number, record in enumerate(records, 1):
        composer = f"Given Family{number} (1900 - 199{number})"
        catalogues[composer] = ("Op.",)
        record["tags"]["\xa9wrt"] = [composer]
        record["tags"]["\xa9nam"] = [f"Family{number}: Clarinet Quintet, Op.{number} - 1. Allegro"]
    policy = replace(Policy(), catalogues=catalogues, max_listed_works=2)
    assert (
        audit_records(records, policy=policy).albums[0].program.value
        == "Various Artists: 4 Clarinet Quintets"
    )


def test_composer_abbreviation_can_be_a_user_function(snapshot_cases: dict[str, Any]) -> None:
    from dataclasses import replace

    # The album names a single composer, so the configuration is scoped to that
    # one: a family-name abbreviation cannot tell two configured composers of the
    # same family apart, and the policy refuses to hold such a pair.
    policy = replace(
        Policy(),
        catalogues={"Johannes Brahms (1833 - 1897)": ("Op.",)},
        composer_abbreviations={},
        abbreviate_composer=lambda person: person.family,
    )
    album = audit_records(album_records(snapshot_cases), policy=policy).albums[0]
    assert album.program.value == "Brahms: Clarinet Quintet"


def test_declared_composer_abbreviation_wins_over_algorithm() -> None:
    """A declared abbreviation is used for that exact identity only."""
    from dataclasses import replace

    policy = Policy()
    schubert = parse_person("Franz Peter Schubert (1797 - 1828)", policy)
    # Algorithm alone would produce "Schubert FP".
    assert abbreviate_person(schubert) == "Schubert FP"
    assert policy.composer_label(schubert) == "Schubert F"
    # Another composer with the same surname keeps the algorithmic form.
    other = parse_person("Franz Schubert (1900 - 1950)", policy)
    assert policy.composer_label(other) == "Schubert F"
    # Removing the table restores the algorithm. Both tables are cleared: with
    # the catalogue list in place the two configured Bachs would derive the same
    # label, which the policy rejects rather than silently conflating.
    bare = replace(Policy(), composer_abbreviations={}, catalogues={})
    assert bare.composer_label(schubert) == "Schubert FP"
    assert bare.composer_label(other) == "Schubert F"


def test_hyphenated_given_name_yields_two_initials() -> None:
    policy = Policy()
    berlioz = parse_person("Louis-Hector Berlioz (1803 - 1869)", policy)
    assert abbreviate_person(berlioz) == "Berlioz LH"
    assert person_prefix(berlioz, True) == "L.H.Berlioz"
    assert policy.composer_label(berlioz) == "Berlioz H"


def test_real_combined_annotations_preserve_each_component() -> None:
    policy = Policy()
    composer = parse_person("Franz Peter Schubert (1797 - 1828)", policy)
    title = parse_title(
        "Winterreise (librettist: Wilhelm Müller) "
        "(arranged for Tenor and String Quartet by Jens Josef), "
        "Op.89; D.911 - 1. Gute Nacht 'Fremd bin ich eingezogen'"
    )
    work = parse_work(title, composer, policy)
    assert work.name == "Winterreise" and work.text_author == "Wilhelm Müller"
    assert work.arrangement_target == "Tenor and String Quartet"
    assert work.arranger == "Jens Josef" and work.arrangement_source is None
    assert work.label == "Winterreise (arranged for Tenor and String Quartet by Jens Josef)"


def test_duplicate_annotations_do_not_overwrite_values() -> None:
    policy = Policy()
    composer = parse_person("Franz Peter Schubert (1797 - 1828)", policy)
    with pytest.raises(ParseError) as captured:
        parse_work(
            parse_title("Work (librettist: One) (librettist: Two), D.1 - 1. Allegro"),
            composer,
            policy,
        )
    assert captured.value.code == "duplicate_annotation"


def test_transcribed_for_by() -> None:
    policy = Policy()
    composer = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    work = parse_work(
        parse_title(
            "Cello Suite No.6 (transcribed for Guitar by József Eötvös), BWV 1012 - 1. Prélude"
        ),
        composer,
        policy,
    )
    assert work.arranger == "József Eötvös"
    assert work.arrangement_target == "Guitar"
    assert work.arrangement_source is None
    assert work.label == "Cello Suite No.6 (transcribed for Guitar by József Eötvös)"


def test_transcribed_from_by() -> None:
    policy = Policy()
    composer = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    work = parse_work(
        parse_title(
            "Partita for Solo Guitar No.2 "
            "(transcribed from Partita for Solo Violin No.2 in D Minor, BWV 1004 by Pepe Romero), "
            "BWV 1004 - 1. Allemanda"
        ),
        composer,
        policy,
    )
    assert work.arranger == "Pepe Romero"
    assert work.arrangement_target is None
    assert work.arrangement_source == ("Partita for Solo Violin No.2 in D Minor, BWV 1004")
    assert "transcribed" in work.label


def test_transcribed_for_from_by() -> None:
    policy = Policy()
    composer = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    work = parse_work(
        parse_title(
            "Trio in D Minor "
            "(transcribed for Violin, Cello and Piano "
            "from Clarinet, Bassoon and Piano by Johann Hrimaldy), "
            "BWV Anh.III 999 - 1. Allegro moderato"
        ),
        composer,
        policy,
    )
    assert work.arranger == "Johann Hrimaldy"
    assert work.arrangement_target == "Violin, Cello and Piano"
    assert work.arrangement_source == "Clarinet, Bassoon and Piano"
    assert "transcribed" in work.label


def test_transcribed_by_only() -> None:
    policy = Policy()
    composer = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    work = parse_work(
        parse_title("Sonata (transcribed by Robert Hill), BWV 964 - 1. Adagio"),
        composer,
        policy,
    )
    assert work.arranger == "Robert Hill"
    assert work.arrangement_target is None
    assert work.arrangement_source is None
    assert work.label == "Sonata (transcribed by Robert Hill)"


def test_transcripted_typo_is_rejected() -> None:
    policy = Policy()
    composer = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    title = parse_title(
        "Cello Suite No.6 "
        "(transcripted from Cello Suite No.6 in D Major, BWV 1012 by Lillian Fuchs), "
        "BWV 1012 - 1. Prélude"
    )
    # 'transcripted' is a typo; annotation should be unmatched, not silently accepted
    work = parse_work(title, composer, policy)
    assert work.arranger is None
    assert work.arrangement_source is None


# ---------------------------------------------------------------------------
# Annotation rule tests: one per rule, using real-data examples
# ---------------------------------------------------------------------------


def test_annotation_completed_by() -> None:
    """'completed by X' — e.g. Schubert fragment completed by Britten."""
    policy = Policy()
    composer = parse_person("Franz Peter Schubert (1797 - 1828)", policy)
    work = parse_work(
        parse_title("Work (completed by Benjamin Britten), D.564 - 1. Allegro"),
        composer,
        policy,
    )
    assert work.completed_by == "Benjamin Britten"
    assert work.label == "Work (completed by Benjamin Britten)"


def test_annotation_arranged_for_by() -> None:
    """'arranged for Violin and Piano by Robert Schumann' — arranger + target."""
    policy = Policy()
    composer = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    work = parse_work(
        parse_title(
            "Sonata No.1 in G Minor "
            "(arranged for Violin and Piano by Robert Schumann), "
            "BWV 1001 - 1. Adagio"
        ),
        composer,
        policy,
    )
    assert work.arranger == "Robert Schumann"
    assert work.arrangement_target == "Violin and Piano"
    assert work.arrangement_mode == "for"
    assert work.label == "Sonata No.1 (arranged for Violin and Piano by Robert Schumann)"


def test_annotation_arranged_from_no_arranger() -> None:
    """'arranged from BWV 1003' — source without explicit arranger."""
    policy = Policy()
    composer = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    work = parse_work(
        parse_title("Sonata in D Minor (arranged from BWV 1003), BWV 964 - 1. Adagio"),
        composer,
        policy,
    )
    assert work.arranger is None
    assert work.arrangement_source == "BWV 1003"
    assert work.arrangement_mode == "from"
    assert work.label == "Sonata (arranged from BWV 1003)"


def test_annotation_arrangement_of() -> None:
    """'arrangement of X' — composer's own adaptation, no separate arranger.

    Real example: C.P.E. Bach's Flute Concerto is an arrangement of his own
    Harpsichord Concerto.  The instrumentation already tells you the new form,
    and the annotation records the source work.
    """
    policy = Policy()
    composer = parse_person("Carl Philipp Emanuel Bach (1714 - 1788)", policy)
    work = parse_work(
        parse_title(
            "Flute Concerto in A Minor "
            "(arrangement of Harpsichord Concerto in A Minor, Wq.26; H.430), "
            "Wq.166; H.431 - 1. Allegro"
        ),
        composer,
        policy,
    )
    assert work.arranger is None
    assert work.arrangement_source == "Harpsichord Concerto in A Minor, Wq.26; H.430"
    assert work.label == (
        "Flute Concerto (arrangement of Harpsichord Concerto in A Minor, Wq.26; H.430)"
    )


def test_annotation_arranged_by_only() -> None:
    """'arranged by X' — arranger known, no source/mode listed.

    Real example: Beethoven's Piano Concerto No.0 arranged by Willy Hess.
    The concerto didn't exist in performable form until Hess completed it.
    """
    policy = Policy()
    composer = parse_person("Ludwig van Beethoven (1770 - 1827)", policy)
    work = parse_work(
        parse_title(
            "Piano Concerto No.0 in E-flat Major (arranged by Willy Hess), WoO 4 - 1. Allegro"
        ),
        composer,
        policy,
    )
    assert work.arranger == "Willy Hess"
    assert work.arrangement_source is None
    assert work.arrangement_mode is None
    assert work.label == "Piano Concerto No.0 (arranged by Willy Hess)"


def test_annotation_numbered_source() -> None:
    """'No.15 from The Great Eighteen' — numbered source annotation."""
    policy = Policy()
    composer = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    work = parse_work(
        parse_title(
            "Chorale Prelude 'Jesus Christus, unser Heiland' "
            "(No.15 from The Great Eighteen), "
            "BWV 665 - 1. Allegro"
        ),
        composer,
        policy,
    )
    assert work.source_note == "No.15 from The Great Eighteen"
    assert work.label == "Chorale Prelude"


def test_annotation_from_source() -> None:
    """'from HWV 62' — unnumbered source annotation."""
    policy = Policy()
    composer = parse_person("George Frideric Handel (1685 - 1759)", policy)
    work = parse_work(
        parse_title("Occasional Suite in D Major (from HWV 62), HWV 62 - 1. Ouverture"),
        composer,
        policy,
    )
    assert work.source_note == "from HWV 62"
    assert work.label == "Occasional Suite"


def test_annotation_librettist() -> None:
    """'librettist: Wilhelm Müller' — text author annotation (Winterreise)."""
    policy = Policy()
    composer = parse_person("Franz Peter Schubert (1797 - 1828)", policy)
    work = parse_work(
        parse_title("Winterreise (librettist: Wilhelm Müller), Op.89; D.911 - 1. Gute Nacht"),
        composer,
        policy,
    )
    assert work.text_author == "Wilhelm Müller"
    assert work.label == "Winterreise"


def test_annotation_version_first() -> None:
    """'first version' / 'second version' annotation."""
    policy = Policy()
    composer = parse_person("Franz Peter Schubert (1797 - 1828)", policy)
    work = parse_work(
        parse_title("Das Mädchen (first version), D.652 - 1. Allegro"),
        composer,
        policy,
    )
    assert work.version == "first"
    assert work.label == "Das Mädchen (first version)"


def test_annotation_arranger_catalogue_fallback() -> None:
    """Arranger has their own catalogue prefix not in composer's config.

    Busoni's BV catalog is not in Bach's prefixes, but the fallback
    lookup uses Busoni's prefixes (BV) to cut the BV number.
    """
    policy = Policy()
    composer = parse_person("Johann Sebastian Bach (1685 - 1750)", policy)
    work = parse_work(
        parse_title(
            "Chaconne in D Minor "
            "(arranged from Partita No.2, BWV 1004 by Ferruccio Busoni), "
            "BV B 24 - 1. Allegro"
        ),
        composer,
        policy,
    )
    assert work.arranger == "Ferruccio Busoni"
    assert work.arrangement_source == "Partita No.2, BWV 1004"
    assert work.catalogues == ("BV B 24",)
    assert work.label == "Chaconne (arranged from Partita No.2, BWV 1004 by Ferruccio Busoni)"
    assert "arranger prefixes" in str(work.annotation_trace)


def test_custom_mapping_reaches_entire_pipeline(snapshot_cases: dict[str, Any]) -> None:
    from dataclasses import replace

    from tag_muse.metadata import DEFAULT_MAPPINGS

    record = album_records(snapshot_cases, 1)[0]
    record["tags"]["custom_title"] = record["tags"].pop("\xa9nam")
    mapping = replace(
        DEFAULT_MAPPINGS["MP4"], keys={**DEFAULT_MAPPINGS["MP4"].keys, "title": "custom_title"}
    )
    policy = replace(Policy(), mappings={"MP4": mapping})
    assert audit_records([record], policy=policy).albums[0].passed
    assert audit_track(record).metadata is not None
    assert audit_track(record).title.status == "blocked"


def test_nonpositive_work_number_retains_parsed_result(snapshot_cases: dict[str, Any]) -> None:
    record = album_records(snapshot_cases, 1)[0]
    record["tags"]["\xa9nam"] = ["Brahms: String Quartet No.0, Op.1 - 1. Allegro"]
    report = audit_track(record)
    assert report.work.value is not None and report.work.value.work_number == 0
    assert "invalid_work_number" in {issue.code for issue in report.work.diagnostics}
    assert report.info.status == "blocked"


def test_optional_album_artist_rejects_invalid_but_allows_missing(
    snapshot_cases: dict[str, Any],
) -> None:
    record = album_records(snapshot_cases, 1)[0]
    record["tags"].pop("aART")
    assert audit_track(record).info.passed
    record["tags"]["aART"] = ["One", "Two"]
    report = audit_track(record)
    assert any(
        issue.check == "fields.album_artist" and issue.code == "field_invalid"
        for issue in report.diagnostics
    )


def test_user_programming_errors_are_not_metadata_failures(snapshot_cases: dict[str, Any]) -> None:
    from dataclasses import replace

    def broken_formatter(person: Person) -> str:
        raise RuntimeError("User rule bug")

    with pytest.raises(RuntimeError, match="User rule bug"):
        audit_records(
            album_records(snapshot_cases, 1),
            policy=replace(Policy(), abbreviate_composer=broken_formatter),
        )


# ---------------------------------------------------------------------------
# Classical parse-error coverage (codes not yet asserted in tests)
# ---------------------------------------------------------------------------


def test_unsupported_person_name_rejects_unrecognized_parentheses() -> None:
    with pytest.raises(ParseError) as captured:
        parse_person("John Smith (Producer)", Policy())
    assert captured.value.code == "unsupported_person_name"


def test_invalid_person_name_empty_component_and_missing_after_title() -> None:
    with pytest.raises(ParseError) as captured:
        parse_person("Sir ", Policy())
    assert captured.value.code == "invalid_person_name"
    with pytest.raises(ParseError) as captured:
        parse_person("John  Smith", Policy())
    assert captured.value.code == "invalid_person_name"


def test_unbalanced_parentheses_in_title_are_caught() -> None:
    with pytest.raises(ParseError) as captured:
        parse_title("Work (unclosed - Adagio", ("Op.",))
    assert captured.value.code == "unbalanced_parentheses"
    with pytest.raises(ParseError) as captured:
        parse_title("Work )open")
    assert captured.value.code == "unbalanced_parentheses"
    with pytest.raises(ParseError) as captured:
        parse_group("String Quartet (2 Violins")
    assert captured.value.code == "unbalanced_parentheses"


def test_ambiguous_catalogues_are_rejected_not_taken() -> None:

    def _fake_catalogue_items(text: str, prefixes: tuple[str, ...]) -> tuple[str, ...] | None:
        items = tuple(text.split("; "))
        if all(any(item.startswith(p) and len(item) > len(p) for p in prefixes) for item in items):
            return items
        return None

    import tag_muse.classical as mod

    with pytest.raises(ParseError) as captured:
        with pytest.MonkeyPatch().context() as mp:
            mp.setattr(mod, "catalogue_items", _fake_catalogue_items)
            # Both positions produce candidates: original catalogue_items
            # rejects commas, but fake allows them, so two comma cuts work
            result = extract_catalogues("Work, BWV 1, Op. 1", ("BWV ", "Op. "))
            pytest.fail(f"Should have raised, got {result!r}")
    assert captured.value.code == "ambiguous_catalogues"


def test_empty_annotation_is_rejected() -> None:
    policy = Policy()
    composer = parse_person("Franz Peter Schubert (1797 - 1828)", policy)
    with pytest.raises(ParseError) as captured:
        parse_work(parse_title("Work (librettist: ), Op.1 - 1. Allegro"), composer, policy)
    assert captured.value.code == "empty_annotation"


def test_ambiguous_arrangement_assignment_is_rejected() -> None:
    policy = Policy()
    composer = parse_person("Franz Peter Schubert (1797 - 1828)", policy)
    with pytest.raises(ParseError) as captured:
        parse_work(
            parse_title("Work (arranged for X by Y by Z), Op.1 - 1. Allegro"),
            composer,
            policy,
        )
    assert captured.value.code == "ambiguous_arrangement"


def test_empty_instrumentation_is_rejected() -> None:
    policy = Policy()
    composer = parse_person("Franz Peter Schubert (1797 - 1828)", policy)
    with pytest.raises(ParseError) as captured:
        parse_work(parse_title("Work for , Op.1 - 1. Allegro"), composer, policy)
    assert captured.value.code == "empty_instrumentation"


# ---------------------------------------------------------------------------
# Audit per-track codes not yet asserted
# ---------------------------------------------------------------------------


def test_invalid_year_is_reported(snapshot_cases: dict[str, Any]) -> None:
    record = album_records(snapshot_cases, 1)[0]
    record["tags"]["\xa9day"] = ["00"]
    report = audit_track(record)
    assert any(
        issue.check == "fields.recording_year" and issue.code == "invalid_year"
        for issue in report.field_diagnostics
    )


def test_nonpositive_position_is_reported(snapshot_cases: dict[str, Any]) -> None:
    record = album_records(snapshot_cases, 1)[0]
    record["tags"]["trkn"] = [[0, 1]]
    report = audit_track(record)
    assert any(issue.code == "nonpositive_position" for issue in report.field_diagnostics)


def test_catalogue_required_when_missing(snapshot_cases: dict[str, Any]) -> None:
    from dataclasses import replace

    record = album_records(snapshot_cases, 1)[0]
    record["tags"]["\xa9wrt"] = ["Wolfgang Amadeus Mozart (1756 - 1791)"]
    record["tags"]["\xa9nam"] = ["Mozart WA: Quel che dice, aria"]
    work = audit_track(record, policy=replace(Policy(), require_catalogues=True)).work
    assert any(issue.code == "catalogue_required" for issue in work.diagnostics)


def test_group_category_mismatch_is_reported(snapshot_cases: dict[str, Any]) -> None:
    from dataclasses import replace

    record = album_records(snapshot_cases, 1)[0]
    record["tags"]["\xa9grp"] = ["Piano Sonata (Piano)"]
    policy = replace(
        Policy(),
        family_group_categories={"clarinet_quintet": "Quintet"},
    )
    report = audit_track(record, policy=policy)
    assert any(issue.code == "group_category_mismatch" for issue in report.diagnostics)


def test_mapping_unavailable_is_reported() -> None:
    report = audit_track({"path": "track.abc", "format": "UNKNOWN"})
    assert any(issue.code == "mapping_unavailable" for issue in report.diagnostics)


# ---------------------------------------------------------------------------
# Album-level codes not yet asserted
# ---------------------------------------------------------------------------


def test_inconsistent_work_label_across_tracks(
    snapshot_cases: dict[str, Any],
) -> None:
    """inconsistent_work_label is emitted by _one() when a work group's
    labels diverge.  Because edition_key encodes the full body before
    annotation stripping, two tracks cannot normally share an
    edition_key while producing different labels.  Test _one directly
    instead."""
    from tag_muse.audit import _one

    with pytest.raises(ParseError) as captured:
        _one(["A", "B", "A"], "work_label")
    assert captured.value.code == "inconsistent_work_label"


def test_inconsistent_disc_or_track_totals(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases, 2)
    records[0]["tags"]["disk"] = [[1, 2]]
    records[1]["tags"]["disk"] = [[2, 3]]
    album = audit_records(records).albums[0]
    assert any(issue.code == "inconsistent_disc_total" for issue in album.diagnostics)
    records[0]["tags"]["disk"] = [[1, 1]]
    records[1]["tags"]["disk"] = [[1, 1]]
    records[0]["tags"]["trkn"] = [[1, 10]]
    records[1]["tags"]["trkn"] = [[2, 11]]
    album = audit_records(records).albums[0]
    assert any(issue.code == "inconsistent_track_total" for issue in album.diagnostics)


def test_incomplete_discs(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases, 1)
    records[0]["tags"]["disk"] = [[1, 2]]
    report = audit_records(records)
    assert any(issue.code == "incomplete_discs" for issue in report.diagnostics)


def test_track_positions_non_sequential(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases, 2)
    records[0]["tags"]["trkn"] = [[3, 2]]
    records[1]["tags"]["trkn"] = [[1, 2]]
    album = audit_records(records).albums[0]
    assert any(issue.code == "track_positions" for issue in album.diagnostics)


def test_incomplete_tracks_via_total_tag(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases, 2)
    records[0]["tags"]["trkn"] = [[1, 3]]
    records[1]["tags"]["trkn"] = [[2, 3]]
    album = audit_records(records).albums[0]
    assert any(issue.code == "incomplete_tracks" for issue in album.diagnostics)


def test_movement_number_unavailable_in_work_group(
    snapshot_cases: dict[str, Any],
) -> None:
    records = album_records(snapshot_cases, 2)
    records[0]["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Allegro"]
    records[1]["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - Adagio"]
    album = audit_records(records).albums[0]
    assert any(issue.code == "movement_number_unavailable" for issue in album.diagnostics)


def test_standalone_work_without_movement_number_is_not_a_continuity_error(
    snapshot_cases: dict[str, Any],
) -> None:
    """A song recorded once needs no movement number to be complete."""
    records = album_records(snapshot_cases, 2)
    records[0]["tags"]["\xa9nam"] = ["Schubert: Die Taubenpost, D.965a"]
    records[1]["tags"]["\xa9nam"] = ["Schubert: Der Atlas, D.957"]
    album = audit_records(records).albums[0]
    assert album.continuity.passed
    # The same work numbered on one track and not the other is still an error.
    records[0]["tags"]["\xa9nam"] = ["Schubert: Die Taubenpost, D.965a - 1. Allegro"]
    records[1]["tags"]["\xa9nam"] = ["Schubert: Die Taubenpost, D.965a"]
    album = audit_records(records).albums[0]
    assert any(issue.code == "movement_number_unavailable" for issue in album.diagnostics)


def test_composer_prefix_collision_is_reported(snapshot_cases: dict[str, Any]) -> None:
    from dataclasses import replace

    records = album_records(snapshot_cases, 2)
    records[1]["tags"]["\xa9wrt"] = ["Jean Sibelius (1865 - 1957)"]
    # Use a composer_prefix that returns the same value for both composers.
    policy = replace(
        Policy(),
        catalogues={
            "Johannes Brahms (1833 - 1897)": ("Op.",),
            "Jean Sibelius (1865 - 1957)": ("Op.",),
        },
        composer_prefix=lambda person, _: "X",
    )
    album = audit_records(records, policy=policy).albums[0]
    assert any(issue.code == "composer_prefix_collision" for issue in album.diagnostics)


def test_composer_prefix_required_but_missing(snapshot_cases: dict[str, Any]) -> None:
    from dataclasses import replace

    records = album_records(snapshot_cases, 2)
    records[0]["tags"]["\xa9wrt"] = ["Wolfgang Amadeus Mozart (1756 - 1791)"]
    records[0]["tags"]["\xa9nam"] = ["Clarinet Quintet in A Major, K.581 - 1. Allegro"]
    records[1]["tags"]["\xa9wrt"] = ["Johannes Brahms (1833 - 1897)"]
    records[1]["tags"]["\xa9nam"] = ["Clarinet Quintet in B Minor, Op.115 - 1. Allegro"]
    policy = replace(
        Policy(),
        require_multi_composer_prefixes=True,
        catalogues={
            "Wolfgang Amadeus Mozart (1756 - 1791)": ("K.",),
            "Johannes Brahms (1833 - 1897)": ("Op.",),
        },
    )
    album = audit_records(records, policy=policy).albums[0]
    assert any(issue.code == "composer_prefix_required" for issue in album.diagnostics)


def test_performer_kind_conflict_is_reported() -> None:
    """format_performers raises performer_kind_conflict when the same
    performer name appears with different kinds across tracks."""
    from dataclasses import replace

    from tag_muse.audit import TrackInfo, format_performers
    from tag_muse.classical import Title
    from tag_muse.metadata import Field, Metadata
    from tag_muse.scoring import PerformerAssignment

    fake = Field("present", "", "")
    meta = Metadata(
        path="x",
        format="MP4",
        title=fake,
        composer=fake,
        album=fake,
        grouping=fake,
        performers=Field("present", ("A", "B"), ""),
        recording_year=fake,
        album_artist=fake,
        track_number=Field("present", 1, ""),
        track_total=Field("present", 1, ""),
        disc_number=Field("present", 1, ""),
        disc_total=Field("present", 1, ""),
    )
    composer = Person("Ludwig van Beethoven (1770 - 1827)", "Beethoven", ("Ludwig", "van"))
    title = Title(
        original="Symphony 5: Allegro",
        work="Symphony 5",
        movement_title="Allegro",
        movement_number=1,
    )
    work = Work(
        title=title,
        composer_prefix=None,
        name="Symphony 5",
        catalogues=(),
        label="Symphony 5",
        edition_key="Symphony 5",
        family="unclassified",
    )
    base = TrackInfo(
        metadata=meta,
        composer=composer,
        work=work,
        performers=PerformerAssignment(("A", "B"), ("person", "person"), 0),
        album="Album",
        year="2020",
        track_number=1,
        disc_number=1,
        disc_total=1,
    )

    policy = Policy()
    with pytest.raises(ParseError) as captured:
        format_performers(
            [
                replace(
                    base,
                    performers=PerformerAssignment(
                        ("Borodin Group", "X"), ("ensemble", "person"), 0
                    ),
                ),
                replace(
                    base,
                    performers=PerformerAssignment(("Borodin Group", "Y"), ("person", "person"), 0),
                ),
            ],
            policy,
        )
    assert captured.value.code == "performer_kind_conflict"


# ---------------------------------------------------------------------------
# The catalogue table is configuration, so its own shape is checked here.
# ---------------------------------------------------------------------------


def test_every_configured_catalogue_prefix_list_is_a_tuple_of_strings() -> None:
    """A one-element row must be written ("Op.",), never ("Op.").

    ("Op.") is a str, not a tuple, and the difference is invisible at a glance.
    It was iterated character by character, so Scarlatti's "L." became the
    prefixes 'L' and '.', and "Sonata, Lament" was read as a catalogue number.
    The declared type is the contract; this asserts the values keep it.
    """
    from tag_muse.classical import _CATALOGUES

    for composer, prefixes in _CATALOGUES.items():
        assert isinstance(prefixes, tuple), f"{composer!r} declares {prefixes!r}"
        for prefix in prefixes:
            assert isinstance(prefix, str) and prefix, f"{composer!r} has {prefix!r}"


def test_a_single_letter_prefix_does_not_accept_a_word() -> None:
    """A one-character prefix rejects a word that merely starts with it."""
    # "Lament" starts with "L", which is what the string/tuple bug allowed.
    cut, items = extract_catalogues("Sonata, Lament", ("L.",))
    assert items == () and cut == "Sonata, Lament"
    cut, items = extract_catalogues("Sonata, L.449", ("L.",))
    assert items == ("L.449",) and cut == "Sonata"


def test_every_configured_composer_identity_carries_a_strict_lifespan() -> None:
    """Configuration is validated when the policy is built, not when a tag is read."""
    from tag_muse.classical import _CATALOGUES, _COMPOSER_ABBREVIATIONS

    for identity in (*_CATALOGUES, *_COMPOSER_ABBREVIATIONS):
        if identity in Policy().non_person_composers:
            continue
        match = __import__("re").fullmatch(r"(.+) \((.*)\)", identity)
        assert match is not None, f"{identity!r} has no lifespan"
        parse_lifespan(match[2])


def test_policy_rejects_a_configured_composer_without_a_lifespan() -> None:
    from dataclasses import replace

    with pytest.raises(ValueError, match="must carry a lifespan"):
        replace(Policy(), catalogues={"Bach": ("BWV ",)})


def test_policy_rejects_a_configured_composer_with_an_illegal_lifespan() -> None:
    from dataclasses import replace

    with pytest.raises(ValueError, match="lifespan"):
        replace(Policy(), catalogues={"Bach (1685- 1750)": ("BWV ",)})


def test_policy_allows_a_declared_non_person_composer() -> None:
    """A sentinel value is complete in itself, so it needs no lifespan."""
    from dataclasses import replace

    policy = replace(Policy(), catalogues={"Various Artists": ()})
    assert policy.catalogues["Various Artists"] == ()


# ---------------------------------------------------------------------------
# Composer lifespans: the accepted forms and the rejected ones.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "1685 - 1750",  # plain
        "ca.1525 - 1594",  # approximate birth
        "1775 - ca.1831",  # approximate death
        "ca.1664 - ca.1721",  # both approximate
        "1738 - after 1769",  # death only bounded below
        "1497? - before 1573",  # uncertain birth, bounded death
        "1575 - ?",  # death unknown
        "? - 1478",  # birth unknown
        "1960 - ",  # still living
    ],
)
def test_accepted_lifespan_forms(text: str) -> None:
    birth, death = parse_lifespan(text)
    assert f"{birth} - {death}" == text


@pytest.mark.parametrize(
    "text",
    [
        "1811- 1886",  # no space before the hyphen
        "1794 -1870",  # no space after the hyphen
        "l860 - 1943",  # a letter that looks like a digit
        "1775  - 1834",  # double space
        "1865–1936",  # en dash, not ASCII hyphen
        "1865—1936",  # em dash
        "1865 - 1936 - 7",  # a third component
        "168 - 1729",  # a three-digit year
        "1899-1963",  # no spaces at all
        "c. 1667 - 1740",  # "c." rather than "ca."
        "circa 1750 - 1792",  # spelled out
        "1750 - circa 1798-1809",  # both
        "",  # empty
        "unknown",
    ],
)
def test_rejected_lifespan_forms(text: str) -> None:
    with pytest.raises(ParseError) as captured:
        parse_lifespan(text)
    assert captured.value.code == "invalid_lifespan"


@pytest.mark.parametrize(
    ("text", "fault"),
    [
        # The separator is wrong in one of its parts.
        ("1811- 1886", "The separator is"),
        ("1794 -1870", "The separator is"),
        ("1775  - 1834", "The separator is"),
        # The living form keeps the space the separator ends with.
        ("1960 -", "A living composer"),
        # The hyphen is a different character.
        ("1865\u20131936", "The hyphen must be ASCII"),
        ("1865\u20141936", "The hyphen must be ASCII"),
        ("1865\u20121936", "The hyphen must be ASCII"),
        # A year of the wrong width.
        ("168 - 1729", "A year is four digits"),
        ("1902 - 198", "A year is four digits"),
        # The approximate marker is spelled another way.
        ("c. 1667 - 1740", "'ca.'"),
        ("circa 1750 - 1792", "'ca.'"),
        ("1750 - circa 1798-1809", "'ca.'"),
        # A death written as a range, or two births offered.
        ("1497? or ca.1505 - before 1573", "one marker"),
        # No hyphen at all.
        ("1685 1750", "joined by a hyphen"),
    ],
)
def test_a_rejected_lifespan_names_its_fault(text: str, fault: str) -> None:
    """The message says which mistake was made, not just the whole rule again."""
    with pytest.raises(ParseError) as captured:
        parse_lifespan(text)
    assert captured.value.code == "invalid_lifespan"
    message = str(captured.value)
    assert fault in message, message
    # The value as written is quoted back, so the tag can be found in the file.
    assert repr(text) in message


def test_the_fault_is_never_blamed_on_a_valid_lifespan() -> None:
    """A form the grammar accepts must not be described as a mistake."""
    for text in (
        "1685 - 1750",
        "ca.1525 - 1594",
        "1775 - ca.1831",
        "ca.1664 - ca.1721",
        "1738 - after 1769",
        "1497? - before 1573",
        "1575 - ?",
        "? - 1478",
        "1960 - ",
    ):
        parse_lifespan(text)


def test_composer_must_carry_a_lifespan() -> None:
    with pytest.raises(ParseError) as captured:
        parse_composer("Unknown Composer", Policy())
    assert captured.value.code == "missing_lifespan"


def test_a_non_date_annotation_is_not_reported_as_a_broken_lifespan() -> None:
    """Content with no digit cannot be a misspelled year, so it is a different code."""
    with pytest.raises(ParseError) as captured:
        parse_composer("John Smith (Producer)", Policy())
    assert captured.value.code == "unsupported_person_name"


def test_performers_need_no_lifespan_but_their_annotations_are_checked() -> None:
    policy = Policy()
    assert parse_person("Herbert von Karajan", policy).family == "von Karajan"
    # A performer with a well-formed lifespan is still accepted.
    assert parse_person("Mstislav Rostropovich (1927 - 2007)", policy).family == "Rostropovich"
    # A malformed one is reported rather than silently ignored.
    with pytest.raises(ParseError) as captured:
        parse_person("Herbert von Karajan (1908- 1989)", policy)
    assert captured.value.code == "invalid_lifespan"


# ---------------------------------------------------------------------------
# Sentinel composer values.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value", ["Various Artists", "(audiences)", "unknown", "anonymous", "Strauss Family", ""]
)
def test_non_person_composers_need_no_lifespan(value: str) -> None:
    person = parse_composer(value, Policy())
    assert person.identity == value


def test_audiences_keeps_its_own_family() -> None:
    """The sentinel list is ordered so "(audiences)" is not lumped with ""."""
    person = parse_composer("(audiences)", Policy())
    assert person.family == "audiences"


# ---------------------------------------------------------------------------
# Movement-scoped annotations: a cycle with several poets.
# ---------------------------------------------------------------------------


def test_movement_level_librettist_is_extracted_but_the_work_body_is_not_changed() -> None:
    """A per-song poet annotates that song only, so the work body survives."""
    title = parse_title("Schwanengesang, D.957 - 8. Der Atlas (librettist: Heinrich Heine)")
    assert title.movement_number == 8
    assert title.movement_title == "Der Atlas"
    assert title.work == "Schwanengesang, D.957"
    fields = title.movement_annotations
    assert fields is not None and fields["text_author"] == "Heinrich Heine"
    assert fields["kind"] == "librettist"
    assert title.movement_trace[-1].outcome == "applied"


def test_movement_without_annotations_reports_none() -> None:
    title = parse_title("Winterreise, D.911 - 1. Gute Nacht")
    assert title.movement_number == 1 and title.movement_title == "Gute Nacht"
    assert title.movement_annotations is None and title.movement_trace == ()


def test_a_movement_remark_is_left_in_the_movement_name() -> None:
    """Only registry annotations are removed; a tempo or voice remark is part of the name."""
    title = parse_title(
        "Brahms: Violin Concerto in D Major, Op.77 - 1. Allegro (cadenza: Joseph Joachim)"
    )
    assert title.movement_title == "Allegro (cadenza: Joseph Joachim)"


def test_work_level_librettist_precedes_the_catalogue() -> None:
    """The real convention puts the cycle's single poet before the catalogue number."""
    title = parse_title("Winterreise (librettist: Wilhelm Müller), Op.89; D.911 - 1. Gute Nacht")
    assert title.work == "Winterreise (librettist: Wilhelm Müller), Op.89; D.911"
    assert title.movement_title == "Gute Nacht"


# ---------------------------------------------------------------------------
# Original versus arranged: the forces of the original are kept separate.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "verb"),
    [
        (
            "Winterreise (librettist: Wilhelm Müller) "
            "(interpolated for Tenor and Orchestra by Hans Zender), Op.89; D.911 - 1. Gute Nacht",
            "interpolated",
        ),
        (
            "Adagio for Toccata, Adagio and Fugue in C Major "
            "(arranged for Cello and Piano by Alexander Siloti), BWV 564: 2",
            "arranged",
        ),
        (
            "Chorale Prelude 'Wachet auf, ruft uns die Stimme' "
            "(arranged for Piano by Ferruccio Busoni), BWV 645",
            "arranged",
        ),
        (
            "Oboe Concerto in D Minor "
            "(reconstructed from Harpsichord Concerto No.8 in D Minor, BWV 1059 by Joshua Rifkin), "
            "BWV 1059R - 1. Allegro",
            "reconstructed",
        ),
        (
            "Sonata for Solo Guitar No.1 in G Minor "
            "(transcribed from Sonata for Solo Violin No.1 in G Minor, "
            "BWV 1001 by Nicholas Goluses), "
            "BWV 1001 - 1. Adagio",
            "transcribed",
        ),
    ],
)
def test_arrangement_verbs_are_recorded(title: str, verb: str) -> None:
    """Every verb the library uses is recognised, not just "arranged"."""
    policy = Policy()
    composer = parse_composer("Johann Sebastian Bach (1685 - 1750)", policy)
    if "Schubert" in title or "Winterreise" in title:
        composer = parse_composer("Franz Peter Schubert (1797 - 1828)", policy)
    work = parse_work(parse_title(title, policy.catalogues[composer.identity]), composer, policy)
    assert work.arrangement_verb == verb, work.annotation_trace


def test_arrangement_keeps_the_original_forces_visible(snapshot_cases: dict[str, Any]) -> None:
    """The label records the arrangement, and the original forces stay separate.

    The arrangement is part of the work's identity, so it is not dropped: the
    label says what was arranged, and the source, target and arranger are kept
    as their own fields rather than being folded into the work name.
    """
    policy = Policy()
    record = snapshot_cases["winterreise"]
    record["tags"]["\xa9nam"] = [
        "Winterreise (librettist: Wilhelm Müller) "
        "(interpolated for Tenor and Orchestra by Hans Zender), Op.89; D.911 - 1. Gute Nacht"
    ]
    report = audit_track(record, policy=policy)
    work = report.work.value
    assert work is not None and report.work.passed, report.work.diagnostics
    assert work.label == "Winterreise (interpolated for Tenor and Orchestra by Hans Zender)"
    assert work.name == "Winterreise"
    assert work.arranger == "Hans Zender"
    assert work.arrangement_target == "Tenor and Orchestra"
    assert work.arrangement_verb == "interpolated"
    assert work.arrangement_source is None
    assert work.text_author == "Wilhelm Müller"
    assert work.catalogues == ("Op.89", "D.911")


def test_a_track_missing_the_arrangement_annotation_is_not_silently_merged(
    snapshot_cases: dict[str, Any],
) -> None:
    """The arrangement identifies the work, so a mixed album is reported.

    One track of the Zender Winterreise carries "... (interpolated for Tenor and
    Orchestra by Hans Zender), Op.89; D.911" and another carries only "...,
    Op.89; D.911". Merging them would hide a real inconsistency: the arrangement
    is part of what the recording is, so the two are different works and the
    numbering gap is reported.
    """
    policy = Policy()
    records = album_records(snapshot_cases, 2)
    for record in records:
        record["tags"]["\xa9wrt"] = ["Franz Peter Schubert (1797 - 1828)"]
    records[0]["tags"]["\xa9nam"] = [
        "Winterreise (librettist: Wilhelm Müller) "
        "(interpolated for Tenor and Orchestra by Hans Zender), Op.89; D.911 - 1. Gute Nacht"
    ]
    records[1]["tags"]["\xa9nam"] = [
        "Winterreise (librettist: Wilhelm Müller), Op.89; D.911 - 2. Die Wetterfahne"
    ]
    album = audit_records(records, policy=policy).albums[0]
    codes = {issue.code for issue in album.continuity.diagnostics}
    assert "movement_number_unavailable" in codes or "movement_continuity" in codes


def test_unknown_annotation_does_not_hide_a_recognized_one_to_its_left() -> None:
    """The scan continues past an unrecognized span instead of stopping at it."""
    policy = Policy()
    composer = parse_composer("Franz Peter Schubert (1797 - 1828)", policy)
    work = parse_work(
        parse_title(
            "Winterreise (librettist: Wilhelm Müller) (interpolated for Tenor and Orchestra "
            "by Hans Zender), Op.89; D.911 - 1. Gute Nacht",
            policy.catalogues[composer.identity],
        ),
        composer,
        policy,
    )
    assert work.text_author == "Wilhelm Müller"
    assert work.arranger == "Hans Zender"
    assert work.catalogues == ("Op.89", "D.911")


# ---------------------------------------------------------------------------
# Catalogue qualifiers.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ("D.965a (formerly D.957 No.14)", ("D.965a", "formerly D.957 No.14")),
        ("D.911", ("D.911", None)),
        ("(No number)", ("(No number)", None)),
    ],
)
def test_catalogue_note_splits_a_trailing_qualifier(
    item: str, expected: tuple[str, str | None]
) -> None:
    assert catalogue_note(item) == expected


def test_catalogue_qualifier_is_not_part_of_the_number() -> None:
    composer = parse_composer("Franz Peter Schubert (1797 - 1828)", Policy())
    work = parse_work(
        parse_title("Die Taubenpost, D.965a (formerly D.957 No.14)"), composer, Policy()
    )
    assert work.catalogues == ("D.965a",)
    assert work.catalogue_notes == ("formerly D.957 No.14",)


# ---------------------------------------------------------------------------
# Grouping declarations.
# ---------------------------------------------------------------------------


def test_bare_genre_grouping_uses_the_declared_default(snapshot_cases: dict[str, Any]) -> None:
    """An art-song album filed as "Lied" states no forces, so the default supplies them.

    Voice and Piano are named in the artist field, and the grouping only says
    "Lied". Deriving a scoring from the genre alone is not possible, so the
    declared default is what makes the grouping usable.
    """
    records = album_records(snapshot_cases, 2)
    for number, record in enumerate(records, 1):
        record["tags"]["\xa9wrt"] = ["Franz Peter Schubert (1797 - 1828)"]
        record["tags"]["\xa9gen"] = ["Lied"]
        record["tags"]["\xa9nam"] = [f"Schubert: Winterreise, D.911 - {number}. Movement"]
        record["tags"]["\xa9alb"] = ["Schubert F: Winterreise - Mozgovenko, Borodin Quartet (1969)"]
    album = audit_records(records).albums[0]
    assert album.passed, album.diagnostics


def test_grouping_defaults_are_declared_not_guessed() -> None:
    policy = Policy()
    assert policy.grouping_defaults["Lied"] == "Voice and Piano"
    assert policy.grouping_defaults["Aria"] == "Voice and Orchestra"


def test_an_undeclared_genre_is_not_guessed(snapshot_cases: dict[str, Any]) -> None:
    """A genre with no declared forces yields no instrumentation rather than a guess."""
    policy = Policy()
    assert policy.grouping_defaults.get("Thingumbob") is None
    records = album_records(snapshot_cases, 2)
    for number, record in enumerate(records, 1):
        record["tags"]["\xa9gen"] = ["Thingumbob"]
        record["tags"]["\xa9nam"] = [f"Brahms: Clarinet Quintet in B Minor, Op.115 - {number}. M"]
    assert audit_records(records, policy=policy).albums[0].passed


def test_excluded_groupings_are_declared() -> None:
    policy = Policy()
    assert "Applause" in policy.excluded_groupings
    assert "Recitation" in policy.excluded_groupings


# ---------------------------------------------------------------------------
# Standalone works and continuity.
# ---------------------------------------------------------------------------


def test_standalone_lied_without_movement_number_is_continuous(
    snapshot_cases: dict[str, Any],
) -> None:
    """A single unnumbered song has nothing to be continuous with."""
    records = album_records(snapshot_cases, 2)
    for number, record in enumerate(records, 1):
        record["tags"]["\xa9nam"] = [
            "Schubert: Die Taubenpost, D.965a",
            "Schubert: Geheimnis, D.491",
        ][number - 1 : number]
    album = audit_records(records).albums[0]
    assert album.continuity.passed


def test_partly_numbered_work_is_still_a_continuity_error(
    snapshot_cases: dict[str, Any],
) -> None:
    records = album_records(snapshot_cases, 2)
    records[0]["tags"]["\xa9nam"] = ["Schubert: Winterreise, D.911 - 1. Gute Nacht"]
    records[1]["tags"]["\xa9nam"] = ["Schubert: Winterreise, D.911"]
    album = audit_records(records).albums[0]
    assert any(
        issue.code == "movement_number_unavailable" for issue in album.continuity.diagnostics
    )


# ---------------------------------------------------------------------------
# Composer abbreviations are unique per composer.
#
# A label is a name: it stands for one composer in an album title. Two
# configured composers that reduce to one label make the label ambiguous, and
# the policy refuses to be built rather than let a tag quietly mean two people.
# ---------------------------------------------------------------------------


def test_policy_rejects_two_configured_composers_sharing_a_label() -> None:
    from dataclasses import replace

    with pytest.raises(ValueError, match="share the abbreviation"):
        replace(
            Policy(),
            catalogues={},
            composer_abbreviations={
                "Johann Christian Bach (1735 - 1782)": "Bach JC",
                "Johann Christoph Bach (1642 - 1703)": "Bach JC",
            },
        )


def test_a_shared_label_between_different_people_asks_for_a_distinction() -> None:
    """Different lifespans mean different people, so the label must be declared."""
    from dataclasses import replace

    with pytest.raises(ValueError, match="not a lifespan"):
        replace(
            Policy(),
            catalogues={},
            composer_abbreviations={
                "Johann Christian Bach (1735 - 1782)": "Bach JC",
                "Johann Christoph Bach (1642 - 1703)": "Bach JC",
            },
        )


def test_a_shared_label_between_one_person_asks_for_one_spelling() -> None:
    """The same lifespan means one composer written two ways."""
    from dataclasses import replace

    with pytest.raises(ValueError, match="one composer written two ways"):
        replace(
            Policy(),
            catalogues={},
            composer_abbreviations={
                "Franz Peter Schubert (1797 - 1828)": "Schubert F",
                "Franz Schubert (1797 - 1828)": "Schubert F",
            },
        )


def test_the_two_configured_johann_bachs_are_told_apart() -> None:
    """Both are real composers; both are configured; their labels differ."""
    policy = Policy()
    christian = parse_composer("Johann Christian Bach (1735 - 1782)", policy)
    christoph = parse_composer("Johann Christoph Bach (1642 - 1703)", policy)
    assert policy.composer_label(christian) == "Bach JC"
    assert policy.composer_label(christoph) == "Bach JChr"


def test_configured_composers_all_have_distinct_labels() -> None:
    """The shipped configuration satisfies its own invariant."""
    policy = Policy()
    labels = [policy.label_for_identity(identity) for identity in policy.labelled_composers()]
    assert len(set(labels)) == len(labels)


def test_every_configured_identity_is_labelled_in_both_tables() -> None:
    from tag_muse.classical import _CATALOGUES, _COMPOSER_ABBREVIATIONS

    for identity in _COMPOSER_ABBREVIATIONS:
        assert identity in _CATALOGUES, f"{identity!r} has no catalogue entry"


def test_configuration_has_no_duplicate_keys() -> None:
    """A repeated key in a literal table silently drops the earlier entry."""
    import ast

    source = (
        Path(__file__).resolve().parent.parent / "src" / "tag_muse" / "classical.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        targets = [target.id for target in node.targets if isinstance(target, ast.Name)]
        if not any(name.startswith("_") and name.isupper() for name in targets):
            continue
        if not isinstance(node.value, ast.Dict):
            continue
        keys = [
            key.value
            for key in node.value.keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        ]
        duplicates = sorted({key for key in keys if keys.count(key) > 1})
        assert not duplicates, f"{targets[0]} repeats {duplicates!r}"


# ---------------------------------------------------------------------------
# A credit that is not a configured identity is still compared against one.
#
# The configuration holds a single spelling per composer. A track that writes a
# second spelling is either the same composer named differently, or a label that
# collides with another composer. Both make the composer field ambiguous.
# ---------------------------------------------------------------------------


def test_a_shorter_spelling_of_a_configured_composer_is_reported() -> None:
    """'Franz Schubert' abbreviates to the label 'Franz Peter Schubert' owns."""
    policy = Policy()
    person = parse_composer("Franz Schubert (1797 - 1828)", policy)
    assert composer_identity_conflict(person, policy) == (
        "Franz Peter Schubert (1797 - 1828)",
        "label",
    )


def test_a_typographical_spelling_of_a_configured_composer_is_reported() -> None:
    """A typo keeps the lifespan and surname, so it is that composer."""
    policy = Policy()
    person = parse_composer("Frazz Peter Schubert (1797 - 1828)", policy)
    assert composer_identity_conflict(person, policy) == (
        "Franz Peter Schubert (1797 - 1828)",
        "spelling",
    )


def test_a_configured_composer_is_never_its_own_conflict() -> None:
    policy = Policy()
    for identity in policy.labelled_composers():
        person = parse_composer(identity, policy)
        assert composer_identity_conflict(person, policy) is None


def test_an_unknown_composer_sharing_no_label_is_left_alone() -> None:
    """Configuration does not have to name every composer in a library."""
    policy = Policy()
    person = parse_composer("Carl Reinecke (1824 - 1910)", policy)
    assert composer_identity_conflict(person, policy) is None


def test_a_different_person_with_the_same_surname_is_not_merged() -> None:
    """Same surname and a different lifespan is a different composer."""
    policy = Policy()
    person = parse_composer("Carl Philipp Emanuel Bach (1714 - 1788)", policy)
    assert composer_identity_conflict(person, policy) is None


def test_a_non_person_composer_is_not_compared() -> None:
    policy = Policy()
    person = parse_composer("Various Artists", policy)
    assert composer_identity_conflict(person, policy) is None


def test_the_audit_reports_a_second_spelling_of_a_composer(
    snapshot_cases: dict[str, Any],
) -> None:
    records = album_records(snapshot_cases, 1)
    records[0]["tags"]["\xa9wrt"] = ["Dmitry Shostakovich (1906 - 1975)"]
    record = records[0]
    record["tags"]["\xa9nam"] = ["Shostakovich: String Quartet No.8, Op.110 - 1. Largo"]
    report = audit_track(record)
    assert report.composer.status == "failed"
    assert report.composer.diagnostics[0].code == "composer_identity_not_unified"


def test_the_audit_reports_a_misspelled_composer(
    snapshot_cases: dict[str, Any],
) -> None:
    records = album_records(snapshot_cases, 1)
    records[0]["tags"]["\xa9wrt"] = ["Frazz Peter Schubert (1797 - 1828)"]
    record = records[0]
    record["tags"]["\xa9nam"] = ["Schubert: Winterreise, D.911 - 1. Gute Nacht"]
    report = audit_track(record)
    assert report.composer.status == "failed"
    assert report.composer.diagnostics[0].code == "composer_identity_misspelled"


def test_a_malformed_lifespan_is_not_also_reported_as_a_spelling(
    snapshot_cases: dict[str, Any],
) -> None:
    """One fault, one diagnostic: the lifespan check already rejected it."""
    records = album_records(snapshot_cases, 1)
    records[0]["tags"]["\xa9wrt"] = ["Franz Schubert (1797- 1828)"]
    record = records[0]
    record["tags"]["\xa9nam"] = ["Schubert: Winterreise, D.911 - 1. Gute Nacht"]
    report = audit_track(record)
    assert report.composer.diagnostics[0].code == "invalid_lifespan"
    assert report.composer.diagnostics[0].check == "composer"


# ---------------------------------------------------------------------------
# An illegal composer credit is an error, and is named as one.
#
# Every credit the library cannot identify must be pointed out on the composer
# check as a failure. The code says what is wrong, so a malformed lifespan is
# never confused with a missing one, or with a second spelling of a composer
# that is configured. A credit is only ever "blocked" when something it depends
# on is absent - an empty or missing tag - which is a different fault entirely.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("credit", "code"),
    [
        # The separator is not the required " - ": a missing space, two spaces,
        # an en dash, an em dash.
        ("Franz Liszt (1811- 1886)", "invalid_lifespan"),
        ("Francis Poulenc (1899- 1963)", "invalid_lifespan"),
        ("François-Adrien Boieldieu (1775  - 1834)", "invalid_lifespan"),
        ("Alexander Glazunov (1865\u20131936)", "invalid_lifespan"),
        ("Johan Wikmanson (1753 \u2013 1800)", "invalid_lifespan"),
        # A year that is not four digits, and a trailing hyphen that says "no
        # death recorded" in a form the grammar does not spell that way.
        ("Johann David Heinichen (168 - 1729)", "invalid_lifespan"),
        ("William Walton (1902 - 198)", "invalid_lifespan"),
        ("Edgar Meyer (1960 -)", "invalid_lifespan"),
        # A death given as a range rather than one year or one bound.
        ("Anton Thadäus Johann Nepomuk Stamitz (1750 - circa 1798-1809)", "invalid_lifespan"),
        # Two possible births, which is not a single date.
        ("Christopher Tye (1497? or ca.1505 - before 1573)", "invalid_lifespan"),
        # "c." is not the accepted approximate marker; "ca." is.
        ("Antonio Lotti (c. 1667 - 1740)", "invalid_lifespan"),
        # No lifespan at all, written as initials inside the field.
        ("G.Frescobaldi", "missing_lifespan"),
        ("I.Stravinsky", "missing_lifespan"),
        ("Fanny Mendelssohn", "missing_lifespan"),
        ("Toru Takemltsu", "missing_lifespan"),
        # Stray whitespace, inside the parentheses or at either end.
        ("Max Reger (1873 - 1916) ", "invalid_person_name"),
        ("Edvard Grieg  (1843 - 1907)", "invalid_person_name"),
        # A parenthesised word that is neither a lifespan nor a known sentinel.
        ("Gregorian Chant (unknown)", "unsupported_person_name"),
        ("Solo Concerto (Violin and Orchestra)", "unsupported_person_name"),
    ],
)
def test_an_illegal_composer_credit_is_never_silently_accepted(
    snapshot_cases: dict[str, Any], credit: str, code: str
) -> None:
    records = album_records(snapshot_cases, 1)
    records[0]["tags"]["\xa9wrt"] = [credit]
    record = records[0]
    record["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Movement"]
    report = audit_track(record)
    issues = report.composer.diagnostics
    assert issues, f"{credit!r} was accepted"
    assert issues[0].code == code
    assert issues[0].check == "composer"
    # A present but illegal value is a failure, not a blocked dependency.
    assert issues[0].status == "failed"
    assert report.composer.status == "failed"
    assert not report.info.passed


def test_each_illegal_shape_gets_its_own_code() -> None:
    """The codes distinguish the faults, so a report says what to fix."""
    policy = Policy()
    codes = {}
    for credit in (
        "Franz Liszt (1811- 1886)",
        "G.Frescobaldi",
        "Max Reger (1873 - 1916) ",
        "Gregorian Chant (unknown)",
    ):
        with pytest.raises(ParseError) as captured:
            parse_composer(credit, policy)
        codes[credit] = captured.value.code
    assert codes == {
        "Franz Liszt (1811- 1886)": "invalid_lifespan",
        "G.Frescobaldi": "missing_lifespan",
        "Max Reger (1873 - 1916) ": "invalid_person_name",
        "Gregorian Chant (unknown)": "unsupported_person_name",
    }


def test_an_empty_composer_tag_is_a_failure_not_a_missing_tag(
    snapshot_cases: dict[str, Any],
) -> None:
    """An empty value is present and wrong; it is reported as such."""
    records = album_records(snapshot_cases, 1)
    records[0]["tags"]["\xa9wrt"] = [""]
    record = records[0]
    record["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Movement"]
    report = audit_track(record)
    assert report.field_diagnostics
    assert report.field_diagnostics[0].check == "fields.composer"
    assert report.field_diagnostics[0].code == "field_empty"
    assert report.field_diagnostics[0].status == "failed"
    assert not report.info.passed


def test_a_missing_composer_tag_is_reported_as_missing(
    snapshot_cases: dict[str, Any],
) -> None:
    records = album_records(snapshot_cases, 1)
    del records[0]["tags"]["\xa9wrt"]
    record = records[0]
    record["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Movement"]
    report = audit_track(record)
    assert report.field_diagnostics
    assert report.field_diagnostics[0].check == "fields.composer"
    assert report.field_diagnostics[0].code == "field_missing"
    assert report.field_diagnostics[0].status == "failed"
    assert not report.info.passed


def test_an_illegal_credit_is_not_also_reported_as_an_identity_conflict(
    snapshot_cases: dict[str, Any],
) -> None:
    """A credit the grammar rejects never reaches the identity comparison."""
    records = album_records(snapshot_cases, 1)
    # Same surname and almost the canonical lifespan, but the separator is
    # malformed, so the fault is the lifespan and not the spelling.
    records[0]["tags"]["\xa9wrt"] = ["Franz Peter Schubert (1797- 1828)"]
    record = records[0]
    record["tags"]["\xa9nam"] = ["Schubert: Winterreise, D.911 - 1. Gute Nacht"]
    report = audit_track(record)
    codes = {issue.code for issue in report.composer.diagnostics}
    assert codes == {"invalid_lifespan"}


# ---------------------------------------------------------------------------
# The album composer digest.
#
# A composer fault belongs to a track, and is reported on it. The same credit is
# usually shared by every track of a release, so the album also gets one line
# that counts them: forty-eight identical diagnostics say less than
# "48 of 48 tracks: 'X' [code]". The digest only summarises. It never fails on
# its own account, so it cannot change an album's verdict, and it is the only
# thing an otherwise blocked album can say about why its tracks failed.
# ---------------------------------------------------------------------------


def test_a_shared_bad_credit_is_summarised_once_per_album(
    snapshot_cases: dict[str, Any],
) -> None:
    records = album_records(snapshot_cases, 4)
    for record in records:
        record["tags"]["\xa9wrt"] = ["Max Reger (1873 - 1916) "]
        record["tags"]["\xa9nam"] = ["Reger: Clarinet Quintet, Op.146 - 1. Movement"]
    album = audit_records(records, policy=Policy()).albums[0]
    assert album.composers.value == (
        "4 of 4 tracks: 'Max Reger (1873 - 1916) ' [invalid_person_name]",
    )


def test_the_digest_counts_only_the_tracks_that_carry_the_fault(
    snapshot_cases: dict[str, Any],
) -> None:
    """A fault on some tracks is not reported as if it were on all of them."""
    records = album_records(snapshot_cases, 4)
    for record in records:
        record["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Movement"]
    records[0]["tags"]["\xa9wrt"] = ["Max Reger (1873 - 1916) "]
    album = audit_records(records, policy=Policy()).albums[0]
    assert album.composers.value == (
        "1 of 4 tracks: 'Max Reger (1873 - 1916) ' [invalid_person_name]",
    )


def test_the_digest_lists_distinct_faults_separately(
    snapshot_cases: dict[str, Any],
) -> None:
    records = album_records(snapshot_cases, 3)
    for record in records:
        record["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Movement"]
    records[0]["tags"]["\xa9wrt"] = ["Max Reger (1873 - 1916) "]
    records[1]["tags"]["\xa9wrt"] = ["Franz Liszt (1811- 1886)"]
    records[2]["tags"]["\xa9wrt"] = ["Max Reger (1873 - 1916) "]
    album = audit_records(records, policy=Policy()).albums[0]
    assert album.composers.value == (
        "2 of 3 tracks: 'Max Reger (1873 - 1916) ' [invalid_person_name]",
        "1 of 3 tracks: 'Franz Liszt (1811- 1886)' [invalid_lifespan]",
    )


def test_a_clean_album_has_an_empty_digest(snapshot_cases: dict[str, Any]) -> None:
    album = audit_records(album_records(snapshot_cases, 4)).albums[0]
    assert album.composers.value == ()
    assert album.composers.passed


def test_the_digest_never_fails_an_album_on_its_own(
    snapshot_cases: dict[str, Any],
) -> None:
    """It reports what the tracks already reported, so it cannot flip a verdict."""
    records = album_records(snapshot_cases, 4)
    for record in records:
        record["tags"]["\xa9wrt"] = ["Max Reger (1873 - 1916) "]
        record["tags"]["\xa9nam"] = ["Reger: Clarinet Quintet, Op.146 - 1. Movement"]
    album = audit_records(records, policy=Policy()).albums[0]
    # The digest has something to say, but is not itself a failure.
    assert album.composers.value
    assert album.composers.passed
    # The album fails because its tracks failed, which is where the fault lives.
    assert not album.passed
    assert album.inputs.status == "blocked"


def test_the_digest_is_available_on_a_blocked_album(
    snapshot_cases: dict[str, Any],
) -> None:
    """A blocked album is otherwise silent; the digest is what explains it."""
    records = album_records(snapshot_cases, 2)
    for record in records:
        record["tags"]["\xa9wrt"] = ["G.Frescobaldi"]
        record["tags"]["\xa9nam"] = ["Frescobaldi: Clarinet Quintet, Op.1 - 1. Movement"]
    album = audit_records(records, policy=Policy()).albums[0]
    assert album.inputs.status == "blocked"
    assert album.composers.value == ("2 of 2 tracks: 'G.Frescobaldi' [missing_lifespan]",)


def test_a_blocked_track_contributes_no_credit_to_the_digest(
    snapshot_cases: dict[str, Any],
) -> None:
    """A track whose composer tag is absent has no credit to describe."""
    records = album_records(snapshot_cases, 2)
    for record in records:
        record["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Movement"]
    records[0]["tags"]["\xa9wrt"] = ["G.Frescobaldi"]
    del records[1]["tags"]["\xa9wrt"]
    album = audit_records(records, policy=Policy()).albums[0]
    # Only the track with a readable credit is counted.
    assert album.composers.value == ("1 of 2 tracks: 'G.Frescobaldi' [missing_lifespan]",)


def test_the_digest_appears_in_the_json_report(snapshot_cases: dict[str, Any]) -> None:
    records = album_records(snapshot_cases, 2)
    for record in records:
        record["tags"]["\xa9wrt"] = ["G.Frescobaldi"]
        record["tags"]["\xa9nam"] = ["Frescobaldi: Clarinet Quintet, Op.1 - 1. Movement"]
    payload = json.loads(json.dumps(audit_records(records).to_dict()))
    assert payload["albums"][0]["composer_faults"] == [
        "2 of 2 tracks: 'G.Frescobaldi' [missing_lifespan]"
    ]
    assert payload["albums"][0]["checks"]["composers"] == "passed"


# ---------------------------------------------------------------------------
# A track can hold more than one movement, and a movement can be divided.
#
# Both are written into the title and both were read as faults:
#   * a work issued whole on one track names every movement, and the movements
#     were taken for competing cuts ("ambiguous_movement");
#   * a divided movement carries a letter, and the letter was left inside the
#     movement's name because only a bare number was recognized.
# ---------------------------------------------------------------------------


def test_a_divided_movement_keeps_its_letter_out_of_the_name() -> None:
    title = parse_title("Partita for Solo Violin No.1 in B Minor, BWV 1002 - 1a. Allemanda")
    assert title.work == "Partita for Solo Violin No.1 in B Minor, BWV 1002"
    assert title.movement_number == 1
    assert title.movement_title == "Allemanda"
    assert title.movements[0].part == "a"


def test_a_missing_space_after_the_dot_does_not_change_the_reading() -> None:
    """'4b.Trio I' is the same division as '4b. Trio I'."""
    title = parse_title("Brandenburg Concerto No.1 in F Major, BWV 1046 - 4b.Trio I")
    assert title.movement_number == 4
    assert title.movement_title == "Trio I"
    assert title.movements[0].part == "b"


def test_a_trailing_dash_marks_a_division_that_runs_on() -> None:
    """'5a. Polonaise -' flows into '5b. Double', on this or the next track."""
    title = parse_title("Orchestral Suite No.2 in B Minor, BWV 1067 - 5a. Polonaise -")
    movement = title.movements[0]
    assert movement.continues and movement.title == "Polonaise"
    # A division that does not run on says so by its lack of a dash.
    plain = parse_title("Orchestral Suite No.2 in B Minor, BWV 1067 - 5b. Double")
    assert not plain.movements[0].continues


def test_the_letters_of_a_work_form_its_own_numbering() -> None:
    """A set of variations divides one movement, and the letters say how.

    The title never records the movement number, so none is invented.
    """
    title = parse_title(
        "12 Variations on the French Song 'Ah, vous dirai-je maman' in C Major, K.265"
        " - a. Thema - b. Variation 1 - c. Variation 2"
    )
    assert title.work.endswith("K.265")
    assert [movement.part for movement in title.movements] == ["a", "b", "c"]
    assert all(movement.number is None for movement in title.movements)
    assert title.movement_number is None
    assert [movement.title for movement in title.movements] == [
        "Thema",
        "Variation 1",
        "Variation 2",
    ]


def test_letters_that_do_not_run_from_a_are_not_a_division_list() -> None:
    """Only a run from 'a' is a work's own numbering; anything else is left alone."""
    title = parse_title("Work, Op.1 - c. Third - d. Fourth", ("Op.",))
    assert title.movements == ()


def test_a_title_listing_movements_out_of_order_is_reported() -> None:
    with pytest.raises(ParseError) as captured:
        parse_title("Brandenburg Concerto No.4 in G Major, BWV 1049 - 3. Presto - 2. Andante")
    assert captured.value.code == "ambiguous_movement"


def test_a_title_naming_one_movement_twice_is_reported() -> None:
    with pytest.raises(ParseError) as captured:
        parse_title("Guitar Quintet No.4 in D Major, G.448 - 3. Grave - 3. Fandango")
    assert captured.value.code == "ambiguous_movement"


def test_divided_movements_gathered_from_separate_tracks_are_not_repeats() -> None:
    """Movement four divided into four parts is four claims, not one repeat.

    The parts sit on separate tracks, so the claims are gathered from the whole
    work before they are judged.
    """
    claims = ((4, "a"), (4, "b"), (4, "c"), (4, "d"))
    assert movement_duplicate_fault(claims) is None
    assert movement_fault(claims) is None


def test_one_part_of_a_movement_named_twice_is_a_repeat() -> None:
    claims = ((4, "a"), (4, "a"))
    assert movement_duplicate_fault(claims) is not None


def test_a_movement_number_twice_without_a_division_is_a_repeat() -> None:
    claims = ((5, None), (5, None))
    assert movement_duplicate_fault(claims) is not None


def test_a_work_must_start_at_its_first_movement() -> None:
    """Judged over a whole work, so a run beginning at three is incomplete."""
    claims = ((3, None), (4, None))
    assert movement_fault(claims, first=1) is not None
    # A single track holding movement five says nothing about the earlier ones.
    assert movement_fault(((5, "a"),)) is None


def test_the_whole_work_is_continuous_when_one_track_lists_its_movements(
    snapshot_cases: dict[str, Any],
) -> None:
    """A work on one track is complete by itself, not a missing number."""
    records = album_records(snapshot_cases, 1)
    record = records[0]
    record["tags"]["\xa9nam"] = [
        "Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Allegro - 2. Adagio - 3. Andante"
    ]
    album = audit_records(records).albums[0]
    assert album.continuity.passed, album.continuity.diagnostics


def test_movements_on_one_track_followed_by_the_next_track_is_continuous(
    snapshot_cases: dict[str, Any],
) -> None:
    """A title's movements are the work's movements, so the run simply goes on."""
    records = album_records(snapshot_cases, 2)
    records[0]["tags"]["\xa9nam"] = [
        "Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Allegro - 2. Adagio"
    ]
    records[1]["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - 3. Andante"]
    album = audit_records(records).albums[0]
    assert album.continuity.passed, album.continuity.diagnostics


def test_a_movement_named_twice_across_tracks_is_a_repeat(
    snapshot_cases: dict[str, Any],
) -> None:
    records = album_records(snapshot_cases, 2)
    for record in records:
        record["tags"]["\xa9nam"] = ["Brahms: Clarinet Quintet in B Minor, Op.115 - 3. Andante"]
    album = audit_records(records).albums[0]
    assert album.continuity.diagnostics[0].code == "duplicate_movement"


def test_a_divided_movement_split_across_tracks_is_not_a_repeat(
    snapshot_cases: dict[str, Any],
) -> None:
    """Four parts of movement four are four claims, and none of them repeats.

    The whole work is present: movements one to three whole, then movement four
    divided. It is continuous, and the divided movement is not a repeat of
    itself just because its number appears four times.
    """
    records = album_records(snapshot_cases, 5)
    titles = (
        "Brahms: Clarinet Quintet in B Minor, Op.115 - 1. Allegro",
        "Brahms: Clarinet Quintet in B Minor, Op.115 - 2. Adagio",
        "Brahms: Clarinet Quintet in B Minor, Op.115 - 3. Andante",
        "Brahms: Clarinet Quintet in B Minor, Op.115 - 4a. Tema: Allegro",
        "Brahms: Clarinet Quintet in B Minor, Op.115 - 4b. Variation 1",
    )
    for record, title in zip(records, titles, strict=True):
        record["tags"]["\xa9nam"] = [title]
    album = audit_records(records).albums[0]
    assert album.continuity.passed, album.continuity.diagnostics


def test_a_divided_movement_does_not_excuse_a_missing_opening(
    snapshot_cases: dict[str, Any],
) -> None:
    """Only the division is excused, not the work's missing first movement."""
    records = album_records(snapshot_cases, 2)
    records[0]["tags"]["\xa9nam"] = [
        "Brahms: Clarinet Quintet in B Minor, Op.115 - 4a. Tema: Allegro"
    ]
    records[1]["tags"]["\xa9nam"] = [
        "Brahms: Clarinet Quintet in B Minor, Op.115 - 4b. Variation 1"
    ]
    album = audit_records(records).albums[0]
    assert album.continuity.diagnostics[0].code == "movement_continuity"


# ---------------------------------------------------------------------------
# The legal album-name forms
#
# The user accepts several ways of naming an album, and a title is legal when it
# satisfies any one of them. These tests pin one case per form, so the check
# cannot drift into accepting only the form the audit itself writes.
# ---------------------------------------------------------------------------


def test_flat_form_names_every_work() -> None:
    """Form 1: with few works the title lists them all."""
    policy = Policy()
    works = (
        parse_work(
            parse_title("Brahms: Clarinet Quintet in B Minor, Op.115"), _brahms(policy), policy
        ),
        parse_work(parse_title("Mozart: String Quartet No.15, K.421"), _mozart(policy), policy),
    )
    listing = ", ".join(work.label for work in works)
    from tag_muse.audit import name_fault

    assert name_fault(works, listing, policy) is None


def _brahms(policy: Policy) -> Person:
    return parse_person("Johannes Brahms (1833 - 1897)", policy)


def _mozart(policy: Policy) -> Person:
    return parse_person("Wolfgang Amadeus Mozart (1756 - 1791)", policy)


def test_counted_form_uses_the_type_plural() -> None:
    """Form 2: works of one type are counted, and the type is pluralised."""
    policy = Policy()
    works = tuple(
        parse_work(
            parse_title(f"Brahms: Clarinet Quintet No.{number} in B Minor, Op.{number}"),
            _brahms(policy),
            policy,
        )
        for number in (1, 2)
    )
    from tag_muse.audit import name_fault

    assert works[0].type_name == "Clarinet Quintet"
    assert name_fault(works, "2 Clarinet Quintets", policy) is None


def test_italian_plural_is_a_legal_count() -> None:
    """The Italian plurals the user named are accepted alongside the English."""
    policy = Policy()
    concertos = tuple(
        parse_work(
            parse_title(f"Vivaldi: Concerto No.{number} for Violin, RV {number}"),
            parse_person("Antonio Lucio Vivaldi (1678 - 1741)", policy),
            policy,
        )
        for number in (1, 2)
    )
    from tag_muse.audit import name_fault

    assert name_fault(concertos, "2 Concerti", policy) is None
    assert name_fault(concertos, "2 Concertos", policy) is None
    # A group of one is not a group.
    assert name_fault(concertos, "1 Concerto", policy) is not None


def test_from_form_without_a_number_keeps_its_commas() -> None:
    """Form 3: a counted group may name its source, and then carries no comma.

    The source itself may contain a comma, so the listing is cut only where a
    comma is followed by a number. Cutting on every comma would split the source
    into two segments and reject a title that is correct.
    """
    policy = Policy()
    preludes = tuple(
        parse_work(
            parse_title(f"Bach: Prelude and Fugue No.{number} in C Major, BWV {number}"),
            parse_person("Johann Sebastian Bach (1685 - 1750)", policy),
            policy,
        )
        for number in (1, 2)
    )
    from tag_muse.audit import name_fault

    listing = (
        "2 Preludes and Fugues from The Well-Tempered Clavier Book I, "
        "The Well-Tempered Clavier Book II"
    )
    assert name_fault(preludes, listing, policy) is None


def test_a_numbered_from_group_carries_a_catalogue_not_a_comma() -> None:
    """With a number the group names the catalogue, and the comma would break it."""
    policy = Policy()
    pieces = tuple(
        parse_work(
            parse_title(f"Brahms: Piano Piece No.{number}, Op.76 No.{number}"),
            _brahms(policy),
            policy,
        )
        for number in (1, 2, 3, 4)
    )
    from tag_muse.audit import name_fault

    assert name_fault(pieces, "4 Piano Pieces from Op.76", policy) is None


def test_a_complete_set_may_be_named_by_its_own_name() -> None:
    """Form 4: a whole set is titled by the set's name, not by an enumeration."""
    policy = Policy()
    works = tuple(
        parse_work(
            parse_title(f"Bach: Chorale Prelude No.{number} from Das Orgel-Büchlein, BWV {number}"),
            parse_person("Johann Sebastian Bach (1685 - 1750)", policy),
            policy,
        )
        for number in (1, 2, 3)
    )
    from tag_muse.audit import name_fault

    assert name_fault(works, "Little Organ Book", policy) is None


def test_a_title_that_accounts_for_no_work_is_rejected() -> None:
    """A name matching none of the forms is reported against the segment."""
    policy = Policy()
    works = tuple(
        parse_work(
            parse_title(f"Brahms: Clarinet Quintet No.{number} in B Minor, Op.{number}"),
            _brahms(policy),
            policy,
        )
        for number in (1, 2)
    )
    from tag_muse.audit import name_fault

    fault = name_fault(works, "Some Other Album", policy)
    assert fault is not None and "Some Other Album" in fault


def test_a_title_that_drops_a_work_is_rejected() -> None:
    """Counting one work of two leaves the other unaccounted for."""
    policy = Policy()
    works = tuple(
        parse_work(
            parse_title(f"Brahms: Clarinet Quintet No.{number} in B Minor, Op.{number}"),
            _brahms(policy),
            policy,
        )
        for number in (1, 2)
    )
    from tag_muse.audit import name_fault

    fault = name_fault(works, "Clarinet Quintet No.1", policy)
    assert fault is not None and "not named" in fault


def test_type_names_are_derived_from_the_work_label() -> None:
    """The count term is the type, with the work's own detail removed."""
    from tag_muse.rules.family import work_type_name

    cases = (
        ("Piano Sonata No.14 in C-sharp Minor 'Moonlight', Op.27 No.2", "Piano Sonata"),
        ("Violin Concerto No.2 in E Major, BWV 1042", "Violin Concerto"),
        ("Concerto for 2 Violins, Strings and Basso Continuo", "Concerto"),
        ("String Quartet No.1 in E-flat Major, Op.12; MWV R: 25", "String Quartet"),
        ("Clarinet Quintet in B Minor, Op.115", "Clarinet Quintet"),
    )
    for body, expected in cases:
        assert work_type_name(body) == expected, body


def test_plural_forms_cover_english_italian_and_compounds() -> None:
    """A type takes the plural the library writes, and either of two is legal."""
    policy = Policy()
    assert policy.type_plurals("Piano Sonata") == ("Piano Sonatas",)
    assert policy.type_plurals("Concerto") == ("Concertos", "Concerti")
    assert policy.type_plurals("Concerto Grosso") == ("Concerto Grossos", "Concerto Grossi")
    assert policy.type_plurals("Intermezzo") == ("Intermezzos", "Intermezzi")
    # A compound pluralises both words, never the joining word.
    assert policy.type_plurals("Prelude and Fugue") == ("Preludes and Fugues",)
    # A loanword does not take the Italian ending.
    assert policy.type_plurals("Piano Trio") == ("Piano Trios",)
