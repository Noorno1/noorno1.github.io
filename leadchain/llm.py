"""Local LLM client (OpenAI-compatible /chat/completions).

Used ONLY for judgement: relevance of a passage to the subject, and short
summaries. Everything mechanical is plain code.

HTTP 503 with "Loading" (model still loading) -> poll with exponential
backoff for up to LLM_LOADING_MAX_WAIT seconds (default 600 = 10 min), then
raise LLMUnavailable. Any other error raises too. Callers must not swallow it.

Reasoning models (Qwen3 and similar):
  * before the first request, tools/wait_for_qwen.py (or LEADCHAIN_LLM_WAIT_SCRIPT)
    waits up to LLM_LOADING_MAX_WAIT for the server, then fails loudly;
  * "chat_template_kwargs": {"enable_thinking": false} is sent, and dropped
    automatically if the server rejects it;
  * message.content may be null: fall back to reasoning_content, strip
    <think>…</think>, and raise LLMUnavailable (never crash) if nothing is left.
--no-llm never contacts the server.
"""
from __future__ import annotations

import json
import re
import subprocess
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
        self.no_think = config.LLM_NO_THINK
        self.ready = not enabled or not config.LLM_WAIT_SCRIPT  # waiter runs once, before the first request
        self.tape_case = None   # retest 5, F5: a live lookup records every answer (redacted) for an exact replay

    def start_tape(self, case) -> None:
        """Record every answer of this run to the case's raw/tape/llm.jsonl (an earlier run's tape is kept)."""
        d = case.raw_dir / "tape"
        d.mkdir(parents=True, exist_ok=True)
        p = d / "llm.jsonl"
        if p.exists() and p.stat().st_size:
            from store import now_iso
            p.rename(d / f"llm-{now_iso().replace(':', '').replace('-', '')}.jsonl")
        p.write_text("", encoding="utf-8")
        self.tape_case = case

    def wait_until_ready(self) -> None:
        """Run the wait script once (up to max_wait); a non-zero exit is a loud failure."""
        if self.ready:
            return
        script = config.LLM_WAIT_SCRIPT
        from pathlib import Path
        if not Path(script).exists():
            self.log(f"[llm] wait script {script} not found; skipping the readiness wait")
            self.ready = True
            return
        if Path(script).resolve() == (config.ROOT / "tools" / "wait_for_qwen.py").resolve():
            # the bundled waiter runs in-process so its progress goes to this client's log
            sys.path.insert(0, str(Path(script).parent))
            import wait_for_qwen
            ok, why = wait_for_qwen.wait(self.base_url, self.max_wait, self.model, config.LLM_API_KEY,
                                         log=self.log, sleep=self.sleep)
            if not ok:
                raise LLMUnavailable(f"LLM at {self.base_url} {why}. Job NOT finished.")
            self.ready = True
            return
        cmd = [sys.executable, str(script), "--url", self.base_url, "--timeout", str(int(self.max_wait)),
               "--model", self.model]
        try:
            proc = subprocess.run(cmd, timeout=self.max_wait + 60)
        except subprocess.TimeoutExpired:
            raise LLMUnavailable(f"{script} did not finish within {self.max_wait:.0f}s. Job NOT finished.") from None
        if proc.returncode != 0:
            raise LLMUnavailable(f"LLM at {self.base_url} not ready: {script} exited {proc.returncode} after "
                                 f"waiting up to {self.max_wait:.0f}s. Job NOT finished.")
        self.ready = True

    # ------------------------------------------------------------ transport
    def _post(self, payload: dict) -> dict:
        self.wait_until_ready()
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
                if e.code in (400, 422) and "chat_template_kwargs" in payload and \
                        re.search(r"(?i)chat_template_kwargs|enable_thinking|unrecognized|unknown|extra", body):
                    self.log("[llm] server rejected chat_template_kwargs; retrying without it")
                    self.no_think = False
                    payload = {k: v for k, v in payload.items() if k != "chat_template_kwargs"}
                    req = urllib.request.Request(
                        self.base_url + "/chat/completions", data=json.dumps(payload).encode(), method="POST",
                        headers={"Content-Type": "application/json", "Authorization": f"Bearer {config.LLM_API_KEY}"})
                    continue
                raise LLMUnavailable(f"LLM HTTP {e.code}: {body[:300]}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                raise LLMUnavailable(f"LLM endpoint {self.base_url} unreachable: {e}") from None

    def chat(self, system: str, user: str, max_tokens: int | None = None) -> str:
        if not self.enabled:
            raise LLMUnavailable("LLM disabled (--no-llm); heuristic path should have been used")
        payload = {"model": self.model, "temperature": 0.1,
                   "max_tokens": max(max_tokens or 0, config.LLM_MAX_TOKENS),
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": user[:12000]}]}
        if self.no_think:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        out = self._post(payload)
        self.calls += 1
        text = message_text(out)
        if self.tape_case is not None:
            from store import safe_append
            c = self.tape_case
            safe_append(c.raw_dir / "tape" / "llm.jsonl", json.dumps(
                {"key": tape_key(c, system, user), "answer": c.clean(text)}, sort_keys=True))
        return text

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
        txt = self.chat(sys_p, f"Subject: {subject}\nContext: {context}\nPassage:\n{passage[:3000]}")
        found = re.findall(r"\{[^{}]*\}", txt, re.S)  # reasoning text may hold several: the answer is the last
        if not found:
            return heuristic_relevance(subject, passage)
        try:
            j = json.loads(found[-1]) if found else {}
            return bool(j.get("relevant")), float(j.get("score", 0)), str(j.get("reason", ""))[:120]
        except (ValueError, TypeError):
            return heuristic_relevance(subject, passage)

    def summarise(self, text: str, max_words: int = 40) -> str:
        if not self.enabled:
            return heuristic_summary(text, max_words)
        out = self.chat(f"Summarise factually in at most {max_words} words. No speculation. "
                        "Do not include addresses, phone numbers or emails.", text[:6000])
        words = out.split()
        return " ".join(words[:max_words + 10]) + ("…" if len(words) > max_words + 10 else "")


def tape_key(case, system: str, user: str) -> str:
    """The replay key of a prompt: the redacted prompt, spaces collapsed, cut to its first 2000 characters. A live
    prompt is built from the page as fetched, a replayed one from the redacted copy; both redact to the same text,
    and callers cut the passage at a length that redaction shifts, so only the start is compared. Answers to the same
    key are replayed in the order they were given."""
    import hashlib
    t = " ".join(f"{case.clean(system)}\n{case.clean(user[:12000])}".split())[:2000]
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


class ReplayLLM(LLM):
    """Answers from a live run's tape (raw/tape/llm.jsonl): the same answers, in the same order, for the same
    prompts. A prompt the live run never asked (the code changed) gets the heuristic answer and is counted."""

    def __init__(self, case, tape_path):
        super().__init__(enabled=True, max_wait=0)
        self.ready = True
        self.case = case
        self.answers: dict[str, list[str]] = {}
        self.misses = 0
        self.hits = 0
        from pathlib import Path
        tp = Path(tape_path)
        for line in (tp.read_text(encoding="utf-8").splitlines() if tp.exists() else []):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            self.answers.setdefault(e["key"], []).append(e["answer"])

    def chat(self, system: str, user: str, max_tokens: int | None = None) -> str:
        q = self.answers.get(tape_key(self.case, system, user))
        if not q:
            self.misses += 1
            raise LLMUnavailable("not on the replay tape")
        self.hits += 1
        self.calls += 1
        return q.pop(0) if len(q) > 1 else q[0]

    def health(self) -> None:
        return None

    def judge(self, subject: str, context: str, passage: str) -> tuple[bool, float, str]:
        try:
            return super().judge(subject, context, passage)
        except LLMUnavailable:
            return heuristic_relevance(subject, passage)

    def summarise(self, text: str, max_words: int = 40) -> str:
        try:
            return super().summarise(text, max_words)
        except LLMUnavailable:
            return heuristic_summary(text, max_words)


def message_text(out: dict) -> str:
    """The answer text of a /chat/completions response. Reasoning models may return content=null
    (answer only in reasoning_content) or wrap thinking in <think> tags."""
    try:
        msg = out["choices"][0]["message"] or {}
    except (KeyError, IndexError, TypeError):
        raise LLMUnavailable(f"unexpected LLM response: {str(out)[:300]}") from None
    content = msg.get("content")
    if isinstance(content, list):  # content parts
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    text = re.sub(r"(?s)<think>.*?(</think>|$)", "", content or "").strip()
    if not text:
        text = (msg.get("reasoning_content") or msg.get("reasoning") or "").strip()
    if not text:
        reason = (out["choices"][0].get("finish_reason") or "unknown")
        raise LLMUnavailable(f"LLM returned no text (content and reasoning_content empty; finish_reason={reason}). "
                             f"Raise LEADCHAIN_LLM_MAX_TOKENS or disable thinking on the server.")
    return text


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
