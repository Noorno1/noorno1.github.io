#!/usr/bin/env python3
"""Section D1/D2: prove the robin-safe container is isolated BEFORE every dark-web run. Exit 0 = pass, 1 = fail.

    python3 prove_isolation.py --dir ~/HermesOps/tools/robin          # reads `docker compose config --format json`
    python3 prove_isolation.py --config-json compose.json             # a saved `docker compose config` (tests)

Checks for the robin-safe service:
  * read-only root filesystem; cap_drop ALL; no-new-privileges; not privileged
  * exactly ONE writable mount, at /output (tmpfs scratch is allowed); no docker socket
  * no tor-hidden-service / HiddenServiceDir folder mounted anywhere (it must never be mounted: move it into a
    backup, do not delete it)
  * no host network, host PID or host IPC
  * no cloud LLM key in the environment; the LLM base URL is the local Qwen at host.docker.internal:8766/v1
  * TEXT_ONLY / NO_DOWNLOADS are on
Prints one line per check. Plain standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

SERVICE = "robin-safe"
CLOUD_KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY",
              "GROQ_API_KEY", "MISTRAL_API_KEY", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "TOGETHER_API_KEY",
              "COHERE_API_KEY", "XAI_API_KEY", "PERPLEXITY_API_KEY", "AZURE_OPENAI_API_KEY", "HF_TOKEN",
              "HUGGINGFACE_API_KEY", "FIREWORKS_API_KEY", "REPLICATE_API_TOKEN")
LLM_URL = "http://host.docker.internal:8766/v1"
HIDDEN = re.compile(r"(?i)tor[-_]?hidden[-_]?service|hidden_service|HiddenServiceDir|onion[-_]?service")


def load(args) -> dict:
    if args.config_json:
        return json.loads(Path(args.config_json).read_text())
    f = getattr(args, "file", "") or ""
    if not f:  # the robin-safe file next to Robin's own compose file (never Robin's own: R6)
        cand = Path(args.dir) / "docker-compose.robin-safe.yml"
        f = str(cand) if cand.exists() else ""
    cmd = ["docker", "compose"] + (["-f", f] if f else ["--project-directory", args.dir]) + ["config", "--format",
                                                                                           "json"]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout)


def _mounts(svc: dict) -> list[dict]:
    out = []
    for v in svc.get("volumes") or []:
        if isinstance(v, str):  # short form "src:target[:mode]"
            parts = v.split(":")
            out.append({"type": "bind", "source": parts[0], "target": parts[1] if len(parts) > 1 else parts[0],
                        "read_only": len(parts) > 2 and "ro" in parts[2].split(",")})
        else:
            out.append(v)
    return out


def check(cfg: dict) -> list[tuple[bool, str]]:
    svc = (cfg.get("services") or {}).get(SERVICE)
    if svc is None:
        return [(False, f"no '{SERVICE}' service in the compose config")]
    res = []
    res.append((svc.get("read_only") is True, "read-only root filesystem"))
    res.append(("ALL" in [c.upper() for c in (svc.get("cap_drop") or [])], "cap_drop: ALL"))
    res.append((any("no-new-privileges" in str(o) for o in (svc.get("security_opt") or [])), "no-new-privileges"))
    res.append((not svc.get("privileged"), "not privileged"))
    for k in ("network_mode", "pid", "ipc"):
        res.append((str(svc.get(k) or "") != "host", f"no host {k.replace('_mode', '')}"))
    mounts = _mounts(svc)
    writable = [m for m in mounts if m.get("type") != "tmpfs" and not m.get("read_only")]
    res.append((len(writable) == 1 and writable[0].get("target") == "/output",
                f"exactly one writable mount, at /output (found: {[m.get('target') for m in writable]})"))
    res.append((not any("docker.sock" in str(m.get("source", "")) + str(m.get("target", "")) for m in mounts),
                "no docker socket mounted"))
    hidden = [m for m in mounts if HIDDEN.search(str(m.get("source", "")) + " " + str(m.get("target", "")))]
    res.append((not hidden, "no tor-hidden-service folder mounted (never mount it; move it into a backup, do not "
                            "delete it)" + (f": FOUND {[m.get('source') for m in hidden]}" if hidden else "")))
    env = svc.get("environment") or {}
    if isinstance(env, list):
        env = dict((e.split("=", 1) + [""])[:2] for e in env)
    cloud = [k for k in CLOUD_KEYS if str(env.get(k) or "").strip()]
    res.append((not cloud, "no cloud LLM key in the container" + (f": FOUND {cloud}" if cloud else "")))
    base = str(env.get("LLM_BASE_URL") or env.get("OPENAI_BASE_URL") or env.get("OLLAMA_BASE_URL") or "")
    res.append((base.rstrip("/") == LLM_URL, f"LLM base URL is the local Qwen {LLM_URL} (found: {base or 'unset'})"))
    res.append((str(env.get("TEXT_ONLY", "")).lower() in ("1", "true") and
                str(env.get("NO_DOWNLOADS", "")).lower() in ("1", "true"), "TEXT_ONLY=1 and NO_DOWNLOADS=1"))
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=str(Path.home() / "HermesOps" / "tools" / "robin"))
    ap.add_argument("--config-json", default="")
    ap.add_argument("--file", default="", help="the compose file (default: <dir>/docker-compose.robin-safe.yml)")
    a = ap.parse_args(argv)
    try:
        cfg = load(a)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        print(f"FAIL: could not read the compose config ({type(e).__name__})")
        return 1
    results = check(cfg)
    for ok, what in results:
        print(f"{'PASS' if ok else 'FAIL'}: {what}")
    ok = all(r for r, _ in results)
    print("isolation: PASS" if ok else "isolation: FAIL (the dark-web run is refused)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
