"""Optional LLM layer.

The agent is fully functional without it (rules + SQLite index). When
ANTHROPIC_API_KEY is set, the LLM is used for two jobs only:
  * polishing the one-sentence video summary, and
  * answering questions the structured router could not (retrieval-augmented:
    it sees only the retrieved log / alert lines, never raw guesses).
Every call is time-boxed and any failure silently falls back to the rules path.
"""
from __future__ import annotations

import json
import os
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"


class LLM:
    def __init__(self):
        self.key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        self.model = os.environ.get("SKYWATCH_LLM_MODEL", "claude-haiku-5-5")
        self.timeout = float(os.environ.get("SKYWATCH_LLM_TIMEOUT", "12"))

    @property
    def available(self) -> bool:
        return bool(self.key)

    def complete(self, system: str, user: str, max_tokens: int = 300):
        if not self.available:
            return None
        body = json.dumps({"model": self.model, "max_tokens": max_tokens, "system": system,
                           "messages": [{"role": "user", "content": user}]}).encode()
        req = urllib.request.Request(API_URL, data=body, method="POST", headers={
            "content-type": "application/json", "x-api-key": self.key, "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)
            return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip() or None
        except Exception:
            return None

    # -- the two jobs ------------------------------------------------------------
    def polish_summary(self, facts: str, draft: str):
        return self.complete(
            "You write one-sentence summaries of a drone security patrol for a property owner. "
            "Use only the facts given. Exactly one sentence, under 45 words, plain language, no markdown.",
            f"Facts:\n{facts}\n\nDraft summary:\n{draft}\n\nRewrite as one sentence.", 120)

    def answer(self, question: str, context: str):
        return self.complete(
            "You are the analyst for a drone security system. Answer the question using ONLY the log and alert "
            "lines provided. Quote times as HH:MM. If the lines do not contain the answer, say so. "
            "Be concise (max 4 sentences), no markdown.",
            f"Question: {question}\n\nLogs and alerts:\n{context}", 260)
