from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

PartKind = Literal["instrument", "voice", "collective"]
PerformerKind = Literal["person", "ensemble"]


class ScoringError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ScoringPart:
    atom: str
    kind: PartKind
    count: int
    source: str

    def __post_init__(self) -> None:
        if not self.atom or self.kind not in ("instrument", "voice", "collective"):
            raise ValueError("A scoring part needs a valid atom and kind.")
        if type(self.count) is not int or self.count < 1:
            raise ValueError("A scoring part count must be a positive integer.")


@dataclass(frozen=True)
class PerformerAssignment:
    names: tuple[str, ...]
    kinds: tuple[PerformerKind, ...]
    conductor_count: int


def _split_terms(text: str) -> tuple[str, ...]:
    terms: list[str] = []
    depth = start = offset = 0
    separators = (", and ", ", ", " and ")
    while offset < len(text):
        character = text[offset]
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth < 0:
                raise ScoringError("invalid_scoring_syntax", f"Unbalanced parentheses: {text!r}")
        separator = next(
            (item for item in separators if depth == 0 and text.startswith(item, offset)), None
        )
        if separator is not None:
            terms.append(text[start:offset])
            offset += len(separator)
            start = offset
        else:
            offset += 1
    if depth:
        raise ScoringError("invalid_scoring_syntax", f"Unbalanced parentheses: {text!r}")
    terms.append(text[start:])
    if any(not term for term in terms):
        raise ScoringError("invalid_scoring_syntax", f"Empty instrumentation term: {text!r}")
    return tuple(terms)


_VALID_PART_KINDS = frozenset(("instrument", "voice", "collective"))
_CHOIR_ANNOTATION = re.compile(r"([^()]+) \((.*)\)")
_CHOIR_VOICES = re.compile(r"[SATB]+(?: and [SATB]+)*")
_FOUR_HANDS = re.compile(r"(.+) Four Hands")
_NUMBERED_TERM = re.compile(r"([+-]?[0-9]+) (.+)")


def parse_instrumentation(
    text: str,
    *,
    kinds: Mapping[str, PartKind],
    aliases: Mapping[str, str] | None = None,
    keyboard_atoms: Collection[str] = (),
    choir_atoms: Collection[str] = (),
) -> tuple[ScoringPart, ...]:
    aliases = {} if aliases is None else aliases
    if aliases and not set(aliases.values()).issubset(kinds):
        raise ValueError("Every configured alias must refer directly to a known atom.")
    if not set(kinds.values()).issubset(_VALID_PART_KINDS):
        raise ValueError("Invalid configured scoring kind.")
    if any(kinds.get(atom) != "instrument" for atom in keyboard_atoms):
        raise ValueError("Keyboard atoms must be configured instruments.")
    if any(kinds.get(atom) != "collective" for atom in choir_atoms):
        raise ValueError("Choir atoms must be configured collectives.")

    def part(atom: str, count: int, source: str) -> ScoringPart:
        canonical = aliases.get(atom, atom)
        if canonical not in kinds:
            raise ScoringError("unknown_scoring_atom", f"Unknown scoring atom: {atom!r}")
        if count < 1:
            raise ScoringError("invalid_quantity", f"Expected a positive quantity: {source!r}")
        return ScoringPart(canonical, kinds[canonical], count, source)

    def parse_term(term: str) -> tuple[ScoringPart, ...]:
        annotation = _CHOIR_ANNOTATION.fullmatch(term)
        if annotation is not None:
            base, voices = annotation.groups()
            parsed = parse_term(base)
            if (
                _CHOIR_VOICES.fullmatch(voices) is None
                or any(item.atom not in choir_atoms for item in parsed)
                or sum(item.count for item in parsed) != len(voices.split(" and "))
            ):
                raise ScoringError(
                    "invalid_choir_distribution", f"Unsupported choir distribution: {term!r}"
                )
            return tuple(replace(item, source=term) for item in parsed)
        hands = _FOUR_HANDS.fullmatch(term)
        if hands is not None and hands[1] in keyboard_atoms:
            return (part(hands[1], 2, term),)
        numbered = _NUMBERED_TERM.fullmatch(term)
        if numbered is not None:
            return (part(numbered[2], int(numbered[1]), term),)
        return (part(term, 1, term),)

    return tuple(item for term in _split_terms(text) for item in parse_term(term))


def match_performers(
    scoring: Sequence[ScoringPart],
    performers: Sequence[str],
    *,
    min_conductors: int = 0,
    max_conductors: int | None = None,
    allow_instrumental_ensemble_credit: bool = False,
    ensemble_pools: Sequence[Collection[str]] = (),
    kind_hints: Mapping[str, PerformerKind] | None = None,
) -> PerformerAssignment:
    if min_conductors < 0 or (max_conductors is not None and max_conductors < min_conductors):
        raise ValueError("Invalid conductor bounds.")
    if isinstance(performers, str):
        raise TypeError("Performers must be a sequence of names, not an unsplit string.")
    if not scoring:
        raise ScoringError("missing_scoring", "Cannot infer performer types without scoring.")
    if any(not name for name in performers):
        raise ScoringError("empty_performer", "Performer names must not be empty.")
    instruments = sum(part.count for part in scoring if part.kind == "instrument")
    voices = sum(part.count for part in scoring if part.kind == "voice")
    collectives = sum(part.count for part in scoring if part.kind == "collective")
    limit = collectives if max_conductors is None else min(collectives, max_conductors)
    names = tuple(performers)
    person_kind: PerformerKind = "person"
    ensemble_kind: PerformerKind = "ensemble"
    candidates: list[PerformerAssignment] = []
    conductors = len(names) - instruments - voices
    if min_conductors <= conductors <= limit:
        candidates.append(PerformerAssignment(names, (person_kind,) * len(names), conductors))
    if allow_instrumental_ensemble_credit and collectives == 0 and min_conductors == 0:
        pools: tuple[Collection[str] | None, ...] = (None, *ensemble_pools)
        for pool in pools:
            covered = sum(
                part.count
                for part in scoring
                if part.kind == "instrument" and (pool is None or part.atom in pool)
            )
            remaining = instruments - covered + voices
            if covered < 2 or len(names) != remaining + 1:
                continue
            for position in range(len(names)):
                candidates.append(
                    PerformerAssignment(
                        names,
                        (person_kind,) * position
                        + (ensemble_kind,)
                        + (person_kind,) * (remaining - position),
                        0,
                    )
                )
    hints = {} if kind_hints is None else kind_hints
    if any(kind not in ("person", "ensemble") for kind in hints.values()):
        raise ValueError("Invalid configured performer kind hint.")
    candidates = list(
        {
            candidate.kinds: candidate
            for candidate in candidates
            if all(
                name not in hints or hints[name] == kind
                for name, kind in zip(names, candidate.kinds, strict=True)
            )
        }.values()
    )
    if not candidates:
        raise ScoringError(
            "artist_count_mismatch", "Artist count does not fit the configured scoring policy."
        )
    if len(candidates) != 1:
        raise ScoringError(
            "ambiguous_performer_types",
            "Cannot determine the order of person and ensemble credits.",
        )
    return candidates[0]
