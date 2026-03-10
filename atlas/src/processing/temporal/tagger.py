"""
Temporal Tagger — Staleness scoring and temporal awareness.

This is the secret weapon. If an architectural decision was made and then
6 months later the service was completely rewritten, the old decision is
misleading if surfaced without context.

Staleness is computed from:
  1. Age — how old is this content?
  2. File churn — have the files this references changed a lot since?
  3. Superseding content — are there newer docs/PRs that explicitly replace this?
  4. Activity signals — is the related service/project still active?
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.core.config import get_settings
from src.core.logging import get_logger
from src.core.models import Chunk, StalenessScore, SourceType

logger = get_logger(__name__)

# Weight factors for staleness computation
AGE_WEIGHT = 0.3
CHURN_WEIGHT = 0.3
SUPERSEDED_WEIGHT = 0.3
ACTIVITY_WEIGHT = 0.1


class TemporalTagger:
    """Computes staleness scores for chunks."""

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id
        settings = get_settings()
        self.staleness_threshold_days = settings.staleness_threshold_days

    def tag_chunks(
        self,
        chunks: list[Chunk],
        file_churn_data: dict[str, float] | None = None,
        superseding_map: dict[str, list[str]] | None = None,
    ) -> None:
        """
        Compute staleness scores for a list of chunks. Modifies in place.

        Args:
            chunks: Chunks to tag
            file_churn_data: Map of source_id → changes_per_month for referenced files
            superseding_map: Map of source_id → list of newer source_ids that replace it
        """
        file_churn_data = file_churn_data or {}
        superseding_map = superseding_map or {}

        for chunk in chunks:
            score = self.compute_staleness(chunk, file_churn_data, superseding_map)
            chunk.metadata.staleness = score

    def compute_staleness(
        self,
        chunk: Chunk,
        file_churn_data: dict[str, float] | None = None,
        superseding_map: dict[str, list[str]] | None = None,
    ) -> StalenessScore:
        """
        Compute a staleness score for a single chunk.

        Returns a score between 0.0 (fresh) and 1.0 (very stale).
        """
        file_churn_data = file_churn_data or {}
        superseding_map = superseding_map or {}

        now = datetime.now(timezone.utc)
        created = chunk.metadata.timestamp.replace(tzinfo=timezone.utc)
        age_days = (now - created).days

        # 1. Age component (linear decay over threshold period)
        age_score = min(age_days / self.staleness_threshold_days, 1.0)

        # 2. File churn component
        churn_rate = file_churn_data.get(chunk.metadata.source_id, 0.0)
        # Normalize: >10 changes/month → fully stale
        churn_score = min(churn_rate / 10.0, 1.0) if churn_rate > 0 else 0.0

        # 3. Superseded component
        superseded_by = superseding_map.get(chunk.metadata.source_id, [])
        superseded_score = 1.0 if superseded_by else 0.0

        # 4. Source-type adjustment
        # Code files get stale faster than architectural decisions
        type_factor = self._type_decay_factor(chunk.metadata.source_type)

        # Weighted combination
        raw_score = (
            age_score * AGE_WEIGHT * type_factor
            + churn_score * CHURN_WEIGHT
            + superseded_score * SUPERSEDED_WEIGHT
            + (1.0 - type_factor) * ACTIVITY_WEIGHT  # Less active types decay slower
        )

        final_score = min(max(raw_score, 0.0), 1.0)

        # Build reason string
        reasons = []
        if age_days > self.staleness_threshold_days:
            reasons.append(f"Content is {age_days} days old (threshold: {self.staleness_threshold_days})")
        if churn_rate > 2:
            reasons.append(f"Referenced files changed {churn_rate:.1f} times/month since")
        if superseded_by:
            reasons.append(f"Superseded by: {', '.join(superseded_by[:3])}")
        if not reasons:
            reasons.append("Content appears current")

        return StalenessScore(
            score=round(final_score, 3),
            reason="; ".join(reasons),
            last_checked=now,
            superseded_by=superseded_by,
            file_churn_rate=churn_rate,
        )

    @staticmethod
    def _type_decay_factor(source_type: SourceType) -> float:
        """
        How fast does this type of content become stale?
        Higher = decays faster.
        """
        fast_decay = {
            SourceType.GITHUB_COMMIT,
            SourceType.GITHUB_FILE,
            SourceType.SLACK_MESSAGE,
        }
        medium_decay = {
            SourceType.GITHUB_PR,
            SourceType.GITHUB_ISSUE,
            SourceType.JIRA_TICKET,
            SourceType.SLACK_THREAD,
        }
        slow_decay = {
            SourceType.DOCUMENT,
            SourceType.CONFLUENCE_PAGE,
            SourceType.NOTION_PAGE,
            SourceType.JIRA_EPIC,
        }

        if source_type in fast_decay:
            return 1.2
        elif source_type in medium_decay:
            return 1.0
        elif source_type in slow_decay:
            return 0.6
        return 1.0

    def is_likely_outdated(self, chunk: Chunk) -> bool:
        """Quick check: is this chunk probably outdated?"""
        return chunk.metadata.staleness.score > 0.7

    def get_temporal_context(self, chunk: Chunk) -> str:
        """
        Generate a human-readable temporal context note for a chunk.
        Used in the system prompt to give the LLM context about freshness.
        """
        staleness = chunk.metadata.staleness
        age = chunk.metadata.age_days

        if staleness.score < 0.2:
            return f"(Recent — {age} days old)"
        elif staleness.score < 0.5:
            return f"(Moderately recent — {age} days old)"
        elif staleness.score < 0.7:
            freshness_note = f"(Aging — {age} days old"
            if staleness.reason:
                freshness_note += f"; {staleness.reason}"
            return freshness_note + ")"
        else:
            freshness_note = f"⚠️ POTENTIALLY OUTDATED — {age} days old"
            if staleness.superseded_by:
                freshness_note += f"; superseded by {', '.join(staleness.superseded_by[:2])}"
            if staleness.file_churn_rate > 2:
                freshness_note += f"; referenced files changed {staleness.file_churn_rate:.0f}x/month"
            return f"({freshness_note})"
