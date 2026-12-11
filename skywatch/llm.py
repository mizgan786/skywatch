"""Thin client for a vision-capable model API: Anthropic Messages or OpenAI Chat Completions.

Provider choice:
  SKYWATCH_PROVIDER=openai|anthropic   (optional; wins if set)
  otherwise whichever key is present: ANTHROPIC_API_KEY, else OPENAI_API_KEY.
SKYWATCH_LLM_MODEL overrides the default model for the chosen provider.

Callers pass Messages-API style content blocks (text / base64 image); this module converts them for
OpenAI. Failures raise LLMError with a message that is safe to show the person using the app.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODEL = {"anthropic": "claude-haiku-5-5", "openai": "gpt-4o-mini"}
KEY_VAR = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}


class LLMError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


class LLM:
    def __init__(self):
        env = os.environ.get
        self.keys = {p: env(v, "").strip() for p, v in KEY_VAR.items()}
        want = env("SKYWATCH_PROVIDER", "").strip().lower()
        if want in KEY_VAR:
            self.provider = want
        else:
            self.provider = "anthropic" if self.keys["anthropic"] or not self.keys["openai"] else "openai"
        self.model = env("SKYWATCH_LLM_MODEL", "").strip() or DEFAULT_MODEL[self.provider]
        self.timeout = float(env("SKYWATCH_LLM_TIMEOUT", "60"))

    @property
    def key(self) -> str:
        return self.keys[self.provider]

    @key.setter
    def key(self, value: str):          # used by tests
        self.keys[self.provider] = value

    @property
    def available(self) -> bool:
        return bool(self.key)

    # ------------------------------------------------------------------ request building
    def _request(self, system: str, content, max_tokens: int):
        if self.provider == "openai":
            if isinstance(content, str):
                parts = content
            else:
                parts = []
                for b in content:
                    if b.get("type") == "image":
                        s = b["source"]
                        parts.append({"type": "image_url",
                                      "image_url": {"url": f"data:{s['media_type']};base64,{s['data']}"}})
                    else:
                        parts.append({"type": "text", "text": b.get("text", "")})
            # reasoning models spend part of the budget thinking, so leave generous room
            body = {"model": self.model, "max_completion_tokens": max_tokens * 3,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": parts}]}
            headers = {"content-type": "application/json", "authorization": f"Bearer {self.key}"}
            return OPENAI_URL, body, headers
        body = {"model": self.model, "max_tokens": max_tokens, "system": system,
                "messages": [{"role": "user", "content": content}]}
        headers = {"content-type": "application/json", "x-api-key": self.key, "anthropic-version": "2023-06-01"}
        return API_URL, body, headers

    def _text(self, data: dict) -> str:
        if self.provider == "openai":
            msg = ((data.get("choices") or [{}])[0]).get("message") or {}
            return (msg.get("content") or "").strip()
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()

    # ------------------------------------------------------------------ call
    def complete(self, system: str, content, max_tokens: int = 500, retries: int = 2) -> str:
        """content is a string or a list of Messages-API content blocks (text / base64 image)."""
        if not self.available:
            raise LLMError("The server has no API key, so it cannot look at video frames. Set OPENAI_API_KEY "
                           "or ANTHROPIC_API_KEY and restart.", 503)
        label = "OpenAI" if self.provider == "openai" else "Anthropic"
        url, body, headers = self._request(system, content, max_tokens)
        payload = json.dumps(body).encode()
        last = None
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=payload, method="POST", headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    data = json.load(r)
                text = self._text(data)
                if not text:
                    raise LLMError("The model returned an empty answer.", 502)
                return text
            except urllib.error.HTTPError as e:
                detail, code = "", ""
                try:
                    err = json.load(e).get("error", {})
                    detail, code = err.get("message", ""), str(err.get("code") or err.get("type") or "")
                except Exception:
                    pass
                if e.code in (401, 403):
                    raise LLMError(f"The {label} API key was rejected. Check {KEY_VAR[self.provider]}.", 503)
                if e.code == 404 or code == "model_not_found":
                    raise LLMError(f"Model '{self.model}' was not found or your key can't use it. Set "
                                   "SKYWATCH_LLM_MODEL to a vision-capable model you have access to.", 503)
                if code == "insufficient_quota":
                    raise LLMError(f"Your {label} account is out of credit or over its spending limit.", 503)
                if e.code == 400:
                    raise LLMError(f"The model rejected this request: {detail or 'bad request'}", 400)
                last = LLMError(f"The model service returned {e.code}. {detail}".strip(), 502)
                if e.code in (429, 500, 502, 503, 529) and attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise last
            except LLMError:
                raise
            except Exception as e:  # timeouts, DNS, connection resets
                last = LLMError(f"Could not reach the model service ({type(e).__name__}).", 502)
                if attempt < retries:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise last
        raise last or LLMError("Unknown model error.", 502)
