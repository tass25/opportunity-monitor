"""
Screening rules — each rule scores one dimension of an opportunity.

Every rule implements the Rule protocol:
    - name: human-readable identifier
    - score(opp, profile) → RuleResult(score 0.0–1.0, reason)

Rules are pure functions of the data — no network calls, no LLM,
no side effects. They run in milliseconds.

Adding a new rule:
    1. Create a class implementing Rule
    2. Register it in engine.DEFAULT_RULES
    That's it — the engine picks it up automatically.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from core.models import Opportunity
    from screening.profile import ScreeningProfile


@dataclass(frozen=True)
class RuleResult:
    """Output of a single rule evaluation."""

    rule_name: str
    score: float       # 0.0 (worst) to 1.0 (best)
    weight: int        # from the profile — stored here for transparency
    reason: str        # human-readable explanation


@runtime_checkable
class Rule(Protocol):
    """Protocol that every screening rule must satisfy."""

    name: str

    def score(self, opp: Opportunity, profile: ScreeningProfile) -> RuleResult: ...


# ---------------------------------------------------------------------------
# Rule 1: Deadline Feasibility
# ---------------------------------------------------------------------------
class DeadlineFeasibilityRule:
    """
    Scores how much preparation time remains before the deadline.

    Expired tenders score 0 — they can't be bid on.
    Very close deadlines score low — not enough time to prepare.
    14–45 days is the sweet spot for most bid processes.
    """

    name = "deadline_feasibility"

    def score(self, opp: Opportunity, profile: ScreeningProfile) -> RuleResult:
        weight = profile.weights.get(self.name, 0)

        if opp.deadline is None:
            return RuleResult(self.name, 0.4, weight, "No deadline specified")

        days_left = (opp.deadline - datetime.now()).days

        if days_left < 0:
            return RuleResult(self.name, 0.0, weight, f"Expired {abs(days_left)}d ago")

        if days_left <= profile.deadline_min_days:
            return RuleResult(self.name, 0.2, weight, f"{days_left}d left — very tight")

        if days_left <= profile.deadline_ideal_min_days:
            return RuleResult(self.name, 0.5, weight, f"{days_left}d left — feasible but tight")

        if days_left <= 45:
            return RuleResult(self.name, 1.0, weight, f"{days_left}d left — comfortable")

        return RuleResult(self.name, 0.8, weight, f"{days_left}d left — far out, may change")


# ---------------------------------------------------------------------------
# Rule 2: Geographic Relevance
# ---------------------------------------------------------------------------
class GeographicRelevanceRule:
    """
    Scores how well the opportunity's country matches the target geography.

    Countries are grouped into tiers (primary, secondary) in the profile.
    Regional/multinational entries get a moderate score.
    """

    name = "geographic_relevance"

    def score(self, opp: Opportunity, profile: ScreeningProfile) -> RuleResult:
        weight = profile.weights.get(self.name, 0)

        if not opp.country:
            return RuleResult(self.name, 0.3, weight, "No country specified")

        country_lower = opp.country.strip().lower()

        if country_lower in profile.geo_primary:
            return RuleResult(self.name, 1.0, weight, f"{opp.country} — primary market")

        if country_lower in profile.geo_secondary:
            return RuleResult(self.name, 0.7, weight, f"{opp.country} — secondary market")

        # Regional entries like "Western and Central Africa", "Multinational"
        regional_keywords = {"multinational", "regional", "africa", "afrique", "global"}
        if any(kw in country_lower for kw in regional_keywords):
            return RuleResult(self.name, 0.6, weight, f"{opp.country} — regional")

        # Check language group as a weaker signal
        if opp.language_group == "FR":
            return RuleResult(self.name, 0.4, weight, f"{opp.country} — francophone, not in target list")

        return RuleResult(self.name, 0.0, weight, f"{opp.country} — outside target geography")


# ---------------------------------------------------------------------------
# Rule 3: Sector Fit
# ---------------------------------------------------------------------------
class SectorFitRule:
    """
    Scores whether the opportunity's sector tags match the client's service lines.

    Core sectors score highest. Unclassified gets a moderate score
    (unknown ≠ irrelevant). Excluded sectors score 0.
    """

    name = "sector_fit"

    def score(self, opp: Opportunity, profile: ScreeningProfile) -> RuleResult:
        weight = profile.weights.get(self.name, 0)

        if not opp.sector_tags:
            return RuleResult(self.name, 0.3, weight, "No sector tags")

        tags = {t.strip() for t in opp.sector_tags.split(",")}

        # Any excluded sector present (and no core sector) → 0
        has_core = bool(tags & profile.sectors_core)
        has_excluded = bool(tags & profile.sectors_excluded)

        if has_core and has_excluded:
            return RuleResult(
                self.name, 0.6, weight,
                f"Mixed — core: {tags & profile.sectors_core}, excluded: {tags & profile.sectors_excluded}",
            )

        if has_core:
            if len(tags & profile.sectors_core) >= 2:
                return RuleResult(self.name, 1.0, weight, f"Strong match: {tags & profile.sectors_core}")
            return RuleResult(self.name, 1.0, weight, f"Core sector: {tags & profile.sectors_core}")

        if has_excluded:
            return RuleResult(self.name, 0.0, weight, f"Excluded sector: {tags & profile.sectors_excluded}")

        if "Unclassified" in tags:
            return RuleResult(self.name, 0.3, weight, "Unclassified — may still be relevant")

        return RuleResult(self.name, 0.2, weight, f"Non-core sectors: {tags}")


# ---------------------------------------------------------------------------
# Rule 4: Notice Actionability
# ---------------------------------------------------------------------------
class NoticeActionabilityRule:
    """
    Scores whether the notice type is something that can be acted on.

    An RFP or ITB means there's an active tender to bid on.
    A Contract Award means the decision is already made — noise.
    """

    name = "notice_actionability"

    # Classified by what they mean operationally
    _HIGH = {
        "rfp", "itb", "invitation for bids", "appel d'offres",
        "appel d offres", "request for proposal", "marché en cours",
        "marche en cours", "procurement notice",
    }
    _MEDIUM = {
        "eoi", "expression of interest", "request for expression of interest",
        "ami", "appel a manifestation d'interet", "appel a manifestation d interet",
        "rfq", "request for quotation", "ic", "individual consultant",
        "individual contractor", "request for information",
    }
    _LOW = {
        "synopsis", "pre-information", "pré-information",
        "general procurement notice", "other",
    }
    _DEAD = {
        "contract award", "résultat de marché", "resultat de marche",
        "marché archivé", "marche archive", "award", "result",
    }

    def score(self, opp: Opportunity, profile: ScreeningProfile) -> RuleResult:
        weight = profile.weights.get(self.name, 0)

        if not opp.notice_type:
            return RuleResult(self.name, 0.4, weight, "No notice type specified")

        nt = opp.notice_type.strip().lower()

        if any(d in nt for d in self._DEAD):
            return RuleResult(self.name, 0.0, weight, f"Already decided: {opp.notice_type}")

        if any(h in nt for h in self._HIGH):
            return RuleResult(self.name, 1.0, weight, f"Active tender: {opp.notice_type}")

        if any(m in nt for m in self._MEDIUM):
            return RuleResult(self.name, 0.8, weight, f"Interest stage: {opp.notice_type}")

        if any(lo in nt for lo in self._LOW):
            return RuleResult(self.name, 0.5, weight, f"Early stage: {opp.notice_type}")

        return RuleResult(self.name, 0.5, weight, f"Unknown type: {opp.notice_type}")


# ---------------------------------------------------------------------------
# Rule 5: Data Completeness
# ---------------------------------------------------------------------------
class DataCompletenessRule:
    """
    Scores how much actionable information the opportunity contains.

    More fields filled = higher confidence in screening accuracy
    and more useful for the team reviewing it.
    """

    name = "data_completeness"

    _FIELDS = [
        "title", "description", "country", "deadline",
        "buyer", "value_amount", "url", "notice_type",
    ]

    def score(self, opp: Opportunity, profile: ScreeningProfile) -> RuleResult:
        weight = profile.weights.get(self.name, 0)

        filled = sum(1 for f in self._FIELDS if getattr(opp, f, None))
        ratio = filled / len(self._FIELDS)
        filled_names = [f for f in self._FIELDS if getattr(opp, f, None)]

        return RuleResult(
            self.name, round(ratio, 2), weight,
            f"{filled}/{len(self._FIELDS)} fields: {', '.join(filled_names)}",
        )


# ---------------------------------------------------------------------------
# Rule 6: Opportunity Value
# ---------------------------------------------------------------------------
class OpportunityValueRule:
    """
    Scores based on the monetary value when available.

    Only 4% of opportunities have a value field, so the weight
    should be low. Unknown value gets a neutral score (0.4)
    so it doesn't penalize the majority of records.
    """

    name = "opportunity_value"

    def score(self, opp: Opportunity, profile: ScreeningProfile) -> RuleResult:
        weight = profile.weights.get(self.name, 0)

        if opp.value_amount is None:
            return RuleResult(self.name, 0.4, weight, "No value specified")

        if opp.value_amount >= profile.value_preferred_min:
            return RuleResult(self.name, 1.0, weight, f"High value: {opp.value_amount:,.0f}")

        if opp.value_amount >= profile.value_min_threshold:
            return RuleResult(self.name, 0.6, weight, f"Moderate value: {opp.value_amount:,.0f}")

        return RuleResult(self.name, 0.3, weight, f"Low value: {opp.value_amount:,.0f}")
