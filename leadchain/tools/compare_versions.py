#!/usr/bin/env python3
"""Run the simulated Watts network (tests/watts_sim.py, hostile page markup) against another LeadChain checkout,
with trafilatura blocked (as on a machine without it), and print verified leads and saved sources as JSON.

  git worktree add /tmp/lc-old <commit>
  cp -r tests/watts_sim.py tests/fixtures/pages /tmp/lc-old/leadchain/tests/...   # this version's simulation
  .venv/bin/python tools/compare_versions.py /tmp/lc-old/leadchain
  .venv/bin/python tools/compare_versions.py .
"""
from __future__ import annotations

import builtins
import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock


def measure(root: Path) -> dict:
    real = builtins.__import__

    def imp(name, *a, **k):
        if name == "trafilatura":
            raise ImportError("blocked")
        return real(name, *a, **k)
    builtins.__import__ = imp
    sys.path[:0] = [str(root), str(root / "tests"), str(root / "tools")]
    import check_watts
    import config
    import watts_sim
    base = Path(tempfile.mkdtemp())
    with mock.patch.object(config, "CASES_DIR", base):
        c, _ = watts_sim.run(base)
        texts = []
        for p in (c.dir / "raw").glob("*.txt"):
            head, _, body = p.read_text(errors="replace").partition("\n---\n")
            if "CONTENT_TYPE: text/html" in head:
                texts.append(len(body.split("=== MAIN ARTICLE TEXT ===")[0].strip()))
        with redirect_stdout(io.StringIO()):
            rc = check_watts.main(c.slug)
        res = check_watts.evaluate(c, json.loads(check_watts.DEFAULT_KEY.read_text()))
    return {"verified": sum(1 for l in c.leads.values() if l.status == "verified"), "leads": len(c.leads),
            "html_pages_saved": len(texts), "pages_with_text": sum(1 for n in texts if n >= 400),
            "correct": res["correct"], "pct": round(res["pct"], 3), "check_watts": "PASS" if rc == 0 else "FAIL",
            "failed": [x[0] for x in res["checks"] if not x[1]]}


if __name__ == "__main__":
    print(json.dumps(measure(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve())))
