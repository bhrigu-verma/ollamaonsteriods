"""
Intent Classifier — Classifies user requests by task type for model routing.

Uses a combination of keyword heuristics and (optionally) a lightweight
classifier model to determine the best model for each request.
"""

import re
from enum import Enum
from typing import Optional


class TaskType(str, Enum):
    CODE = "code"
    CREATIVE = "creative"
    ANALYSIS = "analysis"
    CONVERSATION = "conversation"
    MATH = "math"
    SUMMARIZATION = "summarization"
    TRANSLATION = "translation"
    UNKNOWN = "unknown"


# Keyword patterns for each task type
TASK_PATTERNS: dict[TaskType, list[str]] = {
    TaskType.CODE: [
        r"\bcode\b", r"\bfunction\b", r"\bimplement\b", r"\bdebug\b",
        r"\brefactor\b", r"\bcompile\b", r"\balgorithm\b", r"\bapi\b",
        r"\btypescript\b", r"\bpython\b", r"\brust\b", r"\bjavascript\b",
        r"\breact\b", r"\bnext\.?js\b", r"\bdocker\b", r"\bsql\b",
        r"```", r"\bdef\s", r"\bfn\s", r"\bclass\s", r"\bimport\s",
    ],
    TaskType.MATH: [
        r"\bcalculate\b", r"\bequation\b", r"\bformula\b", r"\bderivative\b",
        r"\bintegral\b", r"\bprobability\b", r"\bstatistics\b", r"\bmatrix\b",
        r"\bproof\b", r"\bsolve\b", r"\bcompute\b",
    ],
    TaskType.CREATIVE: [
        r"\bstory\b", r"\bpoem\b", r"\bcreative\b", r"\bfiction\b",
        r"\bnarrative\b", r"\bcharacter\b", r"\bplot\b", r"\bessay\b",
        r"\bblog\s?post\b", r"\barticle\b", r"\bwrite\s+me\b",
    ],
    TaskType.ANALYSIS: [
        r"\banalyze\b", r"\bcompare\b", r"\bevaluate\b", r"\bassess\b",
        r"\bpros\s+and\s+cons\b", r"\btradeoff\b", r"\bbenchmark\b",
        r"\bresearch\b", r"\binvestigate\b",
    ],
    TaskType.SUMMARIZATION: [
        r"\bsummarize\b", r"\bsummary\b", r"\btl;?dr\b",
        r"\bkey\s+points\b", r"\bmain\s+takeaways\b",
    ],
    TaskType.TRANSLATION: [
        r"\btranslate\b", r"\btranslation\b",
        r"\bin\s+(spanish|french|german|japanese|chinese|korean|italian|portuguese)\b",
        r"\bto\s+english\b",
    ],
}


class IntentClassifier:
    """Classifies user messages by task type for intelligent model routing."""

    def classify(self, text: str) -> TaskType:
        """Classify a user message into a task type."""
        lower = text.lower()

        # Score each task type
        scores: dict[TaskType, int] = {}
        for task_type, patterns in TASK_PATTERNS.items():
            score = sum(1 for p in patterns if re.search(p, lower))
            if score > 0:
                scores[task_type] = score

        if not scores:
            return TaskType.CONVERSATION

        # Return the task type with the highest score
        return max(scores, key=scores.get)  # type: ignore

    def classify_with_confidence(self, text: str) -> tuple[TaskType, float]:
        """Classify with a confidence score (0-1)."""
        lower = text.lower()

        scores: dict[TaskType, int] = {}
        total_matches = 0
        for task_type, patterns in TASK_PATTERNS.items():
            score = sum(1 for p in patterns if re.search(p, lower))
            if score > 0:
                scores[task_type] = score
                total_matches += score

        if not scores:
            return TaskType.CONVERSATION, 0.5

        best_type = max(scores, key=scores.get)  # type: ignore
        confidence = scores[best_type] / max(total_matches, 1)
        confidence = min(1.0, confidence * 1.5)  # Boost slightly

        return best_type, confidence
