"""
Screening profile — configuration that drives all scoring decisions.

A profile is a YAML file that defines:
    - Rule weights (which dimensions matter most)
    - Geographic targets (primary/secondary markets)
    - Sector preferences (core vs excluded)
    - Threshold values (deadline windows, minimum contract value)

The same screening engine works for any organisation —
swap the YAML file, get different results.

Profiles live in config/screening_profiles/.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class ScreeningProfile:
    """All configuration for the screening engine, loaded from YAML."""

    name: str
    description: str

    # Rule weights — keys must match Rule.name values
    weights: dict[str, int] = field(default_factory=dict)

    # Geographic targeting
    geo_primary: set[str] = field(default_factory=set)
    geo_secondary: set[str] = field(default_factory=set)

    # Sector targeting
    sectors_core: set[str] = field(default_factory=set)
    sectors_excluded: set[str] = field(default_factory=set)

    # Deadline thresholds (days)
    deadline_min_days: int = 7
    deadline_ideal_min_days: int = 14

    # Value thresholds
    value_min_threshold: float = 50_000
    value_preferred_min: float = 500_000

    # Verdict thresholds (0–100 scale)
    verdict_high: int = 75
    verdict_medium: int = 50
    verdict_low: int = 25

    @classmethod
    def from_yaml(cls, path: str | Path) -> ScreeningProfile:
        """Load a screening profile from a YAML file."""
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        return cls(
            name=raw.get("name", "Unknown"),
            description=raw.get("description", ""),
            weights=raw.get("weights", {}),
            geo_primary={c.lower() for c in raw.get("geography", {}).get("primary", [])},
            geo_secondary={c.lower() for c in raw.get("geography", {}).get("secondary", [])},
            sectors_core=set(raw.get("sectors", {}).get("core", [])),
            sectors_excluded=set(raw.get("sectors", {}).get("excluded", [])),
            deadline_min_days=raw.get("deadline", {}).get("min_days", 7),
            deadline_ideal_min_days=raw.get("deadline", {}).get("ideal_min_days", 14),
            value_min_threshold=raw.get("value", {}).get("min_threshold", 50_000),
            value_preferred_min=raw.get("value", {}).get("preferred_min", 500_000),
            verdict_high=raw.get("verdicts", {}).get("high", 75),
            verdict_medium=raw.get("verdicts", {}).get("medium", 50),
            verdict_low=raw.get("verdicts", {}).get("low", 25),
        )
