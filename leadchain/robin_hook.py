"""Dark-web hook for Robin (OFF by default: config darkweb.enabled; see darkweb.py for the guarded run).

LeadChain itself never touches Tor or .onion hosts (guardrails.check_url
refuses them). Robin, at ~/HermesOps/tools/robin, runs Tor inside Docker.
When it exists, it can hand LeadChain a JSONL file of findings, one per line:

    {"summary": "...", "source_url": "http://....onion/...", "parent_id": "L0001", "notes": "..."}

import_robin_results() adds each as a T4 lead. T4 leads are ALWAYS
needs-public-confirm and can never be verified, so nothing from Robin reaches
the channel-safe section until a T1/T2 source confirms it as a separate lead.
"""
from __future__ import annotations

import json
from pathlib import Path

import config
from guardrails import check_path, redact

ENABLED = config.DARKWEB_ENABLED  # off by default; on only via darkweb.enabled / LEADCHAIN_DARKWEB=1


def robin_available() -> bool:
    """Docker is installed and the robin-safe compose is present at config.ROBIN_DIR."""
    import shutil
    d = config.ROBIN_DIR
    return bool(shutil.which("docker")) and d.exists() and any(
        (d / n).exists() for n in ("docker-compose.yml", "compose.yaml"))


def import_robin_results(case, jsonl_path: str | Path) -> list:
    if not ENABLED:
        raise RuntimeError("Robin hook disabled in this build (set robin_hook.ENABLED = True once Robin "
                           "runs Tor inside Docker at " + str(config.ROBIN_DIR) + ")")
    if not robin_available():
        raise RuntimeError(f"Robin not found at {config.ROBIN_DIR} (Docker files missing)")
    p = check_path(jsonl_path)
    out = []
    for line in p.read_text().splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        lead = case.add_lead("mention", redact(item["summary"])[0], [item.get("parent_id") or min(case.leads)],
                             source_url=item.get("source_url", ""), found_by="robin", confidence=0.1,
                             notes=redact(item.get("notes", ""))[0], status="needs-public-confirm")
        lead.source_tier = "T4"
        lead.status = "needs-public-confirm"
        out.append(lead)
    return out
