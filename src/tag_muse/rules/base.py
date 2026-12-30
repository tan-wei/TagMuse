"""Structured Rule Registry for TagMuse parsing rules.

Each rule is a dataclass with a declarative pattern and an extraction function.
Rules are organized into registries by category and executed in priority order.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


class ParseError(ValueError):
    """Structured parse error with a machine-readable code and human message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class RuleMatch:
    """The result of a successful rule application."""

    rule_name: str
    extracted: dict[str, Any]
    remaining_input: str


class Rule(Protocol):
    """Protocol for a parsing rule: match against input and extract values.

    Each rule must have:
    - name: unique identifier
    - priority: lower = higher priority (executed first)
    - terminal: if True, no further rules are tried after this matches

    The attributes are read-only: rules are frozen dataclasses, and the registry
    only ever reads them. Declaring them writable would make every immutable
    rule fail to satisfy the protocol.
    """

    @property
    def name(self) -> str: ...
    @property
    def priority(self) -> int: ...
    @property
    def terminal(self) -> bool: ...

    def match(self, text: str) -> bool: ...
    def extract(self, text: str) -> dict[str, Any]: ...


@dataclass(frozen=True)
class RegexRule:
    """A rule that uses a regex pattern for matching and extraction."""

    name: str
    pattern: str
    priority: int = 0
    terminal: bool = True
    extraction_map: dict[str, int | str] = field(default_factory=dict)
    _compiled: re.Pattern[str] = field(init=False, repr=False, compare=False)
    # extraction_map: group_name_or_index -> extracted_key
    # e.g. {"kind": "librettist"} inserts literal value
    # e.g. {"text_author": 1} uses regex group 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "_compiled", re.compile(self.pattern))

    def _extract_from_match(self, match: re.Match[str]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, source in self.extraction_map.items():
            if isinstance(source, str):
                result[key] = source
            else:
                group = match.group(source)
                result[key] = group.strip() if group else ""
        return result

    def apply(self, text: str) -> dict[str, Any] | None:
        """Match and extract in a single regex pass, returning None on miss."""
        match = self._compiled.match(text)
        if match is None:
            return None
        return self._extract_from_match(match)

    def match(self, text: str) -> bool:
        return self._compiled.match(text) is not None

    def extract(self, text: str) -> dict[str, Any]:
        match = self._compiled.match(text)
        if match is None:
            return {}
        return self._extract_from_match(match)


@dataclass(frozen=True)
class CallableRule:
    """A rule that uses custom match/extract callables."""

    name: str
    match_fn: Callable[[str], bool]
    extract_fn: Callable[[str], dict[str, Any]]
    priority: int = 0
    terminal: bool = True

    def match(self, text: str) -> bool:
        return self.match_fn(text)

    def extract(self, text: str) -> dict[str, Any]:
        return self.extract_fn(text)


@dataclass
class RuleRegistry:
    """An ordered collection of rules executed in priority order.

    Supports two modes:
    - first_match: stop at the first rule where match() returns True
    - consume_all: apply all matching rules, stripping matched portions
    """

    name: str
    rules: list[Rule] = field(default_factory=list)

    def add(self, rule: Rule) -> None:
        self.rules.append(rule)
        self.rules.sort(key=lambda r: r.priority)

    def apply_first(self, text: str) -> RuleMatch | None:
        """Try each rule in priority order, returning the first match."""
        for rule in self.rules:
            if isinstance(rule, RegexRule):
                extracted = rule.apply(text)
                if extracted is not None:
                    return RuleMatch(
                        rule_name=rule.name,
                        extracted=extracted,
                        remaining_input=text,  # caller handles stripping
                    )
            elif rule.match(text):
                return RuleMatch(
                    rule_name=rule.name,
                    extracted=rule.extract(text),
                    remaining_input=text,  # caller handles stripping
                )
        return None

    def apply_all(self, text: str) -> list[RuleMatch]:
        """Apply all matching rules, returning all results."""
        results: list[RuleMatch] = []
        for rule in self.rules:
            if isinstance(rule, RegexRule):
                extracted = rule.apply(text)
                if extracted is None:
                    continue
                results.append(
                    RuleMatch(
                        rule_name=rule.name,
                        extracted=extracted,
                        remaining_input=text,
                    )
                )
                if rule.terminal:
                    break
            elif rule.match(text):
                results.append(
                    RuleMatch(
                        rule_name=rule.name,
                        extracted=rule.extract(text),
                        remaining_input=text,
                    )
                )
                if rule.terminal:
                    break
        return results
