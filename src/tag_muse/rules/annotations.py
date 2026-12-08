"""Annotation rules for parenthesized work-body suffixes.

Each rule matches a parenthesized annotation like "(librettist: X)"
and extracts structured fields for the Work dataclass.
"""

from __future__ import annotations

import re
from typing import Any

from tag_muse.rules.base import CallableRule, ParseError, RegexRule, RuleRegistry

# Regex to detect known annotation prefixes followed by empty/nothing
_EMPTY_VALUE_PATTERN = re.compile(
    r"^(?:librettist:|completed by|transcribed for|transcribed by|"
    r"arranged (?:for|from|after|by)|arrangement of|"
    r"(?:arranged|adapted|interpolated|rearranged|orchestrated|realised|"
    r"realized|reconstructed|transcribed|transcription of) by|"
    r"first version|second version|\d{4} version"
    r")\s*$"
)

# Verbs that describe reshaping an existing work for different forces. They are
# alternatives to "arranged" and share its extraction shape; the verb is kept
# only so the label can say what actually happened.
_ARRANGEMENT_VERBS = (
    r"(?:arranged|adapted|interpolated|rearranged|orchestrated|realised|"
    r"realized|reconstructed|instrumented|instrumentated)"
)


# ---------------------------------------------------------------------------
# Annotation rules — matched against content inside parentheses
# Priority order: most specific first
# ---------------------------------------------------------------------------


def _make_annotation_registry() -> RuleRegistry:
    registry = RuleRegistry("annotation")

    # Priority 0: excerpt suffix (square brackets, handled earlier, not a parenthesized rule)
    # Priority 1: most specific patterns

    registry.add(
        RegexRule(
            name="librettist",
            pattern=r"librettist: (.+)",
            priority=1,
            extraction_map={"kind": "librettist", "text_author": 1},
        )
    )

    registry.add(
        RegexRule(
            name="completed",
            pattern=r"completed by (.+)",
            priority=2,
            extraction_map={"kind": "completed", "completed_by": 1},
        )
    )

    # transcribed: supports 'for X from Y by Z', 'for X by Y', 'from X by Y', 'by X'
    # Priority order: most-specific pattern first (for_from > for > from > by)
    registry.add(
        RegexRule(
            name="transcribed_for_from",
            pattern=r"transcribed for (.+?) from (.+) by (.+)",
            priority=2,
            extraction_map={
                "kind": "transcribed",
                "arrangement_verb": "transcribed",
                "arrangement_target": 1,
                "arrangement_source": 2,
                "arranger": 3,
            },
        )
    )

    registry.add(
        RegexRule(
            name="transcribed",
            pattern=r"transcribed for (.+) by (.+)",
            priority=3,
            extraction_map={
                "kind": "transcribed",
                "arrangement_target": 1,
                "arranger": 2,
            },
        )
    )

    registry.add(
        RegexRule(
            name="transcribed_from",
            pattern=r"transcribed from (.+) by (.+)",
            priority=3,
            extraction_map={
                "kind": "transcribed",
                "arrangement_verb": "transcribed",
                "arrangement_source": 1,
                "arranger": 2,
            },
        )
    )

    registry.add(
        RegexRule(
            name="transcribed_by",
            pattern=r"transcribed by (.+)",
            priority=4,
            extraction_map={
                "kind": "transcribed",
                "arranger": 1,
            },
        )
    )

    # arrangement_of: composer's own adaptation of a work (e.g. CPE Bach)
    # "arrangement of X" — no arranger implied (it's the composer). When a
    # trailing "by Y" is present the arranger is named after all, so those forms
    # are matched first and the source never absorbs the arranger.
    registry.add(
        RegexRule(
            name="arrangement_of_for_by",
            pattern=r"arrangement of (.+?) for (.+) by (.+)",
            priority=2,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": "arranged",
                "arrangement_source": 1,
                "arrangement_target": 2,
                "arranger": 3,
            },
        )
    )

    registry.add(
        RegexRule(
            name="arrangement_of_by",
            pattern=r"arrangement of (.+?) by (.+)",
            priority=2,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": "arranged",
                "arrangement_source": 1,
                "arranger": 2,
            },
        )
    )

    registry.add(
        RegexRule(
            name="arrangement_of",
            pattern=r"arrangement of (.+)",
            priority=3,
            extraction_map={
                "kind": "arrangement_of",
                "arrangement_verb": "arranged",
                "arrangement_source": 1,
            },
        )
    )

    # --- Same verb family, different wording -----------------------------------
    # "arranged" is only the most common verb. Real tags also say interpolated,
    # rearranged, adapted, orchestrated, realised. They describe the same fact
    # (an existing work reshaped for other forces), so they share the
    # "arrangement" kind and only differ in the verb kept for the label.
    # A leading qualifier ("loosely adapted from ...") is preserved as written
    # by leaving it out of the verb group and reusing the raw prefix.
    registry.add(
        RegexRule(
            name="arrangement_verb_from_by",
            pattern=(
                r"(?:(loosely|possibly) )?(" + _ARRANGEMENT_VERBS + r") for (.+?) from (.+) by (.+)"
            ),
            priority=2,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": 2,
                "arrangement_target": 3,
                "arrangement_source": 4,
                "arranger": 5,
            },
        )
    )

    registry.add(
        RegexRule(
            name="arrangement_with_arranger",
            pattern=(
                r"(?:(loosely|possibly) )?("
                + _ARRANGEMENT_VERBS
                + r") (from|after|for) (.+?) by (.+)"
            ),
            priority=4,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": 2,
                "arrangement_mode": 3,
                "arrangement_source": 4,
                "arranger": 5,
            },
        )
    )

    # "arranged for X by Y" where the tag adds a remark after the arranger:
    # "arranged for 2 Pianos by Hans-Peter Stenzl, played on two historical
    # instruments by Bachmann respectively Streichers". The first person after
    # the target is the arranger; the rest is a performance note, kept as a
    # source note rather than being read as a second arranger.
    registry.add(
        RegexRule(
            name="arrangement_for_by_with_note",
            pattern=r"(" + _ARRANGEMENT_VERBS + r") for (.+?) by ([^,]+), (.+)",
            priority=3,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": 1,
                "arrangement_target": 2,
                "arranger": 3,
                "source_note": 4,
            },
        )
    )

    # arrangement without explicit arranger: "arranged from X" / "arranged for X"
    registry.add(
        RegexRule(
            name="arrangement_no_arranger",
            pattern=r"(?:(loosely|possibly) )?(" + _ARRANGEMENT_VERBS + r") (from|after|for) (.+)",
            priority=5,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": 2,
                "arrangement_mode": 3,
                "arrangement_source": 4,
            },
        )
    )

    # arrangement with arranger only: "arranged by X" (no source/mode)
    registry.add(
        RegexRule(
            name="arranged_by_only",
            pattern=r"(?:(loosely|possibly) )?(" + _ARRANGEMENT_VERBS + r") by (.+)",
            priority=5,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": 2,
                "arranger": 3,
            },
        )
    )

    # Verb as a noun phrase: "rearranged version by X", "transcription of X"
    registry.add(
        RegexRule(
            name="version_by",
            pattern=r"(?:rearranged|revised|edited) version by (.+)",
            priority=5,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": "rearranged",
                "arranger": 1,
            },
        )
    )

    # "transcription of X" names the work that was transcribed; any "by" inside X
    # attributes the *source*, not the transcriber ("transcription of a
    # composition by Johann Ernst ..." is Bach transcribing Johann Ernst). So X
    # is taken whole and never split on "by".
    registry.add(
        RegexRule(
            name="transcription_of",
            pattern=r"transcription of (.+)",
            priority=3,
            extraction_map={
                "kind": "transcribed",
                "arrangement_verb": "transcribed",
                "arrangement_source": 1,
            },
        )
    )

    # Reconstructions and completions name the reconstructor, not an arranger.
    # "from X by Y" needs the arranger, otherwise the source would absorb "by Y"
    # and trip the ambiguity check. A leading qualifier ("fragment, ") or an
    # inserted object ("orchestral score reconstructed by X") does not change
    # which person is named, so both are allowed before the verb.
    _RECONSTRUCTED = (
        r"(?:[^,]*?, )?(?:[a-z ]*?score )?(?:reconstructed|reconstruction)"
        r"(?: and completed)?"
    )
    registry.add(
        RegexRule(
            name="reconstructed_from_by",
            pattern=_RECONSTRUCTED + r" from (.+?) by (.+)",
            priority=2,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": "reconstructed",
                "arrangement_source": 1,
                "arranger": 2,
            },
        )
    )

    registry.add(
        RegexRule(
            name="reconstructed_for_by",
            pattern=_RECONSTRUCTED + r" for (.+?) by (.+)",
            priority=2,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": "reconstructed",
                "arrangement_target": 1,
                "arranger": 2,
            },
        )
    )

    # "reconstructed by X" / "reconstruction by X" (optionally "and completed").
    registry.add(
        RegexRule(
            name="reconstructed_by",
            pattern=_RECONSTRUCTED + r" by (.+)",
            priority=2,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": "reconstructed",
                "arranger": 1,
            },
        )
    )

    registry.add(
        RegexRule(
            name="reconstructed_from",
            pattern=r"reconstructed from (?:[Ss]olo )?(.+)",
            priority=4,
            extraction_map={
                "kind": "arrangement",
                "arrangement_verb": "reconstructed",
                "arrangement_source": 1,
            },
        )
    )

    # "source unknown, possibly a concerto by X" — attribution, not arrangement.
    registry.add(
        RegexRule(
            name="source_unknown",
            pattern=r"source unknown(?:, .+)?",
            priority=4,
            extraction_map={"kind": "source_unknown", "source_note": 0},
        )
    )

    registry.add(
        RegexRule(
            name="possibly_arrangement_of",
            pattern=r"possibly an arrangement of (.+)",
            priority=3,
            extraction_map={
                "kind": "arrangement_of",
                "arrangement_verb": "arranged",
                "arrangement_source": 1,
            },
        )
    )

    # Text translation is not an arrangement: the music is unchanged. It is kept
    # separate so a translated libretto never looks like new instrumentation.
    registry.add(
        RegexRule(
            name="text_translated",
            pattern=r"text translated to (.+?) by (.+)",
            priority=3,
            extraction_map={
                "kind": "translation",
                "translation_language": 1,
                "translator": 2,
            },
        )
    )

    # Version markers. The identifier is an ordinal word ("third") or a year
    # ("1885"); anything after it qualifies which text is used ("1885 version
    # Haas edition", "standard version, edited by Wilhelm Fitzenhagen"). Both
    # parts are kept, because the qualifier is exactly what separates two
    # recordings that would otherwise look like the same work.
    registry.add(
        RegexRule(
            name="version_year",
            pattern=r"([0-9]{4}) version(.*)",
            priority=6,
            extraction_map={"kind": "version", "version": 1, "version_note": 2},
        )
    )

    registry.add(
        RegexRule(
            name="version_ordinal",
            pattern=(
                r"(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|"
                r"tenth|final|original|revised|alternative|standard|London|"
                r"holograph|fisrt|thrid) version(.*)"
            ),
            priority=6,
            extraction_map={"kind": "version", "version": 1, "version_note": 2},
        )
    )

    # A composer's own performing edition ("composer's chamber version").
    registry.add(
        RegexRule(
            name="composer_version",
            pattern=r"composer's (.+) version",
            priority=6,
            extraction_map={"kind": "version", "version_note": 1},
        )
    )

    # Fragmentary or disputed works qualify the work itself, not a version.
    registry.add(
        RegexRule(
            name="work_state",
            pattern=r"incomplete|unfinished|fragment|spurious",
            priority=6,
            extraction_map={"kind": "work_state", "work_state": 0},
        )
    )

    # Editions are identified by "edition" rather than "version", and are a
    # different thing ("first edition" is not "first version"). The whole text is
    # kept because edition names ("first edition, but different ordering",
    # "Nowak edition of 1953, based on the 1886 copy") are exactly what
    # distinguishes these recordings.
    registry.add(
        CallableRule(
            name="edition",
            match_fn=lambda text: (
                re.fullmatch(
                    r"(?:(?:first|second|third|revised) edition(?:, .+)?"
                    r"|[^,]+ edition(?: of .+)?(?:, .+)?)",
                    text,
                )
                is not None
            ),
            extract_fn=lambda text: {"kind": "version", "edition": text},
            priority=6,
            terminal=True,
        )
    )

    # Numbered source: No.X/Bk.X/Vol.X from ...
    registry.add(
        RegexRule(
            name="numbered_source",
            pattern=r"(No\.[0-9]+|Bk\.[0-9]+|Vol\.[0-9]+) from .+",
            priority=7,
            extraction_map={"kind": "numbered_source", "source_note": 0},
        )
    )

    # Unnumbered source: "from ..."
    registry.add(
        RegexRule(
            name="from_source",
            pattern=r"from .+",
            priority=8,
            extraction_map={"kind": "source", "source_note": 0},
        )
    )

    # Catch-all: unknown annotation (terminal=False so caller can break)
    registry.add(
        CallableRule(
            name="unknown",
            match_fn=lambda text: True,
            extract_fn=lambda text: {"kind": "unknown", "raw": text},
            priority=99,
            terminal=True,
        )
    )

    return registry


# ---------------------------------------------------------------------------
# Right-to-left annotation stripper
# Replaces the while loop in parse_work()
# ---------------------------------------------------------------------------

ANNOTATION_REGISTRY = _make_annotation_registry()


def _split_librettist(text: str) -> tuple[str, str | None]:
    """Split a librettist value from a clause that follows it.

    Real tags merge two facts into one annotation::

        (librettist: Wilhelm Müller, arranged for Tenor and Guitar by ...)
        (librettist: Gottfried van Swieten, after The Seasons by James Thomson)

    The librettist is only the part before the clause. The clause is either a
    borrowing note ("after ...") or a full arrangement, and must not be folded
    into the author's name: that would make the author a different person and
    silently drop the arrangement.

    Returns ``(author, clause)`` where clause is None when there is none.
    """
    for separator in (
        ", arranged ",
        ", adapted ",
        ", interpolated ",
        ", rearranged ",
        ", orchestrated ",
        ", transcribed ",
        ", after ",
        ", based on ",
        ", revised ",
        ", completed ",
    ):
        position = text.find(separator)
        if position > 0:
            author = text[:position].strip()
            if author:
                return author, text[position + 2 :].strip()
    return text, None


def strip_annotations(
    body: str,
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Strip parenthesized annotation suffixes from a work body.

    Annotations are examined from right to left, because the rightmost one is
    outermost: the body always ends with the annotation that applies last.
    Every match is recorded in the trace whether or not it is removed.

    Two rules govern removal:

    * A **recognized** annotation is removed from the body and its fields are
      merged into the result.
    * An **unrecognized** annotation is left in the body. It may well be part of
      the work's own name (`Dance of the Blessed Spirits (Orfeo ed Euridice)`),
      so deleting it would corrupt the title. It never stops the scan: the
      annotations further left are independent of it. Zender's Winterreise tags
      put the arrangement annotation to the right of the librettist annotation,
      and stopping at the first unknown used to hide the librettist completely.

    Returns:
        (remaining_body, merged_fields, trace_entries)
        - remaining_body: the body with recognized annotations removed
        - merged_fields: dict of extracted Work fields
        - trace_entries: list of trace dicts for AnnotationResult

    Fields that can be set multiple times (arrangement_mode/target/source
    overlap) use the rightmost occurrence, which is the first one visited.
    """
    merged: dict[str, Any] = {}
    trace: list[dict[str, Any]] = []
    is_excerpt = False

    # Excerpt marker in square brackets. It may be singular or plural, and may
    # sit at the very end of the body or immediately before the catalogue cut
    # ("[excerpt], Op.61"). Both are the same claim: this is not the whole work.
    excerpt_match = re.search(r" \[(excerpts?)\]", body)
    if excerpt_match is not None:
        is_excerpt = True
        trace.append(
            {
                "candidate": {
                    "content": excerpt_match.group(0).strip(),
                    "label": "excerpt_suffix",
                },
                "outcome": "applied",
                "detail": "",
            }
        )
        body = body[: excerpt_match.start()] + body[excerpt_match.end() :]

    # Locate every top-level parenthesized span once, then walk them right to
    # left. Spans are recorded as (start, end) half-open ranges into `body`.
    spans: list[tuple[int, int]] = []
    depth = 0
    open_at: int | None = None
    for index, character in enumerate(body):
        if character == "(":
            if depth == 0:
                open_at = index
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0 and open_at is not None:
                spans.append((open_at, index + 1))
                open_at = None

    removed: list[tuple[int, int]] = []
    seen_kinds: set[str] = set()
    for start, end in reversed(spans):
        content = body[start + 1 : end - 1]
        match = ANNOTATION_REGISTRY.apply_first(content)
        if match is None or match.extracted.get("kind") == "unknown":
            # Check for known annotation prefixes with empty values
            if _EMPTY_VALUE_PATTERN.search(content):
                raise ParseError(
                    "empty_annotation",
                    f"Annotation has empty value: {content!r}",
                )
            trace.append(
                {
                    "candidate": {
                        "content": content,
                        "label": match.rule_name if match else "unknown",
                    },
                    "outcome": "unmatched",
                    "detail": "no annotation rule matched",
                }
            )
            continue

        extracted = match.extracted
        rule_name = match.rule_name
        nested = None

        # A librettist annotation may carry a second fact after a comma. Split it
        # out and re-run the registry on the clause so both facts are recorded.
        if extracted.get("kind") == "librettist" and extracted.get("text_author"):
            author, clause = _split_librettist(extracted["text_author"])
            if clause is not None:
                extracted = {**extracted, "text_author": author}
                nested_match = ANNOTATION_REGISTRY.apply_first(clause)
                if nested_match is not None and nested_match.extracted.get("kind") not in (
                    None,
                    "unknown",
                    "librettist",
                ):
                    nested = nested_match.extracted

        # Detect duplicate annotations (e.g., two librettist annotations)
        kind = extracted.get("kind")
        if kind and kind in seen_kinds:
            raise ParseError(
                "duplicate_annotation",
                f"Duplicate annotation kind '{kind}': {content!r}",
            )
        if kind:
            seen_kinds.add(kind)
        if nested is not None:
            nested_kind = nested.get("kind")
            if nested_kind is not None and nested_kind in seen_kinds:
                raise ParseError(
                    "duplicate_annotation",
                    f"Duplicate annotation kind '{nested_kind}': {content!r}",
                )
            if nested_kind is not None:
                seen_kinds.add(nested_kind)

        # Merge extracted fields (last-wins for overlapping keys)
        merged.update(extracted)
        if nested is not None:
            merged.update(nested)
        trace.append(
            {
                "candidate": {"content": content, "label": rule_name},
                "outcome": "applied",
                "detail": f"->{extracted}" + (f" +{nested}" if nested is not None else ""),
            }
        )
        removed.append((start, end))

    # Rebuild the body without the removed spans. The separating space that
    # introduced each annotation goes with it, so "Winterreise (librettist: X)"
    # becomes "Winterreise" and not "Winterreise " — a trailing space would
    # change how the body partitions on " for " later.
    for start, end in sorted(removed, reverse=True):
        if start > 0 and body[start - 1] == " ":
            start -= 1
        body = body[:start] + body[end:]

    merged["is_excerpt"] = is_excerpt

    # Normalize arrangement fields: if mode is "for", source is actually the target
    _mode = merged.get("arrangement_mode")
    _source = merged.get("arrangement_source", "")
    _kind = merged.get("kind")
    _arranger = merged.get("arranger") or ""
    # A "by" left inside a source means the split was wrong: two different people
    # were found where only one separator was expected, so there is no single
    # correct reading. The same is true of a "by" left inside the arranger: the
    # tag names more people than the annotation shape can hold.
    # This does not apply to "transcribed"/"source unknown" annotations, where
    # "by" names the source's own composer ("transcription of a composition by
    # Johann Ernst") rather than a second transcriber.
    if _kind not in ("transcribed", "source_unknown"):
        if _source and " by " in _source:
            raise ParseError(
                "ambiguous_arrangement",
                f"Ambiguous arrangement source contains 'by': {_source!r}",
            )
        if _kind == "arrangement" and " by " in _arranger:
            raise ParseError(
                "ambiguous_arrangement",
                f"Ambiguous arranger contains 'by': {_arranger!r}",
            )
    if _mode == "for" and _source:
        merged["arrangement_target"] = merged.pop("arrangement_source")

    return body, merged, trace


def _top_level_positions(text: str, separator: str) -> tuple[int, ...]:
    """Find positions of separator that are at depth 0 (not inside nested parens)."""
    depth = 0
    positions: list[int] = []
    for pos, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if depth == 0 and text.startswith(separator, pos):
            positions.append(pos)
    return tuple(positions)
