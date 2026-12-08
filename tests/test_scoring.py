from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from tag_muse.scoring import (
    PartKind,
    ScoringError,
    match_performers,
    parse_instrumentation,
)

KINDS: dict[str, PartKind] = {
    "Piano": "instrument",
    "Violin": "instrument",
    "Viola": "instrument",
    "Cello": "instrument",
    "Flute": "instrument",
    "Oboe": "instrument",
    "Bassoon": "instrument",
    "Voice": "voice",
    "Soprano": "voice",
    "Orchestra": "collective",
    "Choir": "collective",
    "Mixed Chorus": "collective",
}
ALIASES = {
    "Violins": "Violin",
    "Flutes": "Flute",
    "Voices": "Voice",
    "Choirs": "Choir",
    "Mixed Choruses": "Mixed Chorus",
}


def scoring(text: str) -> tuple[tuple[str, int], ...]:
    return tuple(
        (part.atom, part.count)
        for part in parse_instrumentation(
            text,
            kinds=KINDS,
            aliases=ALIASES,
            keyboard_atoms=("Piano",),
            choir_atoms=("Choir", "Mixed Chorus"),
        )
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2 Violins, Viola and Cello", (("Violin", 2), ("Viola", 1), ("Cello", 1))),
        (
            "5 Voices, 2 Mixed Choruses and Orchestra",
            (("Voice", 5), ("Mixed Chorus", 2), ("Orchestra", 1)),
        ),
        ("2 Flutes, Oboe, and Bassoon", (("Flute", 2), ("Oboe", 1), ("Bassoon", 1))),
        ("2 Choirs (SATB and SATB)", (("Choir", 2),)),
        ("Piano Four Hands", (("Piano", 2),)),
        ("1000000000 Violins", (("Violin", 1000000000),)),
    ],
)
def test_compositional_scoring(text: str, expected: tuple[tuple[str, int], ...]) -> None:
    assert scoring(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Piano and ",
        "Piano, , Violin",
        "2 Choirs (SATB and SATB",
        "2 Choirs SATB)",
        "0 Violins",
        "-1 Voices",
        "Trumpents",
        "2 Choirs (SATB)",
        "Piano (SATB)",
        "piano",
        " Piano",
    ],
)
def test_invalid_scoring_is_not_partially_accepted(text: str) -> None:
    with pytest.raises(ScoringError):
        scoring(text)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("0 Violins", "invalid_quantity"),
        ("-1 Voices", "invalid_quantity"),
        ("Trumpents", "unknown_scoring_atom"),
        ("2 Choirs (SATB)", "invalid_choir_distribution"),
        ("Piano (SATB)", "invalid_choir_distribution"),
        ("Piano and ", "invalid_scoring_syntax"),
        ("Piano, , Violin", "invalid_scoring_syntax"),
        ("2 Choirs (SATB and SATB", "invalid_scoring_syntax"),
    ],
)
def test_invalid_scoring_emits_correct_code(text: str, code: str) -> None:
    with pytest.raises(ScoringError) as captured:
        scoring(text)
    assert captured.value.code == code, f"Expected '{code}', got '{captured.value.code}'"


def test_unknown_atom_reports_code_and_original_word() -> None:
    with pytest.raises(ScoringError, match="Trumpents") as captured:
        scoring("Piano and Trumpents")
    assert captured.value.code == "unknown_scoring_atom"


def test_configuration_errors_are_not_data_errors() -> None:
    with pytest.raises(ValueError) as captured:
        parse_instrumentation("Piano", kinds=KINDS, aliases={"Pianos": "Missing"})
    assert not isinstance(captured.value, ScoringError)


@pytest.mark.parametrize(("attribute", "replacement"), [("count", 10), ("source", "changed")])
def test_results_are_immutable_and_preserve_original_terms(
    attribute: str, replacement: int | str
) -> None:
    parts = parse_instrumentation(
        "2 Choirs (SATB and SATB)", kinds=KINDS, aliases=ALIASES, choir_atoms=("Choir",)
    )
    assert parts[0].source == "2 Choirs (SATB and SATB)"
    with pytest.raises(FrozenInstanceError):
        setattr(parts[0], attribute, replacement)


def test_quartet_can_be_flat_or_explicitly_grouped() -> None:
    parts = parse_instrumentation("2 Violins, Viola and Cello", kinds=KINDS, aliases=ALIASES)
    people = ["One", "Two", "Three", "Four"]
    assert match_performers(parts, people).kinds == ("person",) * 4
    with pytest.raises(ScoringError):
        match_performers(parts, ["Alban Berg Quartett"])
    assignment = match_performers(
        parts, ["Alban Berg Quartett"], allow_instrumental_ensemble_credit=True
    )
    assert assignment.kinds == ("ensemble",)
    assert assignment.names == ("Alban Berg Quartett",)
    with pytest.raises(ScoringError) as captured:
        match_performers(parts, ["One", "Two"], allow_instrumental_ensemble_credit=True)
    assert captured.value.code == "artist_count_mismatch"


def test_conductor_bounds_are_explicit() -> None:
    parts = parse_instrumentation("Piano and Orchestra", kinds=KINDS)
    assert match_performers(parts, ["Soloist"]).conductor_count == 0
    assert match_performers(parts, ["Soloist", "Conductor"]).conductor_count == 1
    with pytest.raises(ScoringError):
        match_performers(parts, ["Soloist"], min_conductors=1)
    with pytest.raises(ScoringError):
        match_performers(parts, ["Soloist", "Conductor"], max_conductors=0)
    with pytest.raises(ValueError):
        match_performers(parts, [], min_conductors=2, max_conductors=1)


@pytest.mark.parametrize("count", [0, 1, 2])
def test_no_shared_or_separate_choir_conductors(count: int) -> None:
    parts = parse_instrumentation("2 Choirs", kinds=KINDS, aliases=ALIASES)
    assignment = match_performers(parts, [f"Conductor {index}" for index in range(count)])
    assert assignment.conductor_count == count
    assert assignment.kinds == ("person",) * count


def test_mixed_person_and_ensemble_order_is_not_guessed() -> None:
    parts = parse_instrumentation("Soprano, Violin and Piano", kinds=KINDS)
    with pytest.raises(ScoringError) as captured:
        match_performers(parts, ["One", "Two"], allow_instrumental_ensemble_credit=True)
    assert captured.value.code == "ambiguous_performer_types"


def test_missing_scoring_empty_names_and_unsplit_artist_are_distinct() -> None:
    with pytest.raises(ScoringError) as captured:
        match_performers((), [])
    assert captured.value.code == "missing_scoring"
    parts = parse_instrumentation("Piano", kinds=KINDS)
    with pytest.raises(ScoringError) as captured:
        match_performers(parts, [""])
    assert captured.value.code == "empty_performer"
    with pytest.raises(TypeError):
        match_performers(parts, "Alfred Brendel")


def test_instrument_pool_and_explicit_type_hint_resolve_mixed_credit() -> None:
    kinds = {**KINDS, "Clarinet": "instrument"}
    parts = parse_instrumentation(
        "Clarinet, 2 Violins, Viola and Cello", kinds=kinds, aliases=ALIASES
    )
    with pytest.raises(ScoringError):
        match_performers(
            parts,
            ["Ivan Mozgovenko", "Borodin Quartet"],
            allow_instrumental_ensemble_credit=True,
        )
    assignment = match_performers(
        parts,
        ["Ivan Mozgovenko", "Borodin Quartet"],
        allow_instrumental_ensemble_credit=True,
        ensemble_pools=(("Violin", "Viola", "Cello"),),
        kind_hints={"Borodin Quartet": "ensemble"},
    )
    assert assignment.kinds == ("person", "ensemble")


def test_type_hints_do_not_silently_discard_inconsistent_credits() -> None:
    parts = parse_instrumentation("Piano", kinds=KINDS)
    with pytest.raises(ScoringError):
        match_performers(parts, ["A Group"], kind_hints={"A Group": "ensemble"})


def test_no_candidates_raises_artist_count_mismatch() -> None:
    parts = parse_instrumentation("2 Violins, Viola and Cello", kinds=KINDS, aliases=ALIASES)
    with pytest.raises(ScoringError) as captured:
        match_performers(parts, ["One", "Two"])
    assert captured.value.code == "artist_count_mismatch"


def test_negative_quantity_starting_subterm_is_not_allowed() -> None:
    with pytest.raises(ScoringError) as captured:
        scoring("-1 Violins")
    assert captured.value.code == "invalid_quantity"


def test_invalid_kind_hint_raises_value_error_not_scoring_error() -> None:
    parts = parse_instrumentation("Piano", kinds=KINDS)
    with pytest.raises(ValueError):
        match_performers(parts, ["One"], kind_hints={"One": "choir"})  # type: ignore[dict-item]
