#!/usr/bin/env python3
"""Wait until the local Qwen (OpenAI-compatible) server answers, then exit 0.

Usage: wait_for_qwen.py [--url http://127.0.0.1:8766/v1] [--timeout 600] [--model NAME]
The URL also comes from LEADCHAIN_LLM_URL / QWEN_URL. Polls GET /models, then a
1-token chat (a model that is still loading answers 503 "Loading"), with
exponential backoff. After --timeout seconds (default 600 = 10 min) it prints a
loud error and exits 2. Never downloads or starts a model.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def _open(req, timeout=20):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # local: never through a proxy
    return opener.open(req, timeout=timeout)


def ready(base: str, model: str, key: str) -> tuple[bool, str]:
    try:
        with _open(urllib.request.Request(base + "/models", headers={"Authorization": f"Bearer {key}"})) as r:
            if r.status >= 400:
                return False, f"/models HTTP {r.status}"
    except urllib.error.HTTPError as e:
        if e.code not in (404, 405):  # some servers have no /models: fall through to the chat probe
            return False, f"/models HTTP {e.code}"
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        return False, f"unreachable ({e})"
    body = json.dumps({"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}],
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request(base + "/chat/completions", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with _open(req, timeout=120) as r:
            json.loads(r.read().decode() or "{}")
            return True, "ok"
    except urllib.error.HTTPError as e:
        txt = e.read().decode(errors="replace") if e.fp else ""
        if e.code == 400 and "loading" not in txt.lower():
            return True, "ok (server rejected the probe's options, but it is up)"
        return False, f"chat HTTP {e.code} {txt[:120]}"
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as e:
        return False, f"chat failed ({e})"


def wait(base: str, timeout: float = 600, model: str = "local-model", key: str = "not-needed",
         log=lambda m: print(m, file=sys.stderr), sleep=time.sleep) -> tuple[bool, str]:
    base = base.rstrip("/")
    start, delay = time.monotonic(), 2.0
    while True:
        ok, why = ready(base, model, key)
        if ok:
            log(f"[wait_for_qwen] {base} is ready ({why})")
            return True, why
        waited = time.monotonic() - start
        if waited >= timeout:
            log(f"[wait_for_qwen] FAILED: {base} not ready after {waited:.0f}s (limit {timeout:.0f}s): {why}. "
                f"Start the local model server and try again. The job was NOT run.")
            return False, f"not ready after {waited:.0f}s (limit {timeout:.0f}s): {why}"
        d = min(delay, max(0.5, timeout - waited))
        log(f"[wait_for_qwen] not ready ({why}); retrying in {d:.0f}s ({waited:.0f}/{timeout:.0f}s)")
        sleep(d)
        delay = min(delay * 2, 30)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default=os.environ.get("LEADCHAIN_LLM_URL") or os.environ.get("QWEN_URL")
                   or "http://127.0.0.1:8766/v1")
    p.add_argument("--timeout", type=float, default=float(os.environ.get("LEADCHAIN_LLM_MAX_WAIT", 600)))
    p.add_argument("--model", default=os.environ.get("LEADCHAIN_LLM_MODEL", "local-model"))
    a = p.parse_args(argv)
    return 0 if wait(a.url, a.timeout, a.model, os.environ.get("LEADCHAIN_LLM_KEY", "not-needed"))[0] else 2


if __name__ == "__main__":
    sys.exit(main())
