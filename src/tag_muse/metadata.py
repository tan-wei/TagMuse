from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Generic, Literal, TypeVar, cast

Value = TypeVar("Value", covariant=True)
FieldState = Literal["present", "missing", "invalid"]
Presence = Literal["required", "optional", "deny"]


class MetadataError(ValueError):
    pass


@dataclass(frozen=True)
class Field(Generic[Value]):
    state: FieldState
    value: Value | None
    source: str
    reason: str = ""


def presence_errors(
    value: Field[object], *, presence: Presence = "required", nonempty: bool = False
) -> tuple[str, ...]:
    if presence not in ("required", "optional", "deny"):
        raise ValueError("Unknown presence policy.")
    if presence == "deny":
        return () if value.state == "missing" else ("field_denied",)
    if value.state == "invalid":
        return ("field_invalid",)
    if value.state == "missing":
        return ("field_missing",) if presence == "required" else ()
    return ("field_empty",) if nonempty and value.value in ("", ()) else ()


@dataclass(frozen=True)
class TagDate:
    value: date
    precision: Literal["year", "month", "day"]


_DATE_YEAR = re.compile(r"[0-9]{4}")
_DATE_MONTH = re.compile(r"[0-9]{4}-[0-9]{2}")
_DATE_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_ID3_POSITION = re.compile(r"([0-9]+)(?:/([0-9]+))?")


def parse_date(text: str) -> TagDate:
    if _DATE_YEAR.fullmatch(text):
        return TagDate(date(int(text), 1, 1), "year")
    if _DATE_MONTH.fullmatch(text):
        return TagDate(date.fromisoformat(text + "-01"), "month")
    if _DATE_DAY.fullmatch(text):
        return TagDate(date.fromisoformat(text), "day")
    raise ValueError(f"Unsupported date: {text!r}")


@dataclass(frozen=True)
class FormatMapping:
    keys: Mapping[str, str]
    position_style: Literal["mp4", "id3"]
    artist_separator: str = ","

    def __post_init__(self) -> None:
        if not self.artist_separator or self.position_style not in ("mp4", "id3"):
            raise ValueError("Invalid format mapping configuration.")


_MP4 = FormatMapping(
    MappingProxyType(
        {
            "title": "\xa9nam",
            "composer": "\xa9wrt",
            "album": "\xa9alb",
            "grouping": "\xa9grp",
            "performers": "\xa9ART",
            "recording_year": "\xa9day",
            "album_artist": "aART",
            "track": "trkn",
            "disc": "disk",
        }
    ),
    "mp4",
)
_ID3 = FormatMapping(
    MappingProxyType(
        {
            "title": "TIT2",
            "composer": "TCOM",
            "album": "TALB",
            "grouping": "TIT1",
            "performers": "TPE1",
            "recording_year": "TDRC",
            "album_artist": "TPE2",
            "track": "TRCK",
            "disc": "TPOS",
        }
    ),
    "id3",
)
DEFAULT_MAPPINGS: Mapping[str, FormatMapping] = MappingProxyType(
    {"MP4": _MP4, "MP3": _ID3, "WAVE": _ID3, "AIFF": _ID3, "DSF": _ID3}
)


@dataclass(frozen=True)
class Metadata:
    path: str
    format: str
    title: Field[str]
    composer: Field[str]
    album: Field[str]
    grouping: Field[str]
    performers: Field[tuple[str, ...]]
    recording_year: Field[str]
    album_artist: Field[str]
    track_number: Field[int]
    track_total: Field[int]
    disc_number: Field[int]
    disc_total: Field[int]


def _single(tags: Mapping[str, object], key: str | None) -> Field[str]:
    if key is None:
        return Field("invalid", None, "", "No source configured.")
    if key not in tags:
        return Field("missing", None, key)
    raw = tags[key]
    if not isinstance(raw, (list, tuple)) or len(raw) != 1 or not isinstance(raw[0], str):
        return Field("invalid", None, key, "Expected exactly one native text value.")
    return Field("present", raw[0], key)


def _position(tags: Mapping[str, object], key: str | None, style: str, index: int) -> Field[int]:
    if key is None:
        return Field("invalid", None, "", "No source configured.")
    if key not in tags:
        return Field("missing", None, key)
    if style == "id3":
        text = _single(tags, key)
        if text.state != "present" or text.value is None:
            return Field(text.state, None, key, text.reason)
        match = _ID3_POSITION.fullmatch(text.value)
        if match is None:
            return Field("invalid", None, key, "Expected an integer or number/total.")
        part = match[index + 1]
        return Field("missing", None, key) if part is None else Field("present", int(part), key)
    raw = tags[key]
    if isinstance(raw, (list, tuple)) and len(raw) == 1:
        pair = raw[0]
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and type(pair[index]) is int:
            return Field("present", pair[index], key)
    return Field("invalid", None, key, "Expected one native pair of integers.")


def map_metadata(
    record: Mapping[str, object], *, mappings: Mapping[str, FormatMapping] = DEFAULT_MAPPINGS
) -> Metadata:
    path, format_name = record.get("path"), record.get("format")
    if not isinstance(path, str) or not isinstance(format_name, str):
        raise MetadataError("A track requires text path and format fields.")
    raw = record.get("tags", {})
    if not isinstance(raw, Mapping):
        raise MetadataError("Track tags must be a mapping.")
    tags = cast(Mapping[str, object], raw)
    mapping = mappings.get(format_name)
    if mapping is None:
        raise MetadataError(f"No mapping configured for format {format_name!r}.")
    if not mapping.artist_separator:
        raise ValueError("Artist separator must not be empty.")
    keys = mapping.keys
    artists = _single(tags, keys.get("performers"))
    performers = Field(
        artists.state,
        tuple(item.strip(" ") for item in artists.value.split(mapping.artist_separator))
        if artists.value is not None
        else None,
        artists.source,
        artists.reason,
    )
    return Metadata(
        path,
        format_name,
        _single(tags, keys.get("title")),
        _single(tags, keys.get("composer")),
        _single(tags, keys.get("album")),
        _single(tags, keys.get("grouping")),
        performers,
        _single(tags, keys.get("recording_year")),
        _single(tags, keys.get("album_artist")),
        _position(tags, keys.get("track"), mapping.position_style, 0),
        _position(tags, keys.get("track"), mapping.position_style, 1),
        _position(tags, keys.get("disc"), mapping.position_style, 0),
        _position(tags, keys.get("disc"), mapping.position_style, 1),
    )
