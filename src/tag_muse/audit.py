from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import Generic, Literal, TypeVar

from tag_muse.classical import (
    ParseError,
    Person,
    Policy,
    Title,
    Work,
    composer_identity_conflict,
    movement_claims,
    movement_duplicate_fault,
    movement_fault,
    parse_composer,
    parse_person,
    parse_title,
    parse_work,
    top_level_positions,
)
from tag_muse.metadata import Field, Metadata, MetadataError, map_metadata, presence_errors
from tag_muse.scoring import (
    PerformerAssignment,
    PerformerKind,
    ScoringError,
    match_performers,
)

Value = TypeVar("Value", covariant=True)
Status = Literal["passed", "failed", "blocked"]

_YEAR_PATTERN = re.compile(r"[0-9]{4}")
_GROUP_PARENS = re.compile(r"([^()]+) \((.+)\)")
_VOLUME_MARKER = re.compile(
    r"(?:\((?:CD|Vol\.?|Volume|Disc) ?[0-9]+\)|\b(?:Vol\.?|Volume) ?[0-9]+)"
)
_VOLUME_SPLIT = re.compile(
    r"\s*(?:\((?:CD|Vol\.?|Volume|Disc) ?[0-9]+\)|\b(?:Vol\.?|Volume) ?[0-9]+)"
)
_TRAILING_VOLUME = re.compile(r"\s+(?:Vol\.?|Volume|Disc)\.?\s*[0-9]+.*$")
_BRACKETED_PUBLISHER = re.compile(r"^(.*?\([^()]*\))")
_DISC_MARKER = re.compile(r" \(CD [0-9]+\)$")
_DISC_DIR_NAME = re.compile(r"(?:CD|Disc)[ _-]?[0-9]+", re.IGNORECASE)


@dataclass(frozen=True)
class Diagnostic:
    path: str
    check: str
    code: str
    message: str
    status: Status = "failed"


@dataclass(frozen=True)
class Result(Generic[Value]):
    value: Value | None
    status: Status
    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def passed(self) -> bool:
        return self.status == "passed"


@dataclass(frozen=True)
class TrackInfo:
    metadata: Metadata
    composer: Person
    work: Work
    performers: PerformerAssignment
    album: str
    year: str
    track_number: int
    disc_number: int
    disc_total: int


@dataclass(frozen=True)
class TrackReport:
    path: str
    metadata: Metadata | None
    title: Result[Title]
    composer: Result[Person]
    work: Result[Work]
    performers: Result[PerformerAssignment]
    info: Result[TrackInfo]
    field_diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        return self.field_diagnostics + tuple(
            diagnostic
            for result in (self.title, self.composer, self.work, self.performers, self.info)
            for diagnostic in result.diagnostics
        )


def _blocked(path: str, check: str) -> Result[Value]:
    return Result(
        None,
        "blocked",
        (
            Diagnostic(
                path,
                check,
                "dependency_unavailable",
                "Required input did not pass its checks.",
                "blocked",
            ),
        ),
    )


def _run(
    path: str, check: str, function: Callable[[], Value], *, ready: bool = True
) -> Result[Value]:
    if not ready:
        return _blocked(path, check)
    try:
        return Result(function(), "passed")
    except (ParseError, ScoringError) as error:
        return Result(None, "failed", (Diagnostic(path, check, error.code, str(error)),))


def _value(field: Field[Value]) -> Value:
    if field.state != "present" or field.value is None:
        raise ParseError(
            "field_" + field.state, f"Input {field.source!r}: {field.reason or field.state}"
        )
    return field.value


def _field_diagnostics(metadata: Metadata) -> tuple[Diagnostic, ...]:
    issues: list[Diagnostic] = []
    required: tuple[tuple[str, Field[object]], ...] = (
        ("title", metadata.title),
        ("composer", metadata.composer),
        ("album", metadata.album),
        ("grouping", metadata.grouping),
        ("performers", metadata.performers),
        ("recording_year", metadata.recording_year),
        ("track_number", metadata.track_number),
        ("disc_number", metadata.disc_number),
        ("disc_total", metadata.disc_total),
    )
    for name, value in required:
        for code in presence_errors(value, nonempty=True):
            issues.append(
                Diagnostic(
                    metadata.path,
                    "fields." + name,
                    code,
                    f"{name} from {value.source!r}: {value.reason or code}",
                )
            )
    year = metadata.recording_year.value
    if year is not None and _YEAR_PATTERN.fullmatch(year) is None:
        issues.append(
            Diagnostic(
                metadata.path,
                "fields.recording_year",
                "invalid_year",
                f"Expected a four-digit year, got {year!r}.",
            )
        )
    for name, number in (
        ("track_number", metadata.track_number),
        ("disc_number", metadata.disc_number),
        ("disc_total", metadata.disc_total),
    ):
        if number.value is not None and number.value < 1:
            issues.append(
                Diagnostic(
                    metadata.path,
                    "fields." + name,
                    "nonpositive_position",
                    f"{name} must be positive.",
                )
            )
    if (
        metadata.disc_number.value is not None
        and metadata.disc_total.value is not None
        and metadata.disc_number.value > metadata.disc_total.value
    ):
        issues.append(
            Diagnostic(
                metadata.path,
                "fields.disc_number",
                "disc_out_of_range",
                "Disc number exceeds disc total.",
            )
        )
    for name, value in (
        ("track_total", metadata.track_total),
        ("album_artist", metadata.album_artist),
    ):
        for code in presence_errors(value, presence="optional"):
            issues.append(
                Diagnostic(
                    metadata.path, "fields." + name, code, f"{value.source!r}: {value.reason}"
                )
            )
    return tuple(issues)


def _grouping_category_instrumentation(metadata: Metadata, policy: Policy) -> tuple[str, str]:
    """Return the grouping's category and instrumentation, filling in a default.

    A bare genre ("Lied") names no forces, so the scoring cannot be derived from
    it. When the policy declares what such a genre implies, that is used; the
    declared text goes through exactly the same instrumentation parser as a
    written-out grouping, so it cannot introduce anything the parser would not
    accept in a tag.
    """
    raw = _value(metadata.grouping)
    match = _GROUP_PARENS.fullmatch(raw)
    category = match[1] if match is not None else raw
    default = policy.grouping_defaults.get(raw.strip()) or policy.grouping_defaults.get(
        category.strip()
    )
    instrumentation = match[2] if match is not None else default
    if instrumentation is None:
        # Side effect: raises the precise unbalanced-parentheses error when the
        # grouping was malformed, before reporting the missing instrumentation.
        top_level_positions(raw, ", ")
        raise ParseError(
            "missing_group_instrumentation",
            f"Group needs an explicit instrumentation: {raw!r}",
        )
    top_level_positions(instrumentation, ", ")
    return category, instrumentation


def _assign_performers(metadata: Metadata, policy: Policy) -> PerformerAssignment:
    _, instrumentation = _grouping_category_instrumentation(metadata, policy)
    parts = policy.parse_scoring(instrumentation)
    names = _value(metadata.performers)
    hints: dict[str, PerformerKind] = {}
    for name in names:
        override = policy.performer_kind_overrides.get(name)
        if override is not None:
            if override not in ("person", "ensemble"):
                raise ValueError(f"Invalid performer kind override for {name!r}.")
            hints[name] = override
        elif policy.is_ensemble_name(name):
            hints[name] = "ensemble"
    return match_performers(
        parts,
        names,
        min_conductors=policy.min_conductors,
        max_conductors=policy.max_conductors,
        allow_instrumental_ensemble_credit=policy.allow_instrumental_ensemble_credit,
        ensemble_pools=policy.ensemble_pools,
        kind_hints=hints,
    )


def audit_track(record: Mapping[str, object], policy: Policy | None = None) -> TrackReport:
    policy = Policy() if policy is None else policy
    path = record.get("path")
    path = path if isinstance(path, str) else "<unknown>"
    metadata = None
    root: tuple[Diagnostic, ...] = ()
    if "error" in record:
        root = (Diagnostic(path, "read", "read_error", str(record["error"])),)
    else:
        try:
            metadata = map_metadata(record, mappings=policy.mappings)
        except MetadataError as error:
            root = (Diagnostic(path, "mapping", "mapping_unavailable", str(error)),)
    if metadata is None:
        return TrackReport(
            path,
            None,
            _blocked(path, "title"),
            _blocked(path, "composer"),
            _blocked(path, "work"),
            _blocked(path, "performers"),
            _blocked(path, "track"),
            root,
        )
    fields = _field_diagnostics(metadata)
    composer = _run(
        path,
        "composer",
        lambda: parse_composer(_value(metadata.composer), policy),
        ready=bool(metadata.composer.value),
    )
    if composer.value is not None:
        conflict = composer_identity_conflict(composer.value, policy)
        if conflict is not None:
            configured, kind = conflict
            code = (
                "composer_identity_not_unified"
                if kind == "label"
                else "composer_identity_misspelled"
            )
            message = (
                f"{composer.value.identity!r} is filed as another spelling of "
                f"{configured!r}; the composer field must use one spelling."
            )
            composer = Result(
                composer.value, "failed", (Diagnostic(path, "composer", code, message),)
            )
    title = _run(
        path,
        "title",
        lambda: parse_title(
            _value(metadata.title), policy.catalogues.get(metadata.composer.value or "", ())
        ),
        ready=bool(metadata.title.value),
    )

    def work_value() -> Work:
        if title.value is None or composer.value is None:
            raise RuntimeError("Unexpected unavailable work dependency.")
        return parse_work(title.value, composer.value, policy)

    work = _run(path, "work", work_value, ready=title.passed and composer.passed)
    if work.value is not None:
        parsed = work.value
        issues: list[Diagnostic] = []
        if not parsed.name or (
            parsed.title.movement_title is not None and not parsed.title.movement_title
        ):
            issues.append(
                Diagnostic(
                    path,
                    "work",
                    "empty_work_or_movement",
                    "Work and movement descriptions must not be empty.",
                )
            )
        if parsed.title.movement_number is not None and parsed.title.movement_number < 1:
            issues.append(
                Diagnostic(
                    path, "work", "invalid_movement_number", "Movement number must be positive."
                )
            )
        if parsed.work_number is not None and parsed.work_number < 1:
            issues.append(
                Diagnostic(path, "work", "invalid_work_number", "Work number must be positive.")
            )
        if policy.require_catalogues and not parsed.catalogues:
            issues.append(
                Diagnostic(
                    path,
                    "work",
                    "catalogue_required",
                    "No configured catalogue number was extracted.",
                )
            )
        category = policy.family_group_categories.get(parsed.family)
        if category and metadata.grouping.value:
            group = _run(
                path,
                "group",
                lambda: _grouping_category_instrumentation(metadata, policy),
            )
            if group.value is not None and group.value[0] != category:
                issues.append(
                    Diagnostic(
                        path,
                        "work.group",
                        "group_category_mismatch",
                        f"Expected category {category!r}, got {group.value[0]!r}.",
                    )
                )
        if issues:
            work = Result(parsed, "failed", tuple(issues))
    performers = _run(
        path,
        "performers",
        lambda: _assign_performers(metadata, policy),
        ready=metadata.performers.state == "present" and bool(metadata.grouping.value),
    )
    if fields or not all(result.passed for result in (title, composer, work, performers)):
        info: Result[TrackInfo] = _blocked(path, "track")
    else:
        if composer.value is None or work.value is None or performers.value is None:
            raise RuntimeError("Unexpected unavailable track dependency.")
        info = Result(
            TrackInfo(
                metadata,
                composer.value,
                work.value,
                performers.value,
                _value(metadata.album),
                _value(metadata.recording_year),
                _value(metadata.track_number),
                _value(metadata.disc_number),
                _value(metadata.disc_total),
            ),
            "passed",
        )
    return TrackReport(path, metadata, title, composer, work, performers, info, fields)


@dataclass(frozen=True)
class AlbumReport:
    key: str
    members: tuple[str, ...]
    inputs: Result[tuple[TrackInfo, ...]]
    positions: Result[None]
    continuity: Result[None]
    prefixes: Result[None]
    program: Result[str]
    name: Result[tuple[str, ...]]
    composers: Result[tuple[str, ...]]

    @property
    def checks(self) -> tuple[Result[object], ...]:
        """Every album check, so ``passed`` and ``diagnostics`` cannot drift.

        The tuple is the single list of what an album is checked for. Both
        ``passed`` and ``diagnostics`` read it, so a new check is wired in by
        adding its field here and nowhere else.
        """
        return (
            self.inputs,
            self.positions,
            self.continuity,
            self.prefixes,
            self.program,
            self.name,
            self.composers,
        )

    @property
    def check_status(self) -> dict[str, str]:
        """The status of each check, keyed by the field name."""
        return {
            name: getattr(self, name).status
            for name in (
                "inputs",
                "positions",
                "continuity",
                "prefixes",
                "program",
                "name",
                "composers",
            )
        }

    @property
    def passed(self) -> bool:
        return all(result.passed for result in self.checks)

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        return tuple(diagnostic for result in self.checks for diagnostic in result.diagnostics)


@dataclass(frozen=True)
class AuditReport:
    tracks: tuple[TrackReport, ...]
    albums: tuple[AlbumReport, ...]

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        return tuple(issue for track in self.tracks for issue in track.diagnostics) + tuple(
            issue for album in self.albums for issue in album.diagnostics
        )

    @property
    def counts(self) -> dict[str, int]:
        diagnostics = self.diagnostics
        return {
            "tracks": len(self.tracks),
            "tracks_passed": sum(track.info.passed for track in self.tracks),
            "albums": len(self.albums),
            "albums_passed": sum(album.passed for album in self.albums),
            "failed": sum(issue.status == "failed" for issue in diagnostics),
            "blocked": sum(issue.status == "blocked" for issue in diagnostics),
        }

    def to_dict(self, *, details: bool = False) -> dict[str, object]:
        result: dict[str, object] = {
            "summary": self.counts,
            "diagnostics": [asdict(issue) for issue in self.diagnostics],
            "albums": [
                {
                    "key": album.key,
                    "members": album.members,
                    "passed": album.passed,
                    "program": album.program.value,
                    "expected_names": album.name.value,
                    "composer_faults": album.composers.value,
                    "checks": album.check_status,
                }
                for album in self.albums
            ],
        }
        if details:
            result["tracks"] = [
                {
                    "path": track.path,
                    "status": track.info.status,
                    "work": asdict(track.work.value) if track.work.value is not None else None,
                    "performers": asdict(track.performers.value)
                    if track.performers.value is not None
                    else None,
                    "checks": {
                        name: getattr(track, name).status
                        for name in ("title", "composer", "work", "performers", "info")
                    },
                }
                for track in self.tracks
            ]
        return result


def _one(values: Sequence[Value], label: str) -> Value:
    unique = tuple(dict.fromkeys(values))
    if len(unique) != 1:
        raise ParseError(
            "inconsistent_" + label, f"Expected one consistent {label}, got {unique!r}."
        )
    return unique[0]


def _work_groups(tracks: Sequence[TrackInfo], policy: Policy) -> tuple[tuple[TrackInfo, ...], ...]:
    groups: dict[tuple[str, tuple[str, ...], str], list[TrackInfo]] = {}
    for track in tracks:
        # Applause has no movement structure to be continuous with, so it is not
        # a work group. Grouping it would demand a numbering that cannot exist.
        if policy.is_non_music_title(track.work.title.original):
            continue
        key = (track.composer.identity, track.work.catalogues, track.work.edition_key)
        groups.setdefault(key, []).append(track)
    return tuple(tuple(members) for members in groups.values())


# A counted group in an album title always begins with a number and a space:
# "2 Piano Concertos". No work label begins that way, because a number in a
# label is always preceded by its type ("Sonata No.2") or a catalogue ("Op.9").
# That asymmetry is what makes the segments of a title findable: a title is cut
# only where a comma is followed by a number, so a name that carries an
# unnumbered source keeps its own internal commas intact —
# "12 Preludes and Fugues from The Well-Tempered Clavier Book I, The
# Well-Tempered Clavier Book II" is one segment, not two. This is the form the
# user described as "sometimes with an optional work number, and when the
# number is present there is no comma".
_COUNTED_SEGMENT = re.compile(r", (?=[0-9]+ )")
_COUNTED_HEAD = re.compile(r"([0-9]+) (.*)")
# How many of the remaining cuts are tried as the end of an item. A title has a
# handful of items and a comma inside a label is never far from the item's end,
# so the longest reading that fits is among the first few tried. The cap is what
# keeps a long listing from being walked quadratically.
_MAX_ITEM_CUTS = 8


def _name_segments(listing: str) -> tuple[str, ...]:
    """The parts of an album's programme listing, in the order it writes them.

    The listing is cut only where a comma is followed by a number, because that
    is where a counted group begins and a work label never begins that way. A
    semicolon is left in place: it joins two composers, and the works on either
    side are still one programme that has to be accounted for as a whole.
    """
    return tuple(segment.strip() for segment in _COUNTED_SEGMENT.split(listing) if segment.strip())


def _claims_named_works(segment: str, pool: Sequence[Work | None]) -> tuple[int, ...]:
    """The positions in ``pool`` of the works a segment names exactly.

    Returns the positions claimed, or an empty tuple when the segment names no
    work. A segment may name several works, and the separator depends on what is
    being joined: a comma joins works of one composer and a semicolon joins the
    lists of two, so "Clarinet Quintet; String Quartet No.15" is one segment
    naming two works.

    A work label may itself contain a comma ("String Quartet No.1 in E-flat
    Major, Op.12"), so the segment is not split on its punctuation. Instead a run
    of works is grown while the segment still begins with what has been read,
    and the run is claimed when joining it reproduces the segment exactly. That
    way a label's own commas are matched as text rather than mistaken for
    boundaries.

    A longer run is preferred to a shorter one: a title that names two works
    should claim both, and the first work of a two-work list is itself a work
    the title names, so taking the short match would leave the second
    unaccounted for.
    """
    for index, work in enumerate(pool):
        if work is not None and work.label == segment:
            return (index,)
    for start, work in enumerate(pool):
        if work is None:
            continue
        run = [start]
        joined = work.label
        for index in range(start + 1, len(pool)):
            following = pool[index]
            if following is None:
                continue
            for separator in (", ", "; "):
                candidate = joined + separator + following.label
                if candidate == segment:
                    return tuple(run + [index])
                if segment.startswith(candidate):
                    joined = candidate
                    run.append(index)
                    break
            else:
                break
    return ()


def _claims_counted_works(
    text: str, pool: Sequence[Work | None], policy: Policy
) -> tuple[tuple[int, ...], str]:
    """The positions in ``pool`` of the works a counted item claims.

    Returns ``(positions, "")`` when the item is a legal count of works by type,
    and ``((), reason)`` when it is not.

    The works are taken from anywhere in the pool rather than from the front,
    because a title groups works by type while the disc interleaves them: the
    library writes "Goldberg Variations, 3 Inventions, 3 Sinfonias" over tracks
    whose order alternates invention and sinfonia, so requiring the counted
    works to be adjacent would reject a title that is correct.
    """
    match = _COUNTED_HEAD.match(text)
    if match is None:
        return (), "not a counted group"
    count = int(match.group(1))
    phrase = match.group(2).strip()
    if count < 2:
        return (), f"a group of {count} is not a group"
    claimed: list[int] = []
    for index, work in enumerate(pool):
        if work is None:
            continue
        if policy.type_matches_plural(work.type_name, phrase):
            claimed.append(index)
            if len(claimed) == count:
                return tuple(claimed), ""
    if not claimed:
        # Nothing matched at all: report the type of the first work left, which
        # is the one a reader will compare the phrase against.
        first = next((work for work in pool if work is not None), None)
        described = first.type_name or first.label if first else "no work"
        return (), f"{phrase!r} is not a count of {described!r}"
    return (), (
        f"{phrase!r} counts {count} works but only {len(claimed)} "
        f"of the remaining works are of that type"
    )


def _item_bounds(text: str, pool: Sequence[Work | None], policy: Policy) -> tuple[int, ...]:
    """Where an item of a listing could end, shortest first.

    A listing is a sequence of items joined by ", " and "; ", and each item is
    either a work named in full or a group counted by type. Which is which is not
    read off the text alone: a comma may sit between two items or inside one
    work's label, and a count may be followed by more items or by a source that
    carries commas of its own.

    So every comma or semicolon boundary is offered as a cut, shortest first, and
    the caller walks the ones that account for something. Shortest first is what
    reads a listing item by item: the first item ends at the first boundary, which
    is one work or one counted group. The longer cuts that follow are what read a
    label carrying its own comma as a single item when the short cut does not
    account for anything.
    """
    bounds: list[int] = []
    for index in range(len(text)):
        if text.startswith(", ", index) or text.startswith("; ", index):
            bounds.append(index)
    bounds.append(len(text))
    return tuple(bounds)


def _claims_item(
    text: str, pool: Sequence[Work | None], policy: Policy
) -> tuple[int, tuple[int, ...]]:
    """The length and positions of the first listing item of ``text``.

    Returns the cut point and the works claimed, or ``(0, ())`` when nothing at
    the front of ``text`` accounts for a work. The longest cut that accounts for
    something is taken, so an item whose own text carries a comma is read whole
    rather than cut short and leaving a fragment behind.
    """
    items = _items_at(text, pool, policy)
    return items[0] if items else (0, ())


def _account_for(pool: Sequence[Work | None], text: str, policy: Policy) -> bool:
    """Whether the items of ``text`` account for every work in the pool.

    Walks the listing item by item, taking at each step the longest run of
    remaining works that the item names or the longest count it satisfies. The
    walk is what lets a title mix the forms: "2 Violin Concertos, Concerto for 2
    Violins" counts two works and then names a third, and both are items of one
    listing.

    Progress is one-way — each item consumes at least one work and some text —
    so the walk is linear in the listing's length and cannot backtrack into a
    blow-up. That is a deliberate trade: a listing is short, and the shapes a
    title takes are few, so a walk that reads the longest legal item each time
    reads the titles the library writes. Anything the walk cannot read is
    reported, which is the safe direction: a name that is legal but unusual is
    refused loudly rather than accepted silently.

    Memoised on the pair (works left, text left), so a listing with several
    ambiguous commas is still walked once.
    """
    return _walk(tuple(pool), text.strip(" ,;"), policy, {})


def _walk(
    pool: tuple[Work | None, ...],
    text: str,
    policy: Policy,
    seen: dict[tuple[tuple[bool, ...], str], bool],
) -> bool:
    """One step of the item walk, with the states already decided remembered.

    A state is the works still unclaimed together with the text still unread, and
    a listing cannot have more states than it has items times the ways those items
    divide the works. Memorising them keeps the walk linear in practice, and the
    key holds only whether each work is claimed, so it is cheap to build.
    """
    key = (tuple(work is not None for work in pool), text)
    if key in seen:
        return seen[key]
    seen[key] = False
    if not text:
        answered = not any(work is not None for work in pool)
        seen[key] = answered
        return answered
    for bound, claimed in _items_at(text, pool, policy):
        reduced = tuple(None if index in claimed else work for index, work in enumerate(pool))
        rest = text[bound:].strip(" ,;")
        if not rest:
            answered = not any(work is not None for work in reduced)
        else:
            answered = _walk(reduced, rest, policy, seen)
        if answered:
            seen[key] = True
            return True
    return False


def _items_at(
    text: str, pool: Sequence[Work | None], policy: Policy
) -> tuple[tuple[int, tuple[int, ...]], ...]:
    """The items that could start ``text``, shortest first.

    An item is a work named in full or a group counted by type, and which one it
    is cannot be read off the text alone: a comma may separate two items or sit
    inside one label. So the cuts are offered shortest first and the caller walks
    the ones that account for something. Shortest first reads the listing item by
    item; the longer cuts that follow are what read a label carrying its own comma
    as one item when the short cut accounts for nothing.

    Only the first few cuts are offered. An item's own text is short — a label or
    a count — so the cut that ends it is among the earliest few boundaries;
    offering every boundary would make a long listing quadratic for no gain.
    """
    found: list[tuple[int, tuple[int, ...]]] = []
    for bound in _item_bounds(text, pool, policy)[:_MAX_ITEM_CUTS]:
        candidate = text[:bound].strip(" ,;")
        if not candidate:
            continue
        claimed = _claims_named_works(candidate, pool)
        if not claimed:
            counted, _ = _claims_counted_works(candidate, pool, policy)
            claimed = counted
        if claimed:
            found.append((bound, claimed))
    return tuple(found)


def name_fault(programme: Sequence[Work], listing: str, policy: Policy) -> str | None:
    """Why ``listing`` is not a legal album title for ``programme``, or None.

    Every work the audit derived must be accounted for exactly once. A segment
    accounts for works either by naming them ("Winterreise") or by counting them
    by type ("2 Piano Concertos"), and the count may name the source it draws on
    ("12 Preludes and Fugues from The Well-Tempered Clavier"). A title that
    leaves a work unaccounted for is reported against the segment where the two
    part company.

    The works are matched as a pool, not as a queue. A title lists works in the
    order it chooses and groups them by type, so a work's position in the title
    is not its position on the disc; what must hold is that the segments between
    them account for every work once, in one of the legal forms.
    """
    return album_fault(programme, (), (), listing, policy)


def album_fault(
    programme: Sequence[Work],
    groupings: Sequence[str],
    editions: Sequence[str],
    listing: str,
    policy: Policy,
) -> str | None:
    """Why ``listing`` is not a legal album title for the programme, or None.

    The same check as :func:`name_fault`, with the two facts a title may invoke
    that the works alone do not carry: the grouping of each work, which is what
    a medium term like "Piano Works" is checked against, and the series names in
    play, which is what an edition volume is titled by.
    """
    if not programme:
        return None
    segments = _name_segments(listing)
    # The forms that name a whole programme at once, without accounting for its
    # works one by one, are tried first and only for a listing that is a single
    # phrase. Each is a claim about the programme as a whole, so none of them can
    # excuse a listing that also lists works and leaves one out.
    if len(segments) == 1 and not _COUNTED_SEGMENT.search(listing):
        # One volume of a publisher's complete edition: the title names the
        # series and then says briefly what the volume holds.
        if _is_edition_volume(listing, policy):
            return None
        # Everything gathered under one term naming the medium it is played on,
        # which is how a complete recording is titled "Piano Works" or "Lute
        # Works". The term is checked against every work's grouping, so it
        # stands for the programme or not at all.
        if policy.medium_matches(listing.strip(), list(groupings)):
            return None
        # A complete set named by its own name rather than by an enumeration.
        if _names_collection(listing.strip(), programme, policy):
            return None
    if _account_for(list(programme), listing, policy):
        return None
    return _first_unaccounted(list(programme), listing, policy)


def _first_unaccounted(pool: Sequence[Work | None], listing: str, policy: Policy) -> str:
    """The sentence naming the first item of ``listing`` that fits nothing.

    Walks the listing the way the check does, so the reason points at the item
    where the title and the programme part company rather than only naming the
    album.
    """
    remaining = listing.strip(" ,;")
    live = list(pool)
    while remaining:
        bound, claimed = _claims_item(remaining, live, policy)
        if not claimed:
            head = remaining.split(", ")[0].split("; ")[0].strip()
            _, reason = _claims_counted_works(head, live, policy)
            if reason == "not a counted group":
                reason = "not a work the title names"
            return f"{head!r} accounts for no work: {reason}."
        live = [None if index in claimed else work for index, work in enumerate(live)]
        remaining = remaining[bound:].strip(" ,;")
    left = [work.label for work in live if work is not None]
    if left:
        return (
            f"The title accounts for {len(pool) - len(left)} of {len(pool)} works; "
            f"{left[0]!r} is not named."
        )
    return "The title does not account for the programme."


def _is_edition_volume(listing: str, policy: Policy) -> bool:
    """Whether a title names a publisher's edition volume rather than a programme.

    The user's second form: an album that is one disc of a complete edition is
    titled by the publisher's set and then a short description of the volume,
    with no performer, because the set rather than the recording is the subject.
    Two shapes occur, and both are recognised by the series being a declared one.

    ``The Complete Edition (Hänssler) (CD 097) Organ Chorales from the
    Neumeister Collection`` puts the series first and the description after the
    volume number. ``The Complete Edition (DG) Vol.4 Piano Works`` puts the
    volume number inside the series name and appends the description.

    The volume number is required. A title that names the series alone is a
    different claim — that the whole set is on one disc — and it is not accepted
    here, because nothing about a single disc can confirm it.
    """
    if not _VOLUME_MARKER.search(listing):
        return False
    # The series may run to the volume number or stop before it, and with the
    # volume inside the series name the number is not in brackets at all
    # ("The Complete Edition (DG) Vol.4 Piano Works"). Every shape is tried.
    for candidate in _series_candidates(listing):
        if policy.series_matches(candidate) is not None:
            return True
    return False


def _series_candidates(listing: str) -> tuple[str, ...]:
    """The parts of a title that could be naming a release series.

    A series name is a prefix of the title, so each shape of prefix is offered:
    everything before the volume number, the same with any trailing volume words
    removed, and — where the volume number follows a bracketed publisher — the
    bracketed part itself, since "The Complete Edition (DG) Vol.4 Piano Works"
    names the series "The Complete Edition (DG)".
    """
    candidates: list[str] = []
    # Up to the volume marker. The listing may carry the marker in brackets or
    # as "Vol.4"; both are cut the same way.
    head = _VOLUME_SPLIT.split(listing, maxsplit=1)[0]
    candidates.append(head.strip(" ,"))
    candidates.append(_TRAILING_VOLUME.sub("", head).strip(" ,"))
    # The bracketed publisher, which is the series when the volume sits after it.
    match = _BRACKETED_PUBLISHER.match(listing)
    if match is not None:
        candidates.append(match[1].strip(" ,"))
    return tuple(dict.fromkeys(candidate for candidate in candidates if candidate))


def _names_collection(segment: str, programme: Sequence[Work], policy: Policy) -> bool:
    """Whether a segment is the name of the collection the works come from.

    The user's fourth form: a complete set is titled by its own name rather than
    by an enumeration. Two kinds of name are accepted, and both are checked
    against the works rather than believed on their own account.

    A declared collection is accepted when every work comes from it. That is how
    "Little Organ Book" stands for a disc of Orgelbüchlein chorales while being
    refused for a disc of anything else: the declaration says which text the
    collection's works carry, and each work is asked for it.

    A source the works share is accepted too, without a declaration. A label
    records the book a work was drawn from — "Chorale Prelude 'Herr Christ'
    (No.3 from Das Orgel-Büchlein)" — so when every work names the same source,
    that source names the programme as a whole. This is the looser half, and it
    is confined to a title that names nothing else, so it cannot excuse a title
    that leaves a work unaccounted for.
    """
    folded = segment.strip().lower()
    if not folded:
        return False
    markers = policy.collection_markers(segment)
    if markers is not None:
        return all(
            any(
                text and _mentions_any(text, markers)
                for text in (work.label, work.name, work.edition_key)
            )
            for work in programme
        )
    return bool(programme) and all(
        any(text and folded in text.lower() for text in (work.label, work.name, work.edition_key))
        for work in programme
    )


def _mentions_any(text: str, markers: Sequence[str]) -> bool:
    """Whether any of the markers names the collection the text belongs to."""
    return any(marker.lower() in text.lower() for marker in markers)


def _programme(tracks: Sequence[TrackInfo], policy: Policy) -> tuple[TrackInfo, ...]:
    """The tracks an album title lists, in playback order.

    Applause and spoken announcements are real tracks and are checked, but they
    are not part of the programme: no album title names them. Album-wide
    derivations work from this subset, so one "Applause" track does not add a
    phantom work to the program or a phantom performer to the album name.
    """
    return tuple(
        track for track in tracks if not policy.is_non_music_title(track.work.title.original)
    )


def _program(tracks: Sequence[TrackInfo], policy: Policy) -> str:
    """The programme name the audit writes, and reports a mismatch against.

    This is the name the audit prefers, not the only name it accepts. Every
    title is judged by :func:`name_fault` against the legal forms, so a library
    title that counts works, names a source or gives a complete set its own name
    is accepted whatever this function returns. This string is what a rejected
    title is reported against, so it is the audit's own best reading.

    The reading follows the order the user described. Works are listed flat
    while there are few of them, because that is what a short programme's title
    does. Once there are more than the policy allows, works of one type are
    counted instead: "Piano Concerto" twice over becomes "2 Piano Concertos",
    with the plural the type takes — "Concerti", "Divertimenti", "Intermezzi"
    for the Italian types.
    """
    works = _work_groups(tracks, policy)
    types = tuple(dict.fromkeys(members[0].work.type_name for members in works))
    composers = tuple(dict.fromkeys(track.composer.identity for track in tracks))
    many_composers = len(composers) > policy.max_named_composers
    # Works of one type collapse to a count once there are too many to list.
    if len(works) > policy.max_listed_works and len(types) == 1 and types[0]:
        label = (
            policy.various_composers_label
            if many_composers
            else policy.composer_label(tracks[0].composer)
        )
        return f"{label}: {len(works)} {policy.type_plurals(types[0])[0]}"
    if many_composers:
        labels = tuple(_one([track.work.label for track in work], "work_label") for work in works)
        return policy.various_composers_label + ": " + ", ".join(labels)
    sections = []
    for identity in composers:
        members = tuple(track for track in tracks if track.composer.identity == identity)
        groups = _work_groups(members, policy)
        labels = tuple(_one([track.work.label for track in work], "work_label") for work in groups)
        sections.append(policy.composer_label(members[0].composer) + ": " + ", ".join(labels))
    return "; ".join(sections)


def format_performers(tracks: Sequence[TrackInfo], policy: Policy) -> str:
    kinds: dict[str, PerformerKind] = {}
    for track in tracks:
        for name, kind in zip(track.performers.names, track.performers.kinds, strict=True):
            if name in kinds and kinds[name] != kind:
                raise ParseError("performer_kind_conflict", f"Conflicting types for {name!r}.")
            kinds[name] = kind
    people = {name: parse_person(name, policy) for name, kind in kinds.items() if kind == "person"}
    families: dict[str, set[str]] = {}
    for name, person in people.items():
        families.setdefault(person.family, set()).add(name)
    labels = tuple(
        policy.performer_label(people[name], len(families[people[name].family]) > 1)
        if kind == "person"
        else name
        for name, kind in kinds.items()
    )
    if len(set(labels)) != len(labels):
        raise ParseError(
            "performer_name_collision", f"Performer abbreviations are not unique: {labels!r}."
        )
    return ", ".join(labels)


def _positions(tracks: Sequence[TrackInfo]) -> None:
    total = _one([track.disc_total for track in tracks], "disc_total")
    discs = {track.disc_number for track in tracks}
    if len(discs) != total or min(discs) != 1 or max(discs) != total:
        raise ParseError("incomplete_discs", f"Expected {total} discs, found {sorted(discs)!r}.")
    for disc in sorted(discs):
        members = tuple(track for track in tracks if track.disc_number == disc)
        numbers = tuple(track.track_number for track in members)
        if numbers != tuple(range(1, len(numbers) + 1)):
            raise ParseError(
                "track_positions",
                f"Disc {disc} positions are not unique and continuous: {numbers!r}.",
            )
        declared = [
            track.metadata.track_total.value
            for track in members
            if track.metadata.track_total.value not in (None, 0)
        ]
        if declared and _one(declared, "track_total") != len(members):
            raise ParseError(
                "incomplete_tracks",
                f"Disc {disc} contains {len(members)} tracks but declares {declared[0]}.",
            )


def _continuity(tracks: Sequence[TrackInfo], policy: Policy) -> None:
    """Check that a work's movements are all there, in order, once each.

    A movement is normally one track, but a work may be issued with several
    movements on one track that the title lists, and a movement may be divided
    into lettered parts that sit on separate tracks. Both are read as the *claims*
    the titles make about the work, gathered from every track that holds part of
    it, which is what lets a divided movement be told apart from a repeat.
    """
    for members in _work_groups(tracks, policy):
        claims = tuple(claim for track in members for claim in movement_claims(track.work.title))
        numbers = tuple(number for number, _ in claims)
        if all(number is None for number in numbers):
            # A work recorded as a single track and titled without a movement
            # number is a standalone piece, not a damaged sequence: "Die
            # Taubenpost" is one song, and there is nothing to be continuous
            # with. Requiring a number here rejected every such track.
            continue
        if any(number is None for number in numbers):
            # Some tracks of this work carry numbers and some do not, so the
            # movement structure is genuinely inconsistent.
            raise ParseError(
                "movement_number_unavailable",
                f"No complete numbering for {members[0].work.label!r}.",
            )
        # A repeat is never excused. An excerpt says the work is incomplete, not
        # that one of its movements may be named twice.
        repeat = movement_duplicate_fault(claims)
        if repeat is not None:
            raise ParseError("duplicate_movement", f"{repeat} for {members[0].work.label!r}.")
        if policy.allow_excerpts and all(track.work.is_excerpt for track in members):
            # An excerpt states it is part of the work, so the run may start
            # anywhere. Only the start is excused: the movements present must
            # still climb by one and not repeat.
            problem = movement_fault(claims)
        else:
            problem = movement_fault(claims, first=1)
        if problem is not None:
            raise ParseError("movement_continuity", f"{problem} for {members[0].work.label!r}.")


def _prefixes(tracks: Sequence[TrackInfo], policy: Policy) -> None:
    composers = {track.composer.identity: track.composer for track in tracks}
    families: dict[str, set[str]] = {}
    for identity, person in composers.items():
        families.setdefault(person.family, set()).add(identity)
    expected = {
        identity: policy.composer_prefix(person, len(families[person.family]) > 1)
        for identity, person in composers.items()
    }
    if len(set(expected.values())) != len(expected):
        raise ParseError(
            "composer_prefix_collision", "Composer initials still collide within the album."
        )
    for track in tracks:
        actual = track.work.composer_prefix
        if actual is None and len(composers) > 1 and policy.require_multi_composer_prefixes:
            raise ParseError(
                "composer_prefix_required", f"Missing composer prefix in {track.metadata.path!r}."
            )
        if actual is not None and actual != expected[track.composer.identity]:
            raise ParseError(
                "composer_prefix_context",
                f"Expected {expected[track.composer.identity]!r} "
                f"in {track.metadata.path!r}, got {actual!r}.",
            )


def _composers(members: Sequence[TrackReport], policy: Policy) -> tuple[str, ...]:
    """Summarise the composer faults across an album's tracks.

    A composer fault belongs to one track, so it is reported on that track. The
    same credit is usually shared by every track of the release, though, and a
    frozen recording of a live concert can carry one bad composer string across
    twenty files. Twenty identical lines say less than one line that counts them,
    so this reduces the per-track faults to a short digest for the album and
    leaves the individual tracks as the source of truth.

    Every fault here is also reported on its own track, so this check never
    fails on its own account and never changes an album's verdict. It is a
    summary, and it is only built from tracks that were actually read: a track
    blocked on a missing input contributes no composer credit to count.

    Returns one line per distinct fault, most common first.
    """
    # A credit as written, per track, so a fault can say which string carries it.
    credits: dict[str, str] = {}
    for member in members:
        raw = member.metadata.composer.value if member.metadata is not None else None
        credits[member.path] = raw if isinstance(raw, str) and raw else "(no composer)"

    counts: dict[tuple[str, str], int] = {}
    for member in members:
        for diagnostic in member.composer.diagnostics:
            # A blocked check has no credit to describe: the input never arrived.
            if diagnostic.status == "blocked":
                continue
            key = (diagnostic.code, credits[member.path])
            counts[key] = counts.get(key, 0) + 1

    lines = [
        f"{count} of {len(members)} tracks: {credit!r} [{code}]"
        for (code, credit), count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    return tuple(lines)


def audit_album(
    key: str, members: Sequence[TrackReport], policy: Policy | None = None
) -> AlbumReport:
    policy = Policy() if policy is None else policy
    paths = tuple(member.path for member in members)
    if not members or not all(member.info.passed for member in members):
        return AlbumReport(
            key,
            paths,
            _blocked(key, "album.inputs"),
            _blocked(key, "album.positions"),
            _blocked(key, "album.continuity"),
            _blocked(key, "album.prefixes"),
            _blocked(key, "album.program"),
            _blocked(key, "album.name"),
            _run(key, "album.composers", lambda: _composers(members, policy)),
        )
    tracks = tuple(
        sorted(
            (member.info.value for member in members if member.info.value is not None),
            key=lambda track: (track.disc_number, track.track_number),
        )
    )
    if len(tracks) != len(members):
        raise RuntimeError("A passed track result must contain its value.")
    inputs = Result(tracks, "passed")
    positions = _run(key, "album.positions", lambda: _positions(tracks))
    # The composer digest summarises the per-track composer faults, so it is
    # built from the track reports and not from the parsed tracks: a fault is a
    # property of the report, and it exists for a track that never became a
    # TrackInfo. It is independent of the checks below, so it runs first and
    # does not wait on them.
    composers = _run(key, "album.composers", lambda: _composers(members, policy))
    continuity = _run(key, "album.continuity", lambda: _continuity(tracks, policy))
    prefixes = _run(key, "album.prefixes", lambda: _prefixes(tracks, policy))
    # Applause and announcements are checked above as tracks, but album titles
    # list the programme only, so the program and the expected name are derived
    # from the programme and not from every file on the disc.
    programme = _programme(tracks, policy)
    program = _run(key, "album.program", lambda: _program(programme, policy))
    formatted_performers: list[str] = []
    years_text: list[str] = []

    def expected_names() -> tuple[str, ...]:
        program_text = program.value if program.value is not None else _program(programme, policy)
        total = _one([track.disc_total for track in tracks], "disc_total")
        years = ", ".join(sorted({track.year for track in programme}))
        performers_text = format_performers(programme, policy)
        formatted_performers.append(performers_text)
        years_text.append(years)
        base = f"{program_text} - {performers_text} ({years})"
        return tuple(base + (f" (CD {track.disc_number})" if total > 1 else "") for track in tracks)

    name = _run(key, "album.name", expected_names, ready=program.passed)
    if name.value is not None:
        issues = _name_faults(
            tracks,
            programme,
            policy,
            expected_program=program.value,
            performers=formatted_performers[0] if formatted_performers else None,
            years=years_text[0] if years_text else None,
        )
        if issues:
            name = Result(name.value, "failed", issues)
    return AlbumReport(
        key, paths, inputs, positions, continuity, prefixes, program, name, composers
    )


def _album_works(programme: Sequence[TrackInfo], policy: Policy) -> tuple[Work, ...]:
    """The works a title has to account for, in the order the album plays them.

    The order is the album's, not the disc's, because a title lists works in the
    order they are heard. A work held on several tracks contributes one entry:
    the count a title gives is a number of works, and a three-movement sonata is
    one sonata.
    """
    return tuple(members[0].work for members in _work_groups(programme, policy))


def _name_faults(
    tracks: Sequence[TrackInfo],
    programme: Sequence[TrackInfo],
    policy: Policy,
    *,
    expected_program: str | None = None,
    performers: str | None = None,
    years: str | None = None,
) -> tuple[Diagnostic, ...]:
    """Check every track's album title against the forms the policy accepts.

    A title is accepted when it satisfies any one of the forms the user
    described: works listed flat, works counted by type ("2 Piano Concertos"),
    counted with a source ("12 Preludes and Fugues from The Well-Tempered
    Clavier"), a complete set named by its own name, everything gathered under
    one medium ("Piano Works"), or one volume of a publisher's edition. The
    forms are not alternatives the audit picks between — the library writes any
    of them, and all are legal at once, so the check is that the title accounts
    for the programme rather than that it equals one particular string.

    A title that accounts for the programme is accepted even when it is worded
    differently from the canonical name, which is why the canonical name is
    reported only as the expectation on failure.
    """
    works = _album_works(programme, policy)
    if not works or not programme:
        return ()
    groupings = tuple(track.metadata.grouping.value or "" for track in programme)
    if performers is None:
        performers = format_performers(programme, policy)
    if years is None:
        years = ", ".join(sorted({track.year for track in programme}))
    suffix = f" - {performers} ({years})"
    prefixes = tuple(
        dict.fromkeys(policy.composer_label(track.composer) + ": " for track in programme)
    )
    expected = expected_program if expected_program is not None else _program(programme, policy)
    fault_cache: dict[str, str | None] = {}
    issues: list[Diagnostic] = []
    for track in tracks:
        listing = _listing_of(track.album, suffix, prefixes)
        if listing not in fault_cache:
            fault_cache[listing] = album_fault(works, groupings, (), listing, policy)
        fault = fault_cache[listing]
        if fault is not None:
            issues.append(
                Diagnostic(
                    track.metadata.path,
                    "album.name",
                    "album_name_mismatch",
                    f"Expected {expected!r}, got {track.album!r}. {fault}",
                )
            )
    return tuple(issues)


def _listing_of(album: str, suffix: str, composers: Sequence[str]) -> str:
    """The part of an album title that lists the programme.

    What the library writes is the programme: the performer, the years and the
    disc number are the audit's own convention, and the composer prefixes are
    fixed by policy. Those are removed before the listing is judged, so a title
    is checked on the part that has to account for the works.

    Every composer prefix is removed, not just the first. An album of two
    composers names each in turn — "Brahms J: Clarinet Quintet; Mozart WA:
    String Quartet No.15" — and the second prefix is as much the audit's
    convention as the first.

    Each piece is removed only when it is actually there. A title that carries
    its own performer wording keeps it, which is what makes the reported fault
    point at the real difference instead of at the audit's convention.
    """
    listing = album
    # A multi-disc title puts the disc number after the years, so the years are
    # not at the end and the suffix does not match as a whole. Removing the disc
    # marker first exposes them.
    disc = _DISC_MARKER.search(listing)
    if disc:
        listing = listing[: disc.start()]
    if suffix and listing.endswith(suffix):
        listing = listing[: -len(suffix)]
    for composer in composers:
        name = composer.rstrip(": ")
        if not name:
            continue
        # A prefix sits at the start or directly after the separator that joins
        # two composers, which is "; ".
        listing = re.sub(rf"(?:^|(?<=; )){re.escape(name)}: ", "", listing)
    return listing.strip()


def directory_album_key(path: str, *, fold_disc_directories: bool = True) -> str:
    parent = PurePosixPath(path).parent
    if not fold_disc_directories:
        return str(parent)
    if _DISC_DIR_NAME.fullmatch(parent.name):
        return str(parent.parent)
    return _DISC_MARKER.sub("", str(parent))


def audit_records(
    records: Iterable[Mapping[str, object]],
    *,
    policy: Policy | None = None,
    album_key: Callable[[TrackReport], str] | None = None,
    on_track: Callable[[], None] | None = None,
) -> AuditReport:
    policy = Policy() if policy is None else policy
    tracks: list[TrackReport] = []
    groups: dict[str, list[TrackReport]] = {}
    for record in records:
        track = audit_track(record, policy)
        tracks.append(track)
        key = album_key(track) if album_key else directory_album_key(track.path)
        groups.setdefault(key, []).append(track)
        if on_track:
            on_track()
    return AuditReport(
        tuple(tracks), tuple(audit_album(key, members, policy) for key, members in groups.items())
    )
