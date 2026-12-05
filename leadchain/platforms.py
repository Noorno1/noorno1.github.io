"""Platform coverage: 60+ named platforms plus three username databases.

Three layers:
  1. Built-in adapters for platforms with a public, no-login API or page
     (GitHub, GitLab, Keybase, Mastodon, Bluesky, Hacker News, YouTube, ...).
     They return a profile (name, bio, links, self-published location) and recent
     public posts. Every request goes through net.Fetcher: guardrails, robots.txt,
     rate limits and the request log apply.
  2. Name-based public sources (Wikidata official accounts, ORCID, OpenAlex,
     Apple Podcasts, GitHub user search, Bluesky actor search, HN mentions).
  3. Username databases: WhatsMyName (~690 sites), Sherlock (~470), Maigret (3,000+).

Login-walled platforms (Instagram, Facebook, LinkedIn, X, TikTok, Threads,
Snapchat, ...) are never scraped: their account URLs are recorded only when a
public source links to them, and confirmed only by cross-links.

A username match is never verified on its own: a second signal is needed —
a cross-link between profiles, a Keybase proof, or an official Wikidata entry.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from guardrails import GuardrailError, check_url
from net import FetchRefused, Fetcher

MASTODON_INSTANCES = ["mastodon.social", "mastodon.online", "mstdn.social", "mas.to", "mastodon.world",
                      "fosstodon.org", "hachyderm.io", "infosec.exchange", "mastodon.uno", "mstdn.jp"]


@dataclass
class Profile:
    platform: str
    handle: str
    url: str
    name: str = ""
    bio: str = ""
    location: str = ""  # only what the person published in their own public bio
    links: list[str] = field(default_factory=list)
    posts: list[dict] = field(default_factory=list)  # {title, url, date}
    proofs: list[str] = field(default_factory=list)  # cryptographically proven accounts (Keybase)
    raw: dict = field(default_factory=dict)
    api_url: str = ""


# ---------------------------------------------------------------- helpers
def _get(f: Fetcher, url: str, **kw):
    try:
        r = f.get(url, retries=0, **kw)
    except (FetchRefused, GuardrailError, OSError, ValueError):
        return None
    return r if r.status < 400 else None


def _json(f, url, **kw):
    r = _get(f, url, **kw)
    if not r:
        return None, None
    try:
        return r.json(), r
    except ValueError:
        return None, None


def _rss_items(r, limit=5) -> list[dict]:
    try:
        root = ET.fromstring(r.body)
    except ET.ParseError:
        return []
    out = []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for it in root.iter("item"):
        out.append({"title": (it.findtext("title") or "").strip(), "url": (it.findtext("link") or "").strip(),
                    "date": (it.findtext("pubDate") or "").strip()})
    for it in root.iterfind(".//a:entry", ns):
        link = it.find("a:link", ns)
        out.append({"title": (it.findtext("a:title", default="", namespaces=ns)).strip(),
                    "url": link.get("href") if link is not None else "",
                    "date": it.findtext("a:published", default="", namespaces=ns) or it.findtext("a:updated", default="", namespaces=ns)})
    return out[:limit]


def _strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def _links_in(*texts) -> list[str]:
    out = []
    for t in texts:
        for u in re.findall(r"https?://[^\s\"'<>)\]]+", t or ""):
            u = u.rstrip(".,;")
            if u not in out:
                out.append(u)
    return out


# ---------------------------------------------------------------- handle adapters
def github(f, u):
    j, r = _json(f, f"https://api.github.com/users/{u}", headers={"Accept": "application/vnd.github+json"})
    if not j or j.get("login", "").lower() != u.lower():
        return None
    p = Profile("GitHub", j["login"], j["html_url"], j.get("name") or "", j.get("bio") or "", j.get("location") or "",
                [x for x in [j.get("blog"), f"https://x.com/{j['twitter_username']}" if j.get("twitter_username") else ""] if x],
                raw=r.raw, api_url=r.url)
    repos, _ = _json(f, f"https://api.github.com/users/{u}/repos?sort=pushed&per_page=5", store=False)
    for rp in repos or []:
        p.posts.append({"title": f"Repository {rp.get('name')}: {rp.get('description') or ''}".strip(),
                        "url": rp.get("html_url", ""), "date": rp.get("pushed_at", "")})
    return p


def gitlab(f, u):
    j, r = _json(f, "https://gitlab.com/api/v4/users", params={"username": u})
    if not j:
        return None
    d = j[0]
    det, r2 = _json(f, f"https://gitlab.com/api/v4/users/{d['id']}")
    det = det or {}
    return Profile("GitLab", d["username"], d["web_url"], d.get("name", ""), det.get("bio", ""), det.get("location", ""),
                   _links_in(det.get("website_url", ""), det.get("twitter", "") and f"https://x.com/{det['twitter']}",
                             det.get("linkedin", "") and f"https://www.linkedin.com/in/{det['linkedin']}"),
                   raw=(r2 or r).raw, api_url=(r2 or r).url)


def codeberg(f, u):
    j, r = _json(f, f"https://codeberg.org/api/v1/users/{u}")
    if not j or not j.get("login"):
        return None
    return Profile("Codeberg", j["login"], f"https://codeberg.org/{j['login']}", j.get("full_name", ""),
                   j.get("description", ""), j.get("location", ""), _links_in(j.get("website", "")), raw=r.raw, api_url=r.url)


def keybase(f, u):
    j, r = _json(f, "https://keybase.io/_/api/1.0/user/lookup.json", params={"usernames": u, "fields": "basics,profile,proofs_summary"})
    them = (j or {}).get("them") or []
    if not them or not them[0]:
        return None
    t = them[0]
    prof = t.get("profile") or {}
    proofs = [pr.get("service_url") for pr in (t.get("proofs_summary") or {}).get("all", []) if pr.get("service_url")]
    return Profile("Keybase", u, f"https://keybase.io/{u}", prof.get("full_name", ""), prof.get("bio", ""),
                   prof.get("location", ""), proofs[:], proofs=proofs, raw=r.raw, api_url=r.url)


def mastodon(f, u):
    out = []
    for inst in MASTODON_INSTANCES:
        j, r = _json(f, f"https://{inst}/api/v1/accounts/lookup", params={"acct": u})
        if not j or not j.get("id"):
            continue
        links = _links_in(j.get("note", ""), *[fl.get("value", "") for fl in j.get("fields", [])])
        p = Profile(f"Mastodon ({inst})", j.get("acct", u), j.get("url", ""), j.get("display_name", ""),
                    _strip_html(j.get("note", "")), "", links, raw=r.raw, api_url=r.url)
        st, _ = _json(f, f"https://{inst}/api/v1/accounts/{j['id']}/statuses",
                      params={"limit": "5", "exclude_replies": "true", "exclude_reblogs": "true"}, store=False)
        for s in st or []:
            p.posts.append({"title": _strip_html(s.get("content", ""))[:200], "url": s.get("url", ""), "date": s.get("created_at", "")})
        out.append(p)
    return out


def bluesky(f, u):
    actor = u if "." in u else f"{u}.bsky.social"
    j, r = _json(f, "https://public.api.bsky.app/xrpc/app.bsky.actor.getProfile", params={"actor": actor})
    if not j or not j.get("handle"):
        return None
    p = Profile("Bluesky", j["handle"], f"https://bsky.app/profile/{j['handle']}", j.get("displayName", ""),
                j.get("description", ""), "", _links_in(j.get("description", "")), raw=r.raw, api_url=r.url)
    feed, _ = _json(f, "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed",
                    params={"actor": j["did"], "limit": "5", "filter": "posts_no_replies"}, store=False)
    for it in (feed or {}).get("feed", []):
        post = it.get("post", {})
        rkey = post.get("uri", "").rsplit("/", 1)[-1]
        p.posts.append({"title": (post.get("record", {}).get("text") or "")[:200],
                        "url": f"https://bsky.app/profile/{j['handle']}/post/{rkey}",
                        "date": post.get("record", {}).get("createdAt", "")})
    return p


def hackernews(f, u):
    j, r = _json(f, f"https://hacker-news.firebaseio.com/v0/user/{u}.json")
    if not j or not j.get("id"):
        return None
    about = _strip_html(urllib.parse.unquote(j.get("about", "")))
    p = Profile("Hacker News", j["id"], f"https://news.ycombinator.com/user?id={j['id']}", "", about, "",
                _links_in(about), raw=r.raw, api_url=r.url)
    s, _ = _json(f, "https://hn.algolia.com/api/v1/search_by_date", params={"tags": f"author_{u}", "hitsPerPage": "5"}, store=False)
    for h in (s or {}).get("hits", []):
        p.posts.append({"title": (h.get("title") or _strip_html(h.get("comment_text", "")))[:200],
                        "url": f"https://news.ycombinator.com/item?id={h.get('objectID')}", "date": h.get("created_at", "")})
    return p


def devto(f, u):
    j, r = _json(f, "https://dev.to/api/users/by_username", params={"url": u})
    if not j or not j.get("username"):
        return None
    p = Profile("DEV Community", j["username"], f"https://dev.to/{j['username']}", j.get("name", ""), j.get("summary", ""),
                j.get("location", ""), _links_in(j.get("website_url", ""), j.get("twitter_username") and f"https://x.com/{j['twitter_username']}",
                                                j.get("github_username") and f"https://github.com/{j['github_username']}"),
                raw=r.raw, api_url=r.url)
    arts, _ = _json(f, "https://dev.to/api/articles", params={"username": u, "per_page": "5"}, store=False)
    for a in arts or []:
        p.posts.append({"title": a.get("title", ""), "url": a.get("url", ""), "date": a.get("published_at", "")})
    return p


def medium(f, u):
    r = _get(f, f"https://medium.com/feed/@{u}")
    if not r or b"<rss" not in r.body[:500]:
        return None
    return Profile("Medium", u, f"https://medium.com/@{u}", posts=_rss_items(r), raw=r.raw, api_url=r.url)


def substack(f, u):
    r = _get(f, f"https://{u}.substack.com/feed")
    if not r or b"<rss" not in r.body[:500]:
        return None
    return Profile("Substack", u, f"https://{u}.substack.com/", posts=_rss_items(r), raw=r.raw, api_url=r.url)


def linktree(f, u):
    r = _get(f, f"https://linktr.ee/{u}")
    if not r or "linktr.ee" not in r.url or len(r.links) < 3:
        return None
    links = [h for h, _ in r.links if h.startswith("http") and "linktr.ee" not in h and "linktree" not in h]
    return Profile("Linktree", u, f"https://linktr.ee/{u}", r.meta.get("og:title", ""), r.meta.get("og:description", ""),
                   "", links[:30], raw=r.raw, api_url=r.url)


def gravatar(f, u):
    j, r = _json(f, f"https://en.gravatar.com/{u}.json")
    e = ((j or {}).get("entry") or [None])[0]
    if not e:
        return None
    links = [a.get("url") for a in e.get("accounts", []) if a.get("url")] + [x.get("value") for x in e.get("urls", []) if x.get("value")]
    return Profile("Gravatar", e.get("preferredUsername", u), e.get("profileUrl", f"https://gravatar.com/{u}"),
                   (e.get("name") or {}).get("formatted", "") if isinstance(e.get("name"), dict) else e.get("displayName", ""),
                   e.get("aboutMe", ""), e.get("currentLocation", ""), links, raw=r.raw, api_url=r.url)


def chesscom(f, u):
    j, r = _json(f, f"https://api.chess.com/pub/player/{u.lower()}")
    if not j or not j.get("username"):
        return None
    return Profile("Chess.com", j["username"], j.get("url", ""), j.get("name", ""), "", j.get("location", ""), [],
                   raw=r.raw, api_url=r.url)


def lichess(f, u):
    j, r = _json(f, f"https://lichess.org/api/user/{u}")
    if not j or not j.get("username") or j.get("disabled"):
        return None
    prof = j.get("profile", {})
    return Profile("Lichess", j["username"], j.get("url", ""), prof.get("realName", "") or
                   " ".join(x for x in (prof.get("firstName"), prof.get("lastName")) if x),
                   prof.get("bio", ""), prof.get("location", ""), _links_in(prof.get("links", ""), prof.get("bio", "")),
                   raw=r.raw, api_url=r.url)


def steam(f, u):
    r = _get(f, f"https://steamcommunity.com/id/{u}/?xml=1")
    if not r or b"<steamID64>" not in r.body:
        return None
    try:
        root = ET.fromstring(r.body)
    except ET.ParseError:
        return None
    if root.findtext("privacyState") not in ("public", None):
        return None
    return Profile("Steam", u, f"https://steamcommunity.com/id/{u}", root.findtext("realname") or root.findtext("steamID") or "",
                   _strip_html(root.findtext("summary") or ""), root.findtext("location") or "",
                   _links_in(root.findtext("summary") or ""), raw=r.raw, api_url=r.url)


def dockerhub(f, u):
    j, r = _json(f, f"https://hub.docker.com/v2/users/{u}/")
    if not j or not j.get("username"):
        return None
    return Profile("Docker Hub", j["username"], f"https://hub.docker.com/u/{j['username']}", j.get("full_name", ""), "",
                   j.get("location", ""), _links_in(j.get("profile_url", "")), raw=r.raw, api_url=r.url)


def npm(f, u):
    j, r = _json(f, "https://registry.npmjs.org/-/v1/search", params={"text": f"maintainer:{u}", "size": "5"})
    objs = (j or {}).get("objects", [])
    if not objs:
        return None
    p = Profile("npm", u, f"https://www.npmjs.com/~{u}", raw=r.raw, api_url=r.url)
    for o in objs:
        pk = o.get("package", {})
        p.posts.append({"title": f"Package {pk.get('name')}: {pk.get('description', '')}", "date": pk.get("date", ""),
                        "url": (pk.get("links") or {}).get("npm", "")})
    return p


def pypi(f, u):
    r = _get(f, f"https://pypi.org/user/{u}/")
    if not r or "Profile of" not in r.title:
        return None
    pkgs = [h for h, _ in r.links if "/project/" in h][:5]
    return Profile("PyPI", u, f"https://pypi.org/user/{u}/", posts=[{"title": f"Package {h.rstrip('/').rsplit('/', 1)[-1]}",
                                                                      "url": h, "date": ""} for h in pkgs],
                   raw=r.raw, api_url=r.url)


def reddit(f, u):
    j, r = _json(f, f"https://www.reddit.com/user/{u}/about.json")
    d = (j or {}).get("data")
    if not d or d.get("is_suspended"):
        return None
    sub = d.get("subreddit") or {}
    return Profile("Reddit", d.get("name", u), f"https://www.reddit.com/user/{d.get('name', u)}",
                   sub.get("title", ""), sub.get("public_description", ""), "", _links_in(sub.get("public_description", "")),
                   raw=r.raw, api_url=r.url)


def telegram(f, u):
    r = _get(f, f"https://t.me/s/{u}")
    if not r or "tgme_channel_info" not in r.body.decode("utf-8", "replace"):
        return None
    posts = [{"title": "", "url": h, "date": ""} for h, _ in r.links if re.match(rf"https://t\.me/{re.escape(u)}/\d+$", h)][-5:]
    return Profile("Telegram (public channel)", u, f"https://t.me/{u}", r.meta.get("og:title", ""),
                   r.meta.get("og:description", ""), "", [], posts=posts, raw=r.raw, api_url=r.url)


def youtube(f, u):
    r = _get(f, f"https://www.youtube.com/@{u}")
    if not r:
        return None
    m = re.search(rb'"(?:channelId|externalId)":"(UC[\w-]{22})"', r.body)
    if not m:
        return None
    cid = m.group(1).decode()
    p = Profile("YouTube", u, f"https://www.youtube.com/@{u}", r.meta.get("og:title", ""), r.meta.get("og:description", ""),
                "", [], raw=r.raw, api_url=r.url)
    feed = _get(f, "https://www.youtube.com/feeds/videos.xml", params={"channel_id": cid}, store=False)
    if feed:
        p.posts = _rss_items(feed)
    return p


HANDLE_ADAPTERS = {
    "GitHub": github, "GitLab": gitlab, "Codeberg": codeberg, "Keybase": keybase, "Mastodon": mastodon,
    "Bluesky": bluesky, "Hacker News": hackernews, "DEV Community": devto, "Medium": medium, "Substack": substack,
    "Linktree": linktree, "Gravatar": gravatar, "Chess.com": chesscom, "Lichess": lichess, "Steam": steam,
    "Docker Hub": dockerhub, "npm": npm, "PyPI": pypi, "Reddit": reddit, "Telegram": telegram, "YouTube": youtube,
}
BUSINESS_ADAPTERS = {"GitHub", "GitLab", "Bluesky", "Mastodon", "Medium", "Substack", "Linktree", "YouTube",
                     "Telegram", "DEV Community"}


# ---------------------------------------------------------------- name-based sources
WIKIDATA_ACCOUNTS = {
    "P2002": ("X / Twitter", "https://x.com/{}"), "P2003": ("Instagram", "https://www.instagram.com/{}/"),
    "P2013": ("Facebook", "https://www.facebook.com/{}"), "P2397": ("YouTube channel", "https://www.youtube.com/channel/{}"),
    "P7085": ("TikTok", "https://www.tiktok.com/@{}"), "P6634": ("LinkedIn (person)", "https://www.linkedin.com/in/{}/"),
    "P4264": ("LinkedIn (company)", "https://www.linkedin.com/company/{}/"), "P2037": ("GitHub", "https://github.com/{}"),
    "P4033": ("Mastodon", "{}"), "P12361": ("Bluesky", "https://bsky.app/profile/{}"), "P11892": ("Threads", "https://www.threads.net/@{}"),
    "P3789": ("Telegram", "https://t.me/{}"), "P3185": ("VK", "https://vk.com/{}"), "P3579": ("Sina Weibo", "https://weibo.com/u/{}"),
    "P2847": ("Google+ (archived)", "https://plus.google.com/{}"), "P5797": ("Twitch", "https://www.twitch.tv/{}"),
    "P3836": ("Pinterest", "https://www.pinterest.com/{}/"), "P2850": ("Apple Music artist", "https://music.apple.com/artist/{}"),
    "P1902": ("Spotify artist", "https://open.spotify.com/artist/{}"), "P856": ("Official website", "{}"),
    "P1581": ("Official blog", "{}"), "P3984": ("Subreddit", "https://www.reddit.com/r/{}"),
}


def wikidata_accounts(f, entity_id: str) -> tuple[list[tuple[str, str]], dict]:
    j, r = _json(f, f"https://www.wikidata.org/wiki/Special:EntityData/{entity_id}.json")
    ent = ((j or {}).get("entities") or {}).get(entity_id) or {}
    out = []
    for prop, (label, tmpl) in WIKIDATA_ACCOUNTS.items():
        for cl in (ent.get("claims") or {}).get(prop, []):
            v = (((cl.get("mainsnak") or {}).get("datavalue") or {}).get("value"))
            if isinstance(v, str) and v:
                if prop == "P4033" and "@" in v:  # user@instance
                    user, inst = v.lstrip("@").split("@", 1)
                    v = f"https://{inst}/@{user}"
                out.append((label, tmpl.format(v)))
    return out, (r.raw if r else {})


def orcid(f, name):
    parts = name.split()
    if len(parts) < 2:
        return []
    j, r = _json(f, "https://pub.orcid.org/v3.0/expanded-search/",
                 params={"q": f'given-names:"{parts[0]}" AND family-name:"{parts[-1]}"', "rows": "5"},
                 headers={"Accept": "application/json"})
    out = []
    for x in (j or {}).get("expanded-result") or []:
        out.append({"title": f"ORCID {x.get('orcid-id')}: {x.get('given-names', '')} {x.get('family-names', '')} — "
                             f"{', '.join(x.get('institution-name') or [])[:120]}",
                    "url": f"https://orcid.org/{x.get('orcid-id')}"})
    return out


def openalex(f, name):
    j, r = _json(f, "https://api.openalex.org/authors", params={"search": name, "per-page": "5"})
    return [{"title": f"OpenAlex author {a.get('display_name')} — {a.get('works_count')} works; "
                      f"{((a.get('last_known_institutions') or [{}])[0] or {}).get('display_name', '')}",
             "url": a.get("id", "")} for a in (j or {}).get("results", [])]


def podcasts(f, name):
    j, r = _json(f, "https://itunes.apple.com/search", params={"term": name, "entity": "podcast", "limit": "5"})
    return [{"title": f"Podcast: {x.get('collectionName')} by {x.get('artistName')} ({x.get('releaseDate', '')[:10]})",
             "url": x.get("collectionViewUrl", "")} for x in (j or {}).get("results", [])]


def github_search(f, name):
    j, r = _json(f, "https://api.github.com/search/users", params={"q": f'fullname:"{name}"', "per_page": "5"})
    return [{"title": f"GitHub user {u.get('login')} (name search)", "url": u.get("html_url", "")}
            for u in (j or {}).get("items", [])]


def bluesky_search(f, name):
    j, r = _json(f, "https://public.api.bsky.app/xrpc/app.bsky.actor.searchActors", params={"q": name, "limit": "5"})
    return [{"title": f"Bluesky {a.get('handle')}: {a.get('displayName', '')} — {(a.get('description') or '')[:100]}",
             "url": f"https://bsky.app/profile/{a.get('handle')}"} for a in (j or {}).get("actors", [])]


def hn_mentions(f, name):
    j, r = _json(f, "https://hn.algolia.com/api/v1/search", params={"query": f'"{name}"', "tags": "story", "hitsPerPage": "5"})
    return [{"title": f"HN story: {h.get('title')} ({(h.get('created_at') or '')[:10]})", "url": h.get("url") or
             f"https://news.ycombinator.com/item?id={h.get('objectID')}"} for h in (j or {}).get("hits", [])]


NAME_SOURCES = {"ORCID": orcid, "OpenAlex": openalex, "Apple Podcasts": podcasts, "GitHub user search": github_search,
                "Bluesky search": bluesky_search, "Hacker News mentions": hn_mentions}

# Login-walled or terms-restricted platforms: recorded only from public cross-links.
LINK_ONLY = ["Instagram", "Facebook", "LinkedIn", "X / Twitter", "TikTok", "Threads", "Snapchat", "Pinterest",
             "Twitch", "WhatsApp Business", "VK", "Sina Weibo", "Douyin", "Xiaohongshu", "LINE", "KakaoTalk",
             "Naver Blog", "Discord", "Truth Social", "OnlyFans (never fetched)", "Spotify", "SoundCloud", "Patreon"]


def registry() -> list[tuple[str, str]]:
    """(platform, how it is covered) for the `platforms` command."""
    rows = [(n, "built-in public API / page check") for n in HANDLE_ADAPTERS]
    rows += [(f"Mastodon instance {i}", "built-in (account lookup)") for i in MASTODON_INSTANCES[1:]]
    rows += [(n, "name search (public API)") for n in NAME_SOURCES]
    rows += [("Wikidata official accounts", "name search: official handles of public figures and companies")]
    rows += [(n, "link-only: recorded from public cross-links, never scraped") for n in LINK_ONLY]
    return rows


# ---------------------------------------------------------------- integration with a case
def _norm(u: str) -> str:
    u = (u or "").lower().strip().split("?")[0].split("#")[0].rstrip("/")
    u = re.sub(r"^https?://(www\.|m\.|mobile\.)?", "", u)
    return u.replace("twitter.com/", "x.com/")


def add_profile(case, parent_id: str, p: Profile, found_by: str):
    loc = f"; self-published location: {p.location}" if p.location else ""
    summary = f"{p.platform}: @{p.handle}" + (f" ({p.name})" if p.name else "") + (f" — {p.bio[:140]}" if p.bio else "")
    acc = case.add_lead("account", summary + " — unverified until a second signal", [parent_id], source_url=p.url,
                        found_by=found_by, confidence=0.3,
                        notes=f"links: {' '.join(p.links[:12])}{loc}")
    if p.raw.get("sha256"):
        case.add_evidence(acc.lead_id, p.api_url or p.url, "source", p.raw, quote=(p.bio or p.name or p.handle)[:200])
    for post in p.posts[:5]:
        if not post.get("url"):
            continue
        try:
            check_url(post["url"])
        except GuardrailError:
            continue
        case.add_lead("post", f"{(post.get('date') or '')[:10]} {post.get('title') or 'post'}".strip(), [acc.lead_id],
                      source_url=post["url"], found_by=f"{found_by}:posts", confidence=0.3)
    return acc


def cross_signals(case, profiles: list[tuple[Profile, object]]) -> int:
    """Profiles that link to each other (or Keybase proofs) confirm each other."""
    index = {_norm(p.url): acc for p, acc in profiles}
    biz = (case.meta.get("business") or {}).get("domain", "")
    if biz:
        index.setdefault(_norm("https://" + biz), None)
    n = 0
    for p, acc in profiles:
        for link in p.links + p.proofs:
            target = index.get(_norm(link))
            if _norm(link) not in index or _norm(link) == _norm(p.url):
                continue
            kind = "Keybase proof" if link in p.proofs else "cross-link"
            case.add_evidence(acc.lead_id, link, "signal", p.raw, quote=f"{kind} from {p.platform} to {link}")
            if target is not None:
                case.add_evidence(target.lead_id, p.url, "signal", p.raw, quote=f"linked from {p.platform} profile {p.url}")
            n += 1
    return n


def run_handles(case, f: Fetcher, handles: list[str], parent_id: str, business_only: bool = False,
                seconds_per_handle: float | None = None) -> dict:
    import time
    profiles = []
    for u in handles:
        if not re.fullmatch(r"[A-Za-z0-9._-]{2,40}", u):
            continue
        deadline = time.monotonic() + seconds_per_handle if seconds_per_handle else None
        for name, fn in HANDLE_ADAPTERS.items():
            if business_only and name not in BUSINESS_ADAPTERS:
                continue
            if deadline and time.monotonic() > deadline:
                f.log("NOTE", f"platforms:{u}", "SKIP", 0, "", "per-handle time budget spent")
                break
            res = fn(f, u)
            for p in (res if isinstance(res, list) else [res] if res else []):
                profiles.append((p, add_profile(case, parent_id, p, f"platform:{name}")))
    return {"profiles": len(profiles), "signals": cross_signals(case, profiles)}


def run_names(case, f: Fetcher, llm, name: str, parent_id: str, wikidata_ids: list[str] = ()) -> dict:
    stats = {}
    for src, fn in NAME_SOURCES.items():
        hits = fn(f, name)
        kept = 0
        for h in hits:
            if not h.get("url", "").startswith("http"):
                continue
            rel, sc, _ = llm.judge(name, case.meta.get("case_name", ""), h["title"])
            if not rel:
                continue
            case.add_lead("mention", h["title"], [parent_id], source_url=h["url"], found_by=f"name:{src}", confidence=0.3)
            kept += 1
        stats[src] = kept
    accounts = 0
    for qid in wikidata_ids:
        accs, raw = wikidata_accounts(f, qid)
        for label, url in accs:
            try:
                check_url(url)
            except GuardrailError:
                continue
            t = "document" if label.startswith("Official") else "account"
            l = case.add_lead(t, f"{label} listed on Wikidata {qid}: {url}", [parent_id], source_url=url,
                              found_by="wikidata:accounts", confidence=0.5)
            case.add_evidence(l.lead_id, f"https://www.wikidata.org/wiki/{qid}", "signal", raw,
                              quote=f"official {label} recorded on Wikidata {qid}")
            accounts += 1
    stats["wikidata_accounts"] = accounts
    return stats


def show_registry() -> str:
    rows = registry()
    lines = [f"{len(rows)} named platforms, plus username databases: WhatsMyName (~690 sites), "
             f"Sherlock (~470 sites), Maigret (3,000+ sites).", ""]
    w = max(len(r[0]) for r in rows)
    lines += [f"  {n.ljust(w)}  {how}" for n, how in rows]
    return "\n".join(lines)
