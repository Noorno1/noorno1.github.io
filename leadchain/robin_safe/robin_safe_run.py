#!/usr/bin/env python3
"""robin-safe entrypoint (runs INSIDE the container). Contract with LeadChain's darkweb.py:

    robin_safe_run.py --queries /output/<run>/queries.json --out /output/<run>/results.jsonl

queries.json: {"queries": ["\"Name\"", ...], "budget": N}. results.jsonl: one JSON object per page found, TEXT
ONLY: {"query", "url", "title", "text"}. Never a file, image or download field; never a login, post, purchase or
captcha. LeadChain classifies and filters every record again (blocked categories, tripwire) - this script does
not decide what is kept.

Robin's search and scrape functions are imported from Robin's own package; adapt the two imports below to the
Robin version installed on the Mac (they are the only Robin-specific lines). Until they are adapted the script
stops with a clear error instead of guessing.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--queries")
    ap.add_argument("--out")
    ap.add_argument("--health", action="store_true", help="report whether Tor and the local Qwen are reachable")
    a = ap.parse_args()
    if os.environ.get("TEXT_ONLY") != "1" or os.environ.get("NO_DOWNLOADS") != "1":
        print("refused: TEXT_ONLY=1 and NO_DOWNLOADS=1 are required", file=sys.stderr)
        return 2
    if a.health:
        return health()
    if not a.queries or not a.out:
        print("--queries and --out are required", file=sys.stderr)
        return 2
    spec = json.load(open(a.queries))
    try:  # ADAPT on the Mac: Robin's search (onion search engines over Tor) and text scraper
        from search import get_search_results  # type: ignore
        from scrape import scrape_multiple  # type: ignore
    except ImportError:
        print("robin_safe_run.py: Robin's search/scrape functions not found: adapt the two imports to the installed "
              "Robin version (see robin_safe/README.md)", file=sys.stderr)
        return 3
    budget = int(spec.get("budget") or 6)
    with open(a.out, "w") as out:
        for q in spec["queries"][:budget]:
            hits = get_search_results(q) or []
            pages = scrape_multiple(hits[:5]) or {}
            for url, text in (pages.items() if isinstance(pages, dict) else []):
                out.write(json.dumps({"query": q, "url": url, "title": (text or "")[:120], "text": (text or "")[:4000]})
                          + "\n")
    return 0


def health() -> int:
    """R6: Tor's SOCKS port answers (waits up to 60 s for Tor to bootstrap) and the local Qwen answers."""
    import socket
    import time
    import urllib.request
    host, port = os.environ.get("TOR_SOCKS_HOST", "127.0.0.1"), int(os.environ.get("TOR_SOCKS_PORT", "9050"))
    deadline = time.time() + 60
    tor = False
    while time.time() < deadline and not tor:
        try:
            with socket.create_connection((host, port), timeout=3):
                tor = True
        except OSError:
            time.sleep(2)
    if not tor:
        print(f"health: Tor SOCKS port {host}:{port} not reachable (Tor not running in the container)")
        return 4
    url = os.environ.get("LLM_BASE_URL", "http://host.docker.internal:8766/v1").rstrip("/") + "/models"
    try:
        urllib.request.urlopen(url, timeout=5).read(200)
    except Exception as e:
        print(f"health: Tor up; local Qwen not reachable at {url} ({type(e).__name__})")
        return 4
    print("health: Tor up; local Qwen reachable")
    return 0


if __name__ == "__main__":
    sys.exit(main())
