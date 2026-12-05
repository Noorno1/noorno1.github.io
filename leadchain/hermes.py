"""Hermes queue integration: write a .job file that runs `expand` for one case with caps.

The template is hermes/leadchain-expand.job.template (KEY=VALUE lines). Queue folder:
config [hermes] queue_dir / LEADCHAIN_HERMES_QUEUE, else cases/<slug>/jobs/.
"""
from __future__ import annotations

import re
from pathlib import Path

import config
from guardrails import check_path
from store import now_iso, safe_write

TEMPLATE = config.ROOT / "hermes" / "leadchain-expand.job.template"


def render(case, depth: int = 3, budget: int = 80, max_handles: int = 3, handle_seconds: float = 90,
           no_llm: bool = False) -> str:
    stamp = now_iso().replace(":", "").replace("-", "")
    # each queued lead is at most a few fetches (~45 s with rate limits), plus the username sweeps and setup
    timeout = int(budget * 45 + max_handles * handle_seconds * 2 + 900)
    values = {"JOB_ID": f"leadchain-expand-{case.slug}-{stamp}", "CASE": case.slug, "WORKDIR": str(config.ROOT), "CASEDIR": str(case.dir),
              "DEPTH": str(depth), "BUDGET": str(budget), "MAX_HANDLES": str(max_handles),
              "HANDLE_SECONDS": str(int(handle_seconds)), "TIMEOUT_S": str(timeout),
              "PRE": "" if no_llm else "./.venv/bin/python tools/wait_for_qwen.py",
              "NO_LLM": " --no-llm" if no_llm else ""}
    text = TEMPLATE.read_text(encoding="utf-8")
    text = re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], text)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", case.slug):
        raise ValueError(f"unsafe case slug for a job file: {case.slug!r}")
    return text


def write_job(case, depth: int = 3, budget: int = 80, max_handles: int = 3, handle_seconds: float = 90,
              no_llm: bool = False, out_dir: str | None = None) -> Path:
    text = render(case, depth, budget, max_handles, handle_seconds, no_llm)
    job_id = re.search(r"^JOB_ID=(.+)$", text, re.M).group(1)
    folder = Path(out_dir).expanduser() if out_dir else (config.HERMES_QUEUE_DIR or case.dir / "jobs")
    folder = check_path(Path(folder), write=True)
    folder.mkdir(parents=True, exist_ok=True)
    return safe_write(folder / f"{job_id}.job", text)


def parse(text: str) -> dict:
    return {k: v for k, v in re.findall(r"^([A-Z_]+)=(.*)$", text, re.M)}
