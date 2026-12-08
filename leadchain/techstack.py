"""Website tech stack from the company's own homepage (public HTML only): the generator meta tag, script and link
sources, and well-known markers in the markup. Plain pattern matching, no LLM, no third-party lookup service.
"""
from __future__ import annotations

import re

# (name, category, regex over the lower-cased HTML)
SIGNATURES = [
    ("WordPress", "CMS", r"/wp-content/|/wp-includes/|<meta[^>]+generator[^>]+wordpress"),
    ("Elementor", "page builder", r"elementor"),
    ("WooCommerce", "e-commerce", r"woocommerce"),
    ("Shopify", "e-commerce", r"cdn\.shopify\.com|shopify\.theme"),
    ("Wix", "site builder", r"static\.wixstatic\.com|<meta[^>]+generator[^>]+wix"),
    ("Squarespace", "site builder", r"squarespace\.com|static1\.squarespace"),
    ("Webflow", "site builder", r"webflow\.(?:com|io)|data-wf-page"),
    ("Joomla", "CMS", r"<meta[^>]+generator[^>]+joomla|/media/jui/"),
    ("Drupal", "CMS", r"<meta[^>]+generator[^>]+drupal|/sites/default/files/|drupal-settings-json"),
    ("Next.js", "framework", r"/_next/static/|__next_data__"),
    ("Nuxt", "framework", r"/_nuxt/|__nuxt"),
    ("React", "JS library", r"react(?:\.production)?(?:\.min)?\.js|data-reactroot"),
    ("Vue.js", "JS library", r"vue(?:\.runtime)?(?:\.min)?\.js|data-v-[0-9a-f]{6}"),
    ("Angular", "framework", r"ng-version=|angular(?:\.min)?\.js"),
    ("jQuery", "JS library", r"jquery[.-][0-9.]*(?:min\.)?js|jquery\.min\.js"),
    ("Bootstrap", "CSS framework", r"bootstrap(?:\.min)?\.(?:css|js)"),
    ("Tailwind CSS", "CSS framework", r"tailwind"),
    ("Google Analytics", "analytics", r"google-analytics\.com|gtag\(|googletagmanager\.com/gtag"),
    ("Google Tag Manager", "tag manager", r"googletagmanager\.com/gtm\.js|gtm-[a-z0-9]{4,}"),
    ("Meta Pixel", "advertising", r"connect\.facebook\.net/[^\"']*fbevents\.js|fbq\("),
    ("Hotjar", "analytics", r"static\.hotjar\.com|hotjar"),
    ("HubSpot", "marketing", r"js\.hs-scripts\.com|hs-analytics|hubspot"),
    ("Cloudflare", "CDN", r"cdnjs\.cloudflare\.com|cdn-cgi/"),
    ("reCAPTCHA", "security", r"google\.com/recaptcha|grecaptcha"),
    ("WhatsApp chat", "chat", r"wa\.me/|api\.whatsapp\.com/send"),
    ("Tawk.to", "chat", r"embed\.tawk\.to"),
    ("Intercom", "chat", r"widget\.intercom\.io"),
    ("Zendesk", "support", r"static\.zdassets\.com|zopim"),
    ("Calendly", "booking", r"assets\.calendly\.com|calendly\.com/"),
    ("Practo", "booking", r"practo\.com"),
    ("Google Maps", "maps", r"maps\.googleapis\.com|google\.com/maps/embed"),
    ("Font Awesome", "icons", r"font-?awesome"),
    ("Google Fonts", "fonts", r"fonts\.googleapis\.com"),
]
GENERATOR_RE = re.compile(r"<meta[^>]+name=[\"']generator[\"'][^>]+content=[\"']([^\"']{2,80})[\"']", re.I)


def fingerprint(html: str) -> dict:
    """{'technologies': [names, sorted], 'by_category': {cat: [names]}, 'generator': str}"""
    low = html.lower()
    found = {}
    for name, cat, rx in SIGNATURES:
        if re.search(rx, low):
            found[name] = cat
    gen = GENERATOR_RE.search(html)
    by_cat: dict[str, list[str]] = {}
    for n, c in sorted(found.items()):
        by_cat.setdefault(c, []).append(n)
    return {"technologies": sorted(found), "by_category": by_cat, "generator": gen.group(1).strip() if gen else ""}


def detect(case, f) -> dict:
    """Fetch the business homepage once (rate-limited, robots-respecting, taped) and fingerprint it. The result goes
    in case.meta['techstack'] and is returned; a fetch failure returns {'status': 'skipped', 'reason': ...}."""
    from net import FetchRefused
    biz = (case.meta.get("business") or {}).get("domain", "")
    if not biz:
        res = {"status": "skipped", "reason": "no company website given (--domain)"}
        case.meta["techstack"] = res
        return res
    url = biz if biz.startswith("http") else f"https://{biz.strip('/')}/"
    try:
        r = f.get(url, purpose="website tech stack")
    except FetchRefused as e:
        res = {"status": "skipped", "reason": f"homepage not fetched: {e}"}
        case.meta["techstack"] = res
        return res
    except Exception as e:
        res = {"status": "skipped", "reason": f"homepage not fetched: {type(e).__name__}"}
        case.meta["techstack"] = res
        return res
    if r.status >= 400:
        res = {"status": "skipped", "reason": f"homepage answered HTTP {r.status}"}
        case.meta["techstack"] = res
        return res
    html = r.body.decode("utf-8", errors="replace") if r.body else r.text
    res = {"status": "done", "url": r.url, **fingerprint(html)}
    case.meta["techstack"] = res
    if res["technologies"]:
        parents = [min(case.leads)] if case.leads else []
        case.add_lead("claim", "Website tech stack: " + ", ".join(res["technologies"]), parents, source_url=r.url,
                      found_by="techstack", confidence=0.9, notes="fingerprinted from the public homepage HTML")
    return res
