"""Structured rule registries for TagMuse parsing.

The rules package provides declarative, maintainable rule sets for:
- annotations: stripping parenthesized work-body annotations
- family: classifying works into family categories
- performers: classifying performer names as person/ensemble
"""

from tag_muse.rules.annotations import ANNOTATION_REGISTRY, strip_annotations
from tag_muse.rules.base import CallableRule, RegexRule, Rule, RuleMatch, RuleRegistry
from tag_muse.rules.family import FAMILY_REGISTRY, classify_family, extract_work_number
from tag_muse.rules.performers import (
    DEFAULT_ENSEMBLE_PATTERNS,
    DEFAULT_PERFORMER_OVERRIDES,
    PerformerKind,
    classify_performer,
)

__all__ = [
    "Rule",
    "RuleMatch",
    "RuleRegistry",
    "RegexRule",
    "CallableRule",
    "ANNOTATION_REGISTRY",
    "strip_annotations",
    "FAMILY_REGISTRY",
    "classify_family",
    "extract_work_number",
    "classify_performer",
    "PerformerKind",
    "DEFAULT_ENSEMBLE_PATTERNS",
    "DEFAULT_PERFORMER_OVERRIDES",
]
