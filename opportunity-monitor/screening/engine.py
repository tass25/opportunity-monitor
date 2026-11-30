"""
Screening engine — scores and ranks opportunities against a profile.

The engine:
    1. Loads a ScreeningProfile (from YAML)
    2. Runs every registered Rule against each opportunity
    3. Computes a weighted score (0–100)
    4. Assigns a verdict (High / Medium / Low / Excluded)
    5. Stores the score, verdict, and per-rule breakdown

The engine is stateless — same input always produces same output.
Rules are registered in DEFAULT_RULES; add a new class there to extend.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import structlog

from screening.profile import ScreeningProfile
from screening.rules import (
    DataCompletenessRule,
    DeadlineFeasibilityRule,
    GeographicRelevanceRule,
    NoticeActionabilityRule,
    OpportunityValueRule,
    Rule,
    RuleResult,
    SectorFitRule,
)

logger = structlog.get_logger()

# All rules the engine runs — add new rules here
DEFAULT_RULES: list[Rule] = [
    DeadlineFeasibilityRule(),
    GeographicRelevanceRule(),
    SectorFitRule(),
    NoticeActionabilityRule(),
    DataCompletenessRule(),
    OpportunityValueRule(),
]

PROFILES_DIR = Path(__file__).resolve().parent.parent / "config" / "screening_profiles"


@dataclass(frozen=True)
class ScreeningResult:
    """Final screening output for one opportunity."""

    score: float                    # 0–100
    verdict: str                    # High / Medium / Low / Excluded
    breakdown: list[RuleResult]     # per-rule detail


class ScreeningEngine:
    """
    Scores opportunities against a configurable profile.

    Usage:
        engine = ScreeningEngine.load("deloitte_tunisie")
        result = engine.screen(opportunity)
        # result.score = 82.5, result.verdict = "High"
        # result.breakdown = [RuleResult(...), ...]
    """

    def __init__(self, profile: ScreeningProfile, rules: list[Rule] | None = None):
        self.profile = profile
        self.rules = rules or DEFAULT_RULES

    @classmethod
    def load(cls, profile_name: str) -> ScreeningEngine:
        """Load an engine from a named profile in config/screening_profiles/."""
        path = PROFILES_DIR / f"{profile_name}.yaml"
        if not path.exists():
            raise FileNotFoundError(f"Screening profile not found: {path}")
        profile = ScreeningProfile.from_yaml(path)
        logger.info("screening_profile_loaded", name=profile.name, path=str(path))
        return cls(profile)

    def screen(self, opp) -> ScreeningResult:
        """Score a single opportunity against all rules."""
        results: list[RuleResult] = []
        total_weighted = 0.0
        total_weight = 0
        hard_exclude = False

        for rule in self.rules:
            result = rule.score(opp, self.profile)
            results.append(result)

            if result.weight > 0:
                total_weighted += result.score * result.weight
                total_weight += result.weight

            # Expired deadlines and already-decided notices can never be actionable
            if result.score == 0.0 and rule.name in ("deadline_feasibility", "notice_actionability"):
                hard_exclude = True

        score = round((total_weighted / total_weight) * 100, 1) if total_weight > 0 else 0.0
        verdict = "Excluded" if hard_exclude else self._verdict(score)

        return ScreeningResult(score=score, verdict=verdict, breakdown=results)

    def _verdict(self, score: float) -> str:
        """Map a 0–100 score to a human verdict."""
        if score >= self.profile.verdict_high:
            return "High"
        if score >= self.profile.verdict_medium:
            return "Medium"
        if score >= self.profile.verdict_low:
            return "Low"
        return "Excluded"

    @staticmethod
    def breakdown_to_json(breakdown: list[RuleResult]) -> str:
        """Serialize the breakdown for DB storage."""
        return json.dumps(
            [
                {
                    "rule": r.rule_name,
                    "score": r.score,
                    "weight": r.weight,
                    "reason": r.reason,
                }
                for r in breakdown
            ],
            ensure_ascii=False,
        )

    @staticmethod
    def breakdown_from_json(raw: str | None) -> list[dict]:
        """Deserialize a stored breakdown for display."""
        if not raw:
            return []
        return json.loads(raw)
