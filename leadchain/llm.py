"""Local LLM client (OpenAI-compatible /chat/completions).

Used ONLY for judgement: relevance of a passage to the subject, and short
summaries. Everything mechanical is plain code.

HTTP 503 with "Loading" (model still loading) -> poll with exponential
backoff for up to LLM_LOADING_MAX_WAIT seconds (default 600 = 10 min), then
raise LLMUnavailable. Any other error raises too. Callers must not swallow it.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request

import config


class LLMUnavailable(RuntimeError):
    """The local LLM could not be used. Loud by design."""


class LLM:
    def __init__(self, base_url: str | None = None, model: str | None = None,
                 max_wait: float | None = None, enabled: bool = True, sleep=time.sleep, log=None):
        self.base_url = (base_url or config.LLM_BASE_URL).rstrip("/")
        self.model = model or config.LLM_MODEL
        self.max_wait = config.LLM_LOADING_MAX_WAIT if max_wait is None else max_wait
        self.enabled = enabled
        self.sleep = sleep
        self.log = log or (lambda m: print(m, file=sys.stderr))
        self.calls = 0

    # ------------------------------------------------------------ transport
    def _post(self, payload: dict) -> dict:
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            self.base_url + "/chat/completions", data=data, method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {config.LLM_API_KEY}"})
        # local endpoint: never through the outbound proxy
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        start = time.monotonic()
        delay = 2.0
        while True:
            try:
                with opener.open(req, timeout=config.LLM_TIMEOUT) as r:
                    return json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                body = e.read().decode(errors="replace") if e.fp else ""
                if e.code == 503 and "loading" in body.lower():
                    waited = time.monotonic() - start
                    if waited >= self.max_wait:
                        raise LLMUnavailable(
                            f"LLM at {self.base_url} still returned 503 'Loading' after "
                            f"{waited:.0f}s (limit {self.max_wait:.0f}s). Job NOT finished.") from None
                    wait = min(delay, max(0.0, self.max_wait - waited))
                    self.log(f"[llm] 503 Loading — model still loading, retrying in {wait:.0f}s "
                             f"({waited:.0f}/{self.max_wait:.0f}s)")
                    self.sleep(wait)
                    delay = min(delay * 2, 60)
                    continue
                raise LLMUnavailable(f"LLM HTTP {e.code}: {body[:300]}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                raise LLMUnavailable(f"LLM endpoint {self.base_url} unreachable: {e}") from None

    def chat(self, system: str, user: str, max_tokens: int = 300) -> str:
        if not self.enabled:
            raise LLMUnavailable("LLM disabled (--no-llm); heuristic path should have been used")
        out = self._post({"model": self.model, "temperature": 0.1, "max_tokens": max_tokens,
                          "messages": [{"role": "system", "content": system},
                                       {"role": "user", "content": user[:12000]}]})
        self.calls += 1
        try:
            return out["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, TypeError):
            raise LLMUnavailable(f"unexpected LLM response: {str(out)[:300]}") from None

    def health(self) -> None:
        """Fail loudly now rather than mid-run."""
        if self.enabled:
            self.chat("Reply with OK.", "ping", max_tokens=3)

    # ------------------------------------------------------------ judgement
    def judge(self, subject: str, context: str, passage: str) -> tuple[bool, float, str]:
        """Is this passage about THIS subject? Returns (relevant, score 0-1, reason)."""
        if not self.enabled:
            return heuristic_relevance(subject, passage)
        sys_p = ("You judge relevance for a research tool. Answer ONLY with JSON: "
                 '{"relevant": true|false, "score": 0..1, "reason": "<12 words"}. '
                 "Relevant means the passage is clearly about the named subject (not a namesake).")
        txt = self.chat(sys_p, f"Subject: {subject}\nContext: {context}\nPassage:\n{passage[:3000]}", 80)
        m = re.search(r"\{.*\}", txt, re.S)
        try:
            j = json.loads(m.group(0)) if m else {}
            return bool(j.get("relevant")), float(j.get("score", 0)), str(j.get("reason", ""))[:120]
        except (ValueError, TypeError):
            return heuristic_relevance(subject, passage)

    def summarise(self, text: str, max_words: int = 40) -> str:
        if not self.enabled:
            return heuristic_summary(text, max_words)
        return self.chat(f"Summarise factually in at most {max_words} words. No speculation. "
                         "Do not include addresses, phone numbers or emails.", text[:6000], 120)


# ------------------------------------------------------------ heuristics (no-LLM mode)
def heuristic_relevance(subject: str, passage: str) -> tuple[bool, float, str]:
    if "|" in subject:
        best = max((heuristic_relevance(s.strip(), passage) for s in subject.split("|") if s.strip()),
                   key=lambda x: x[1])
        return best
    from intl import fold
    p = fold(passage)
    subject = fold(subject)
    parts = [x for x in re.split(r"\s+", subject) if len(x) > 1]
    surname = parts[-1] if parts else ""
    full = subject in p
    hits = sum(1 for x in parts if x in p)
    score = 0.9 if full else (0.6 if surname and surname in p and hits >= 1 else 0.1 * hits)
    return score >= 0.6, round(score, 2), "name match" if full else "partial match"


def heuristic_summary(text: str, max_words: int = 40) -> str:
    words = " ".join(text.split()).split(" ")
    return " ".join(words[:max_words]) + ("…" if len(words) > max_words else "")
