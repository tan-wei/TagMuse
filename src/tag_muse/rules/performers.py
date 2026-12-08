"""Performer kind classification rules.

Determine whether a performer name refers to a person or an ensemble.
Two layers:
1. Exact overrides (e.g. "I Musici" -> "ensemble")
2. Pattern matching (regex-based classification)
"""

from __future__ import annotations

from typing import Literal

PerformerKind = Literal["person", "ensemble"]


def classify_performer(
    name: str,
    *,
    exact_overrides: dict[str, PerformerKind] | None = None,
    ensemble_patterns: tuple[str, ...] = (),
) -> PerformerKind | None:
    """Classify a performer name as 'person' or 'ensemble'.

    Returns None if the name cannot be classified by any rule.
    Exact overrides take precedence over pattern matching.
    """
    import re

    # Layer 1: Exact overrides
    if exact_overrides and name in exact_overrides:
        return exact_overrides[name]

    # Layer 2: Pattern matching
    for pattern in ensemble_patterns:
        if re.search(pattern, name):
            return "ensemble"

    return None


# Default ensemble patterns (from Policy)
DEFAULT_ENSEMBLE_PATTERNS: tuple[str, ...] = (
    r"\b(?:Quartet|Quartett|Quintet|Ensemble|Orchestra|Choir|Chorus|Philharmonic|Musici|Musiciens|Camerata|Consort|Soloists|Singers|Players)\b",
)

# Default exact overrides (from Policy)
DEFAULT_PERFORMER_OVERRIDES: dict[str, PerformerKind] = {
    "I Musici": "ensemble",
}
