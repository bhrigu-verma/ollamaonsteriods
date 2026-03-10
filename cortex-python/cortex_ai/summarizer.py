"""
Hierarchical Summarization Prompts & Logic.

Provides carefully engineered prompts for each memory tier,
designed to preserve maximum information density while
compressing conversations to fit within context windows.
"""

import httpx
import json
from typing import Optional


# ═══════════════════════════════════════════════════════════════════════════
# Summarization Prompts — engineered for local models (7B-14B)
# ═══════════════════════════════════════════════════════════════════════════

SHORT_TERM_PROMPT = """Summarize this conversation segment concisely.
Preserve:
- Key decisions and conclusions
- Technical details (names, numbers, configurations)
- User preferences expressed
- Action items and next steps
- Any code snippets or commands mentioned

Conversation:
{conversation}

Write a dense, information-rich summary in 2-4 paragraphs. Do not use bullet points."""

SESSION_PROMPT = """Create a session summary from these conversation summaries.
This should capture the overall arc and most important outcomes.

Summaries to consolidate:
{summaries}

Write a cohesive session overview (3-5 paragraphs) that captures:
1. What the user was trying to accomplish
2. Key decisions made and their rationale
3. Important technical details and configurations
4. Unresolved questions or next steps
5. User preferences and working style observed"""

LONG_TERM_PROMPT = """Distill these session summaries into long-term knowledge.
Focus on patterns and persistent facts, not transient details.

Sessions:
{sessions}

Extract the most important enduring knowledge:
- User's persistent preferences and habits
- Recurring project details and architecture
- Standing decisions and conventions
- Technical environment details
- Communication style preferences

Write a compact knowledge base (2-3 paragraphs)."""


class Summarizer:
    """Handles summarization requests against a local LLM."""

    def __init__(self, base_url: str = "http://localhost:11434", model: str = "qwen2.5:7b"):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.client = httpx.AsyncClient(timeout=120.0)

    async def summarize_short_term(self, messages: list[dict]) -> str:
        """Summarize a batch of recent messages into a short-term summary."""
        conversation = self._format_messages(messages)
        prompt = SHORT_TERM_PROMPT.format(conversation=conversation)
        return await self._generate(prompt)

    async def summarize_session(self, short_term_summaries: list[str]) -> str:
        """Consolidate multiple short-term summaries into a session summary."""
        summaries = "\n\n---\n\n".join(
            f"Segment {i + 1}:\n{s}" for i, s in enumerate(short_term_summaries)
        )
        prompt = SESSION_PROMPT.format(summaries=summaries)
        return await self._generate(prompt)

    async def summarize_long_term(self, session_summaries: list[str]) -> str:
        """Distill session summaries into long-term knowledge."""
        sessions = "\n\n===\n\n".join(
            f"Session {i + 1}:\n{s}" for i, s in enumerate(session_summaries)
        )
        prompt = LONG_TERM_PROMPT.format(sessions=sessions)
        return await self._generate(prompt)

    async def _generate(self, prompt: str, system: Optional[str] = None) -> str:
        """Send a generation request to the LLM."""
        url = f"{self.base_url}/v1/chat/completions"

        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.3,
            "max_tokens": 1024,
            "stream": False,
        }

        try:
            resp = await self.client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()
        except Exception as e:
            # Fallback: return a simple concatenation
            return f"[Summarization failed: {e}]"

    def _format_messages(self, messages: list[dict]) -> str:
        """Format messages into a readable conversation transcript."""
        lines = []
        for msg in messages:
            role = msg.get("role", "unknown").upper()
            content = msg.get("content", "")
            lines.append(f"{role}: {content}")
        return "\n\n".join(lines)

    async def close(self):
        await self.client.aclose()
