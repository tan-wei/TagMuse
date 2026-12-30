"""Family classification rules.

Each rule classifies a work body into a `family` category.
Rules are tried in priority order; the first match wins.
"""

from __future__ import annotations

import re

from tag_muse.rules.base import RegexRule, RuleRegistry

# The trailing detail that identifies one work inside its type: a number, a key,
# a forces description, a catalogue, an annotation, a nickname. Album titles
# never carry it — they name the type and count it — so removing it is what
# leaves the type name behind.
#
# Order matters: the alternatives are tried left to right at each position, and
# the loop below repeats until nothing more matches, so a label such as
# "Piano Sonata No.14 in C-sharp Minor 'Moonlight', Op.27 No.2" loses every
# qualifier one at a time.
_TYPE_DETAIL = re.compile(
    r"(?:"
    r"\s+No\.?\s*[0-9]+[a-z]?"  # "No.14", "No.3a"
    r"|\s+[0-9]+[a-z]?\b"  # a bare number
    r"|\s+in\s+[A-G][^,;']*"  # "in C-sharp Minor"
    r"|\s+for\s+[^,;]+"  # "for Violin and Piano"
    r"|\s+from\s+[^,;]+"  # "from Das Orgel-Büchlein"
    r"|\s+on\s+(?:a|an|the)\s+[^,;]+"  # "on a Waltz by Anton Diabelli"
    r"|\s*\([^)]*\)"  # "(arranged for Piano)"
    r"|\s+'.*'"  # "'Moonlight'"
    r"|\s*,\s*.*"  # ", Op.27 No.2"
    r"|\s*;\s*.*"  # "; MWV R: 25"
    r")+$"
)


def work_type_name(body: str) -> str:
    """The generic type a single work belongs to, with its detail removed.

    ``"Piano Sonata No.14 in C-sharp Minor, Op.27 No.2"`` becomes ``"Piano
    Sonata"``; ``"Concerto for 2 Violins, Strings and Basso Continuo"`` becomes
    ``"Concerto"``. Album titles count works by this name ("2 Piano Sonatas"),
    so it is the term the counting form has to be checked against.

    The forces are dropped, not kept: the library counts by type and names the
    type alone.
    """
    text = body
    # Repeat until the string stops shrinking: each pass removes the trailing
    # qualifier that is furthest right, exposing the one before it.
    for _ in range(8):
        stripped = _TYPE_DETAIL.sub("", text)
        if stripped == text:
            break
        text = stripped
    return text.strip(" ,;")


def _make_family_registry() -> RuleRegistry:
    registry = RuleRegistry("family")

    # Priority 0: Piano Sonata No.N
    registry.add(
        RegexRule(
            name="piano_sonata",
            pattern=r"Piano Sonata No\.[0-9]+",
            priority=0,
            extraction_map={
                "family": "piano_sonata",
            },
        )
    )

    # Priority 1: String Quartet No.N
    registry.add(
        RegexRule(
            name="string_quartet",
            pattern=r"String Quartet No\.[0-9]+",
            priority=1,
            extraction_map={
                "family": "string_quartet",
            },
        )
    )

    # Priority 2: Clarinet Quintet (exact match)
    registry.add(
        RegexRule(
            name="clarinet_quintet",
            pattern=r"Clarinet Quintet",
            priority=2,
            extraction_map={
                "family": "clarinet_quintet",
            },
        )
    )

    # Priority 3: Generic Quintet for ...
    registry.add(
        RegexRule(
            name="quintet",
            pattern=r"Quintet for .+",
            priority=3,
            extraction_map={
                "family": "quintet",
            },
        )
    )

    return registry


FAMILY_REGISTRY = _make_family_registry()


def classify_family(body: str) -> str:
    """Classify a work body into a family category.

    Returns the family name (e.g. "piano_sonata") or "unclassified".
    """
    match = FAMILY_REGISTRY.apply_first(body)
    if match is None:
        return "unclassified"
    family: str = match.extracted.get("family", "unclassified")
    return family


_WORK_NUMBER = re.compile(r"No\.([0-9]+)")


def extract_work_number(body: str) -> int | None:
    """Extract the work number from a body like 'Piano Sonata No.14'."""
    num = _WORK_NUMBER.search(body)
    if num is None:
        return None
    return int(num.group(1))
