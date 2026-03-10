"""
Fact Extraction — Extracts structured knowledge from conversations.

Uses the local LLM to identify and categorize persistent facts
like user preferences, project details, decisions, and instructions.
"""

import httpx
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import uuid4


class FactCategory(str, Enum):
    PREFERENCE = "preference"
    PROJECT = "project"
    DECISION = "decision"
    PERSONAL = "personal"
    TECHNICAL = "technical"
    INSTRUCTION = "instruction"
    OTHER = "other"


@dataclass
class ExtractedFact:
    content: str
    category: FactCategory
    confidence: float = 0.8
    id: str = field(default_factory=lambda: str(uuid4()))
    created_at: datetime = field(default_factory=datetime.utcnow)


EXTRACTION_PROMPT = """Analyze this conversation and extract important, reusable facts.

CONVERSATION:
{conversation}

Extract ONLY concrete, verifiable facts. Output as JSON array:
[
  {{"fact": "description", "category": "preference|project|decision|personal|technical|instruction", "confidence": 0.8}},
  ...
]

Categories:
- preference: User likes/dislikes, coding style, tool preferences
- project: Project architecture, tech stack, file structure
- decision: Choices made (database, framework, approach)
- personal: Name, role, company, timezone
- technical: API endpoints, config values, environment details
- instruction: Standing orders ("always use TypeScript", "prefer functional style")

If no facts found, output: []

JSON:"""


class FactExtractor:
    """Extracts structured facts from conversations using local LLMs."""

    def __init__(self, base_url: str = "http://localhost:11434", model: str = "qwen2.5:7b"):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.client = httpx.AsyncClient(timeout=60.0)

    async def extract(self, messages: list[dict]) -> list[ExtractedFact]:
        """Extract facts from a list of conversation messages."""
        conversation = self._format_messages(messages)

        # Skip very short conversations
        if len(conversation) < 100:
            return []

        prompt = EXTRACTION_PROMPT.format(conversation=conversation)

        try:
            result = await self._generate(prompt)
            return self._parse_facts(result)
        except Exception:
            # Fallback to heuristic extraction
            return self._extract_heuristic(messages)

    async def _generate(self, prompt: str) -> str:
        url = f"{self.base_url}/v1/chat/completions"

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a fact extraction engine. Output valid JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "max_tokens": 1024,
            "stream": False,
        }

        resp = await self.client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()

    def _parse_facts(self, text: str) -> list[ExtractedFact]:
        """Parse JSON output from the LLM."""
        # Try to extract JSON from the response
        json_match = re.search(r"\[.*\]", text, re.DOTALL)
        if not json_match:
            return []

        try:
            raw = json.loads(json_match.group())
        except json.JSONDecodeError:
            return []

        facts = []
        for item in raw:
            if not isinstance(item, dict):
                continue

            content = item.get("fact", "").strip()
            if len(content) < 10:
                continue

            category_str = item.get("category", "other").lower()
            try:
                category = FactCategory(category_str)
            except ValueError:
                category = FactCategory.OTHER

            confidence = float(item.get("confidence", 0.7))
            confidence = max(0.0, min(1.0, confidence))

            facts.append(
                ExtractedFact(
                    content=content,
                    category=category,
                    confidence=confidence,
                )
            )

        return facts

    def _extract_heuristic(self, messages: list[dict]) -> list[ExtractedFact]:
        """Fallback: extract facts using simple pattern matching."""
        facts = []
        patterns = {
            FactCategory.PREFERENCE: ["i prefer", "i like", "i use", "i always", "my favorite"],
            FactCategory.PERSONAL: ["my name is", "i work at", "i'm a", "i am a"],
            FactCategory.PROJECT: ["the project", "our stack", "we're using", "the app"],
            FactCategory.DECISION: ["we decided", "let's use", "going with", "chosen"],
            FactCategory.INSTRUCTION: ["always ", "never ", "make sure to", "remember to"],
        }

        for msg in messages:
            if msg.get("role") != "user":
                continue
            content = msg.get("content", "")
            lower = content.lower()

            for category, keywords in patterns.items():
                for kw in keywords:
                    if kw in lower:
                        # Extract the sentence containing the keyword
                        for sentence in re.split(r"[.!?\n]", content):
                            if kw in sentence.lower() and len(sentence.strip()) > 15:
                                facts.append(
                                    ExtractedFact(
                                        content=sentence.strip(),
                                        category=category,
                                        confidence=0.5,
                                    )
                                )
                                break

        return facts

    def _format_messages(self, messages: list[dict]) -> str:
        lines = []
        for msg in messages:
            role = msg.get("role", "unknown").upper()
            content = msg.get("content", "")
            lines.append(f"{role}: {content}")
        return "\n\n".join(lines)

    async def close(self):
        await self.client.aclose()
