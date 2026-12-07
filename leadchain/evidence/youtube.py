"""YouTube Data API v3: uploads by OFFICIAL channels only (official_channels.csv, operator-editable; a file
official_channels.local.csv next to it adds more).

YOUTUBE_API_KEY comes from .env and is sent only in the X-Goog-Api-Key header (never in a URL, log, cache or report).
Quota-aware: at most 5 searches per run (search.list costs 100 units) and one videos.list call; answers are cached.
Catalog only: no video is ever downloaded. Agency uploads are marked "agency upload; check licence"; news and TV
channels (Court TV, Law&Crime, ...) are copyrighted third-party material: link, channel and title only.

The kind (body-cam, interrogation, 911, confession, press conference, court hearing) comes from keyword rules on the
title and description. Qwen may suggest a kind only where the rules find none, and only a low-risk one (press,
hearing, statement): it can never turn a video into body-cam, 911, interrogation or confession footage.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

import config
from intl import fold

from .base import KIND_RULES, Adapter, kind_from_text
from .model import Item

API = "https://www.googleapis.com/youtube/v3/"
CHANNELS = Path(__file__).with_name("official_channels.csv")
MAX_SEARCHES = 5
LLM_KINDS = {"press", "hearing", "statement"}


def channels() -> list[dict]:
    out = []
    for p in (CHANNELS, CHANNELS.with_name("official_channels.local.csv")):
        if p.exists():
            with p.open(encoding="utf-8") as fh:
                out += list(csv.DictReader(fh))
    return out


def duration_s(iso: str) -> str:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return ""
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return str(d * 86400 + h * 3600 + mi * 60 + s)


def classify(title: str, description: str, llm=None) -> tuple[str, str]:
    """(kind, how). Rules first; Qwen only where the rules find nothing, and only a low-risk kind."""
    rule = kind_from_text(f"{title} {description}", "")
    if rule:
        return rule, "keyword rule"
    if llm is not None and getattr(llm, "enabled", False):
        try:
            ans = llm.chat("Classify a YouTube video about a court case. Answer with one word from: press, hearing, "
                           "statement, other. Use only the title and description given; do not guess.",
                           f"Title: {title}\nDescription: {description[:600]}", max_tokens=8)
            word = re.sub(r"[^a-z]", "", (ans or "").lower().split()[0] if ans and ans.split() else "")
            if word in LLM_KINDS:
                return word, "Qwen (no keyword rule matched; low-risk kind only)"
        except Exception:
            pass
    return "press", "default (no keyword rule matched)"


class YouTube(Adapter):
    name = "youtube"
    min_interval = 2.0
    cache_hours = 72

    def search(self):
        key = config.secret("YOUTUBE_API_KEY")
        if not key:
            self.result.status = "skipped"
            self.result.reason = "YouTube skipped: no key (no YOUTUBE_API_KEY in leadchain/.env)"
            return
        headers = {"X-Goog-Api-Key": key}
        allow = channels()
        by_id = {c["channel_id"]: c for c in allow if c.get("channel_id")}
        by_title = {fold(c["title"]): c for c in allow if c.get("title")}
        name = self.case.subject["name"]
        queries = [f'"{name}" body camera OR bodycam OR interrogation OR 911', f'"{name}" sentencing OR hearing',
                   f'"{name}" confession OR interview', f'"{name}" press conference', f'"{name}"'][:MAX_SEARCHES]
        found, skipped = {}, 0
        for q in queries[:min(MAX_SEARCHES, self.budget)]:
            data = self.get(API + "search", params={"part": "snippet", "type": "video", "maxResults": "25", "q": q},
                            headers=headers, purpose=f"search {q}", as_json=True)
            for it in data.get("items", []):
                vid = (it.get("id") or {}).get("videoId")
                sn = it.get("snippet") or {}
                ch = by_id.get(sn.get("channelId", "")) or by_title.get(fold(sn.get("channelTitle", "")))
                if not vid:
                    continue
                if not ch:
                    skipped += 1
                    continue
                found.setdefault(vid, (sn, ch))
        details = {}
        if found and self.used < self.budget:
            data = self.get(API + "videos", params={"part": "contentDetails,status,snippet",
                                                    "id": ",".join(list(found)[:50])},
                            headers=headers, purpose="video details", as_json=True)
            details = {v["id"]: v for v in data.get("items", [])}
        for vid, (sn, ch) in found.items():
            det = details.get(vid, {})
            desc = (det.get("snippet") or {}).get("description") or sn.get("description", "")
            kind, how = classify(sn.get("title", ""), desc, self.llm)
            third = ch.get("type") in ("third-party-media", "press")  # news channels: link only
            cc = (det.get("status") or {}).get("license") == "creativeCommon"
            if third:
                status, lic, notes = "copyrighted-third-party", "all-rights-reserved", \
                    f"{ch['title']}: copyrighted third-party video — link only, never downloaded"
            else:
                status = "agency-released"
                lic = "cc-by" if cc else ("us-gov-work" if re.search(r"(?i)\b(FBI|Department of Justice)\b",
                                                                     ch["title"]) else "unknown")
                notes = "agency upload; check licence"
            self.add(Item(kind, sn.get("title", ""), f"https://www.youtube.com/watch?v={vid}", ch["title"], "youtube",
                          agency_or_court=ch["title"] if not third else "",
                          date_published=(sn.get("publishedAt") or "")[:10],
                          duration_s=duration_s((det.get("contentDetails") or {}).get("duration", "")),
                          file_type="video", public_record_status=status, licence=lic, use_notes=notes,
                          found_by="evidence:youtube", notes=f"kind by {how}; channel {ch['title']}",
                          context=f"{sn.get('title', '')}. {desc[:2000]}"), desc[:4000])
        if skipped:
            self.result.reason = f"{skipped} result(s) from channels not on the official list were ignored"
