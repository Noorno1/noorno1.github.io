"""Case file PDF: cases/<slug>/dossier.pdf.

One document holding everything a case has collected: the subject, the
record (for crime cases), verified facts and timeline, the footprint,
photos with their rights, every lead by status, every saved source with its
SHA-256, the request log and the method. Built with plain code from
case.json, leads.csv, evidence.csv, raw/ and media/; no LLM.

The cover is styled as a research folder marked "Confidential". It is a
private research file, not a government document, and it says so.
"""
from __future__ import annotations

import html
import random
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont, TTFontFile
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame, KeepTogether, NextPageTemplate,
                                PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)
from reportlab.platypus.tableofcontents import TableOfContents

import intl
from report import _chain, _date_of, _strong, is_fact
from store import now_iso
from identity import rejection_reason
from tiers import is_aggregator, registered_domain

# ---------------------------------------------------------------- palette (matches graph.html)
INK = colors.HexColor("#18263A")
INK2 = colors.HexColor("#4E5B6B")
INK3 = colors.HexColor("#8A95A3")
RULE = colors.HexColor("#D5DBE1")
ZEBRA = colors.HexColor("#F3F5F7")
KRAFT = colors.HexColor("#DCC594")
KRAFT_BACK = colors.HexColor("#C7AA72")
KRAFT_INK = colors.HexColor("#7A6236")
STAMP = colors.HexColor("#A8322A")
LINK = colors.HexColor("#2C5BC7")
TIER = {"T1": colors.HexColor("#1E7B5A"), "T2": colors.HexColor("#2C5BC7"), "T3": colors.HexColor("#6F7B88"),
        "T4": colors.HexColor("#B3261E")}
STATUS = {"verified": colors.HexColor("#1E7B5A"), "open": colors.HexColor("#2C5BC7"),
          "expanding": colors.HexColor("#C98A12"), "needs-public-confirm": colors.HexColor("#B3261E"),
          "dead": colors.HexColor("#9AA1AA"), "namesake?": colors.HexColor("#8A5A9E"),
          "not-subject": colors.HexColor("#5B3A6B")}
STATUS_LABEL = {"verified": "Verified", "open": "Open", "expanding": "Expanding",
                "needs-public-confirm": "Needs public confirmation", "dead": "Dead end",
                "namesake?": "Possible namesake", "not-subject": "Namesake – not the subject"}
TIER_LABEL = {"T1": "Court or government record", "T2": "Established news", "T3": "Other open source",
              "T4": "Forum, aggregator or dark web"}
PROFILE_LABEL = {"crime": "True-crime research", "sales-prospect": "Sales prospect", "client-research": "Client research"}

# ---------------------------------------------------------------- fonts
SUP = "/System/Library/Fonts/Supplemental/"
DJ = "/usr/share/fonts/truetype/dejavu/"
LB = "/usr/share/fonts/truetype/liberation/"
FONT_CHOICES = {
    "serif": [("ttc", "/System/Library/Fonts/Supplemental/Charter.ttc", ("Charter-Roman", "Charter-Bold", "Charter-Italic")),
              ("ttf", (SUP + "Georgia.ttf", SUP + "Georgia Bold.ttf", SUP + "Georgia Italic.ttf")),
              ("ttf", (LB + "LiberationSerif-Regular.ttf", LB + "LiberationSerif-Bold.ttf", LB + "LiberationSerif-Italic.ttf")),
              ("ttf", (DJ + "DejaVuSerif.ttf", DJ + "DejaVuSerif-Bold.ttf", DJ + "DejaVuSerif-Italic.ttf")),
              ("builtin", ("Times-Roman", "Times-Bold", "Times-Italic"))],
    "sans": [("ttc", "/System/Library/Fonts/Avenir Next.ttc", ("AvenirNext-Regular", "AvenirNext-DemiBold", "AvenirNext-Italic")),
             ("ttf", (SUP + "Arial.ttf", SUP + "Arial Bold.ttf", SUP + "Arial Italic.ttf")),
             ("ttf", (LB + "LiberationSans-Regular.ttf", LB + "LiberationSans-Bold.ttf", LB + "LiberationSans-Italic.ttf")),
             ("ttf", (DJ + "DejaVuSans.ttf", DJ + "DejaVuSans-Bold.ttf", DJ + "DejaVuSans-Oblique.ttf")),
             ("builtin", ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique"))],
    "mono": [("ttc", "/System/Library/Fonts/Menlo.ttc", ("Menlo-Regular", "Menlo-Bold", "Menlo-Italic")),
             ("ttf", (DJ + "DejaVuSansMono.ttf", DJ + "DejaVuSansMono-Bold.ttf", DJ + "DejaVuSansMono-Oblique.ttf")),
             ("builtin", ("Courier", "Courier-Bold", "Courier-Oblique"))],
}
UNICODE_FALLBACK = [SUP + "Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf", DJ + "DejaVuSans.ttf"]
F: dict[str, str] = {}          # role -> font name; role+"-b", role+"-i"
_COVER: set[int] = set()        # code points the body fonts can draw
_UNI = ""                       # fallback font name, if any
_UNI_COVER: set[int] = set()


def _ttc_index(path: str, psname: str) -> int | None:
    for i in range(32):
        try:
            ff = TTFontFile(path, subfontIndex=i)
        except Exception:
            return None
        n = ff.name.decode() if isinstance(ff.name, bytes) else ff.name
        if n == psname:
            return i
    return None


def _register(role: str) -> None:
    for kind, *spec in FONT_CHOICES[role]:
        names = [f"LC{role}", f"LC{role}-b", f"LC{role}-i"]
        try:
            if kind == "builtin":
                names = list(spec[0])
            elif kind == "ttc":
                path, ps = spec
                if not Path(path).exists():
                    continue
                idx = [_ttc_index(path, p) for p in ps]
                if None in idx:
                    continue
                for n, i in zip(names, idx):
                    pdfmetrics.registerFont(TTFont(n, path, subfontIndex=i))
            else:
                if not all(Path(p).exists() for p in spec[0]):
                    continue
                for n, p in zip(names, spec[0]):
                    pdfmetrics.registerFont(TTFont(n, p))
        except Exception:
            continue
        pdfmetrics.registerFontFamily(names[0], normal=names[0], bold=names[1], italic=names[2], boldItalic=names[1])
        F[role], F[role + "-b"], F[role + "-i"] = names
        if role == "serif":
            face = getattr(pdfmetrics.getFont(names[0]), "face", None)
            _COVER.update(getattr(face, "charToGlyph", {}) or range(32, 256))
        return


def setup_fonts() -> dict:
    global _UNI
    if F:
        return F
    for role in ("serif", "sans", "mono"):
        _register(role)
    for p in UNICODE_FALLBACK:
        if Path(p).exists():
            try:
                pdfmetrics.registerFont(TTFont("LCuni", p))
                _UNI = "LCuni"
                _UNI_COVER.update(pdfmetrics.getFont("LCuni").face.charToGlyph)
                break
            except Exception:
                continue
    return F


# ---------------------------------------------------------------- text helpers
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


# set by Dossier.write: the case's output redaction pass, and the text drawn into the PDF (for the final scan)
_REDACT = None
LAST_TEXT: list[str] = []
LAST_CASE: str = ""  # the case folder LAST_TEXT belongs to (the final scan ignores another case's text)


def t(s) -> str:
    """Escape for Paragraph markup and route characters the body font lacks to the Unicode fallback.
    Every string passes the case's redaction pass first and is recorded for the final redaction scan."""
    s = _CTRL.sub("", str(s if s is not None else ""))
    if _REDACT is not None:
        s = _REDACT(s)
    LAST_TEXT.append(s)
    out, run = [], []

    def flush():
        if run:
            out.append(f'<font name="{_UNI}">{html.escape("".join(run), quote=False)}</font>')
            run.clear()
    for ch in s:
        cp = ord(ch)
        if _UNI and cp > 0x7E and cp not in _COVER and cp in _UNI_COVER:
            run.append(ch)
        else:
            flush()
            out.append(html.escape(ch, quote=False))
    flush()
    return "".join(out)


def link(url: str, label: str | None = None) -> str:
    if not url:
        return "—"
    return f'<a href="{html.escape(url, quote=True)}" color="#2C5BC7">{t(label or url)}</a>'


_MARKUP = ('<a href="', "<br/>", "<font ", "<b>")


def para(v: str, style) -> Paragraph:
    """Paragraph from helper-built markup, or from plain text; never fails on stray markup."""
    if any(m in v for m in _MARKUP):
        try:
            return Paragraph(v, style)
        except Exception:
            pass
    return Paragraph(t(v), style)


def kv_notes(notes: str) -> dict:
    return dict(x.split("=", 1) for x in (notes or "").split("; ") if "=" in x)


def plural(n: int, word: str, many: str = "") -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def short_date(iso: str) -> str:
    return (iso or "")[:10]


# ---------------------------------------------------------------- styles
def styles() -> dict:
    s, b, m = F["serif"], F["sans"], F["mono"]
    S = {
        "h1": ParagraphStyle("H1", fontName=F["serif-b"], fontSize=21, leading=26, textColor=INK, spaceBefore=2,
                             spaceAfter=4, keepWithNext=1),
        "h1sub": ParagraphStyle("h1sub", fontName=s, fontSize=10.5, leading=15, textColor=INK2, spaceAfter=12,
                                keepWithNext=1),
        "h2": ParagraphStyle("H2", fontName=F["sans-b"], fontSize=11.5, leading=15, textColor=INK, spaceBefore=14,
                             spaceAfter=6, keepWithNext=1),
        "body": ParagraphStyle("body", fontName=s, fontSize=10, leading=14.6, textColor=INK, spaceAfter=6),
        "lede": ParagraphStyle("lede", fontName=s, fontSize=12.5, leading=18.5, textColor=INK, spaceAfter=10),
        "quote": ParagraphStyle("quote", fontName=F["serif-i"], fontSize=10.5, leading=15.2, textColor=INK),
        "small": ParagraphStyle("small", fontName=b, fontSize=8.2, leading=11, textColor=INK2),
        "cell": ParagraphStyle("cell", fontName=b, fontSize=8.3, leading=10.8, textColor=INK),
        "cellserif": ParagraphStyle("cellserif", fontName=s, fontSize=9, leading=12, textColor=INK),
        "head": ParagraphStyle("head", fontName=F["sans-b"], fontSize=7.8, leading=10, textColor=INK2),
        "badge": ParagraphStyle("badge", fontName=F["sans-b"], fontSize=7.8, leading=10, textColor=colors.white,
                                alignment=TA_CENTER),
        "mono": ParagraphStyle("mono", fontName=m, fontSize=6.6, leading=8.6, textColor=INK2),
        "key": ParagraphStyle("key", fontName=b, fontSize=8.6, leading=11.5, textColor=INK2),
        "val": ParagraphStyle("val", fontName=s, fontSize=10, leading=13.5, textColor=INK),
        "num": ParagraphStyle("num", fontName=F["serif-b"], fontSize=20, leading=22, textColor=INK),
        "toc0": ParagraphStyle("toc0", fontName=s, fontSize=11.5, leading=16.5, textColor=INK, leftIndent=0),
        "callout": ParagraphStyle("callout", fontName=F["serif-b"], fontSize=12.5, leading=17, textColor=INK),
        "empty": ParagraphStyle("empty", fontName=F["serif-i"], fontSize=10, leading=14, textColor=INK2, spaceAfter=6),
    }
    return S


# ---------------------------------------------------------------- flowables

def _sourced_dob(case) -> str:
    """The subject's date of birth as identity-matched sources state it ('verified' only with two), or a dash."""
    if case.profile != "crime":
        return "—"
    import crimerecord
    rows = [r for r in crimerecord.case_fact_rows(case) if r["key"] == "dob"]
    if not rows:
        return "not stated by a matched source"
    r = rows[0]
    return f"{r['value']} ({'verified' if r['verified'] else 'one source, not verified'}: {r['leads'][0].source_url})"

class PhotoBox(Flowable):
    """A photo fitted into a box, with a red band when it must not be published."""

    def __init__(self, path: Path, w: float, h: float, band: str = ""):
        super().__init__()
        self.path, self.w, self.h, self.band = path, w, h, band
        self.width, self.height = w, h
        try:
            self.img = ImageReader(str(path))
            self.iw, self.ih = self.img.getSize()
        except Exception:
            self.img = None

    def draw(self):
        c = self.canv
        c.setFillColor(ZEBRA)
        c.setStrokeColor(RULE)
        c.rect(0, 0, self.w, self.h, fill=1, stroke=1)
        if self.img:
            sc = min((self.w - 6) / self.iw, (self.h - 6) / self.ih)
            dw, dh = self.iw * sc, self.ih * sc
            c.drawImage(self.img, (self.w - dw) / 2, (self.h - dh) / 2, dw, dh, mask="auto")
        else:
            c.setFillColor(INK3)
            c.setFont(F["sans"], 8)
            c.drawCentredString(self.w / 2, self.h / 2, "Image could not be read")
        if self.band:
            c.setFillColor(STAMP)
            c.rect(0, 0, self.w, 15, fill=1, stroke=0)
            c.setFillColor(colors.white)
            c.setFont(F["sans-b"], 7.6)
            c.drawCentredString(self.w / 2, 4.6, self.band)


class Pill(Flowable):
    """Tier badge: a small coloured pill."""

    def __init__(self, tier: str):
        super().__init__()
        self.tier = tier or "—"
        self.width, self.height = 20, 11

    def draw(self):
        c = self.canv
        c.setFillColor(TIER.get(self.tier, INK3))
        c.roundRect(0, 0, self.width, self.height, 3, fill=1, stroke=0)
        c.setFillColor(colors.white)
        c.setFont(F["sans-b"], 7.4)
        c.drawCentredString(self.width / 2, 3, self.tier)


class Rule(Flowable):
    def __init__(self, width=None, color=RULE, thick=0.6, space=6):
        super().__init__()
        self.wd, self.color, self.thick, self.space = width, color, thick, space

    def wrap(self, aw, ah):
        self.width = self.wd or aw
        return self.width, self.space * 2

    def draw(self):
        self.canv.setStrokeColor(self.color)
        self.canv.setLineWidth(self.thick)
        self.canv.line(0, self.space, self.width, self.space)


# ---------------------------------------------------------------- document
class _NumberedCanvas(rl_canvas.Canvas):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._pages = []

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        n = len(self._pages)
        for st in self._pages:
            self.__dict__.update(st)
            if self._pageNumber > 1:
                w, _ = A4
                self.setFont(F["sans"], 8)
                self.setFillColor(INK2)
                self.drawRightString(w - 20 * mm, 12 * mm, f"Page {self._pageNumber} of {n}")
            super().showPage()
        super().save()


class _Doc(BaseDocTemplate):
    def __init__(self, path: Path, ctx: "Dossier"):
        super().__init__(str(path), pagesize=A4, leftMargin=24 * mm, rightMargin=20 * mm, topMargin=24 * mm,
                         bottomMargin=22 * mm, title=f"Case file: {ctx.case.meta['case_name']}",
                         author="LeadChain", subject="Open-source research file", creator="LeadChain")
        W, H = A4
        self.ctx = ctx
        body = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="body")
        cover = Frame(0, 0, W, H, id="cover", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        self.addPageTemplates([PageTemplate("cover", [cover], onPage=ctx.draw_cover),
                               PageTemplate("body", [body], onPage=ctx.draw_page)])

    def beforeDocument(self):
        self._hseq = 0
        self._top = False

    def afterFlowable(self, f):
        if isinstance(f, Paragraph) and f.style.name in ("H1", "H2"):
            self._hseq += 1
            key = f"h{self._hseq}"
            text = f.getPlainText()
            self.canv.bookmarkPage(key)
            level = 0 if f.style.name == "H1" else 1
            if level == 1 and not self._top:
                return
            self._top = True
            self.canv.addOutlineEntry(text, key, level=level, closed=level == 0)
            if level == 0:
                self.notify("TOCEntry", (0, text, self.page, key))


# ---------------------------------------------------------------- the dossier
class Dossier:
    def __init__(self, case):
        setup_fonts()
        self.case = case
        self.S = styles()
        self.m = case.meta
        self.subj = case.subject
        self.leads = sorted(case.leads.values(), key=lambda l: l.lead_id)
        self.by_status = defaultdict(list)
        for l in self.leads:
            self.by_status[l.status].append(l)
        self.generated = now_iso()
        self.sources = self._sources()
        self.record = None
        if case.profile == "crime":
            import crimerecord
            dg = crimerecord.record_digest(case)
            self.record = dg if dg["searched"] else None
        self.section = 0

    # -------------------------------------------------- data
    def _sources(self) -> list[dict]:
        out: dict[tuple, dict] = {}
        for e in self.case.evidence:
            if not e.raw_sha256:
                continue
            k = (e.url, e.raw_sha256)
            row = out.setdefault(k, {"url": e.url, "tier": e.tier, "raw": e.raw_file, "sha": e.raw_sha256,
                                     "fetched": e.fetched_at, "kinds": set(), "leads": []})
            row["kinds"].add(e.kind)
            if e.lead_id not in row["leads"]:
                row["leads"].append(e.lead_id)
        return sorted(out.values(), key=lambda r: ({"T1": 0, "T2": 1, "T3": 2, "T4": 3}.get(r["tier"], 9), r["url"]))

    def photos(self) -> list:
        out = []
        for l in self.leads:
            if l.type != "media":
                continue
            kv = kv_notes(l.notes)
            f = kv.get("file") or kv.get("path") or ""
            p = (self.case.dir / f) if f else None
            if p and p.exists() and p.is_file():
                out.append((l, kv, p))
        return out

    def cover_photo(self):
        best = None
        for l, kv, p in self.photos():
            if l.found_by != "record:photo" or kv.get("identity") != "matched" or is_aggregator(l.source_url):
                continue
            lic = kv.get("license", "")
            rank = 0 if "public domain" in lic else 1 if l.source_tier == "T1" else 2 if l.source_tier == "T2" else 9
            if rank < 9 and (best is None or rank < best[0]):
                best = (rank, l, kv, p)
        return best[1:] if best else None

    # -------------------------------------------------- page furniture
    def draw_cover(self, c, doc):
        W, H = A4
        rnd = random.Random(self.case.slug)
        c.saveState()
        # folder back, front and tab
        c.setFillColor(KRAFT_BACK)
        c.rect(0, 0, W, H, fill=1, stroke=0)
        c.setFillColor(KRAFT)
        p = c.beginPath()
        p.moveTo(0, 0)
        p.lineTo(0, H - 58)
        p.lineTo(W - 236, H - 58)
        p.curveTo(W - 226, H - 58, W - 224, H - 30, W - 212, H - 30)
        p.lineTo(W - 64, H - 30)
        p.curveTo(W - 52, H - 30, W - 50, H - 58, W - 40, H - 58)
        p.lineTo(W, H - 58)
        p.lineTo(W, 0)
        p.close()
        c.drawPath(p, fill=1, stroke=0)
        # paper fibre specks
        for _ in range(900):
            c.setFillColor(colors.Color(0.35, 0.25, 0.1, alpha=rnd.uniform(0.03, 0.09)))
            x, y = rnd.uniform(0, W), rnd.uniform(0, H - 60)
            c.circle(x, y, rnd.uniform(0.2, 0.9), fill=1, stroke=0)
        c.setFillColor(KRAFT_INK)
        c.setFont(F["mono"], 10)
        c.drawCentredString(W - 138, H - 50, f"File {self.case.slug[:24]}")

        # label
        lx, lw = 46, W - 92
        name = Paragraph(t(self.subj["name"]), ParagraphStyle("cv", fontName=F["serif-b"], fontSize=34, leading=38,
                                                              textColor=INK))
        _, nh = name.wrap(lw - 52, 90)
        cn = self.m.get("case_name") or ""
        sub, sh = None, 0
        if cn and cn != self.subj["name"]:
            sub = Paragraph(t(cn), ParagraphStyle("cvs", fontName=F["serif-i"], fontSize=13, leading=17, textColor=INK2))
            _, sh = sub.wrap(lw - 52, 40)
            sh += 6
        lh = 52 + nh + 6 + sh + 8 + 30 + 42 + 34          # label sized to its content
        ly = H - 92 - lh
        c.setFillColor(colors.Color(0.2, 0.15, 0.05, alpha=0.16))
        c.rect(lx + 3, ly - 4, lw, lh, fill=1, stroke=0)
        c.setFillColor(colors.HexColor("#FDFCF8"))
        c.rect(lx, ly, lw, lh, fill=1, stroke=0)
        c.setFillColor(INK2)
        c.setFont(F["sans"], 9.5)
        c.drawString(lx + 26, ly + lh - 34, f"LeadChain research file · {PROFILE_LABEL[self.case.profile]}")
        name.drawOn(c, lx + 26, ly + lh - 52 - nh)
        y = ly + lh - 58 - nh
        if sub:
            sub.drawOn(c, lx + 26, y - sh + 6)
            y -= sh
        c.setStrokeColor(RULE)
        c.setLineWidth(0.7)
        c.line(lx + 26, y - 8, lx + lw - 26, y - 8)
        country = intl.country(self.subj.get("country") or "") or {}
        fields = [("File no.", self.case.slug), ("Opened", short_date(self.m.get("created_at", ""))),
                  ("Compiled", short_date(self.generated)), ("Subject role", self.subj.get("role") or "unknown"),
                  ("Search area (input)", self.subj.get("location") or "—"), ("Country", country.get("name") or "—")]
        if self.case.profile == "sales-prospect":
            fields[3] = ("Company", self.m.get("business", {}).get("name") or "—")
        fy = y - 30
        for i, (k, v) in enumerate(fields):
            fx = lx + 26 + (i % 2) * (lw - 52) / 2
            yy = fy - (i // 2) * 21
            c.setFillColor(INK3)
            c.setFont(F["sans"], 8.5)
            c.drawString(fx, yy, k)
            c.setFillColor(INK)
            c.setFont(F["mono"], 9.5)
            c.drawString(fx + 66, yy, str(v)[:34])

        # stamp
        c.saveState()
        c.translate(W - 182, ly - 30)
        c.rotate(-8)
        c.setStrokeColor(colors.Color(0.66, 0.2, 0.16, alpha=0.85))
        c.setFillColor(colors.Color(0.66, 0.2, 0.16, alpha=0.85))
        c.setLineWidth(2.2)
        c.roundRect(-112, -30, 224, 60, 5, fill=0, stroke=1)
        c.setLineWidth(0.8)
        c.roundRect(-106, -24, 212, 48, 3, fill=0, stroke=1)
        c.setFont(F["sans-b"], 23)
        c.drawCentredString(0, -2, "CONFIDENTIAL")
        c.setFont(F["sans-b"], 7.4)
        c.drawCentredString(0, -16, "Research file · public sources only")
        c.restoreState()

        # photo or handling note
        mid_top = ly - 100
        ph = self.cover_photo()
        hx = 46
        if ph:
            l, kv, path = ph
            c.saveState()
            c.translate(70, max(mid_top - 220, 186))
            c.rotate(2.5)
            c.setFillColor(colors.Color(0.2, 0.15, 0.05, alpha=0.18))
            c.rect(3, -4, 164, 206, fill=1, stroke=0)
            c.setFillColor(colors.white)
            c.rect(0, 0, 164, 206, fill=1, stroke=0)
            try:
                img = ImageReader(str(path))
                iw, ih = img.getSize()
                sc = min(148 / iw, 170 / ih)
                c.drawImage(img, 8 + (148 - iw * sc) / 2, 30 + (170 - ih * sc) / 2, iw * sc, ih * sc, mask="auto")
            except Exception:
                pass
            cap = Paragraph(f"Source: {t(registered_domain(l.source_url))}. {t(re.split(r'\.\s+(?=[A-Z])', kv.get('license', ''))[0])}",
                            ParagraphStyle("cvc", fontName=F["sans"], fontSize=6.6, leading=8, textColor=INK2))
            _, ch = cap.wrap(148, 24)
            cap.drawOn(c, 8, max(3, 25 - ch))
            # paper clip
            c.setStrokeColor(colors.HexColor("#8C949C"))
            c.setLineWidth(2)
            c.roundRect(118, 176, 16, 48, 8, fill=0, stroke=1)
            c.roundRect(122, 186, 8, 34, 4, fill=0, stroke=1)
            c.restoreState()
            hx = 262
        note = ("<b>How this file was made.</b> LeadChain collected every item here from public sources: court and "
                "government records, established news, and open web pages. Each source was saved with its SHA-256 "
                "hash and fetch time (appendix A). A lead is <b>verified</b> only with a court, government or news "
                "source, or two independent open sources. Personal phone numbers, emails, home addresses, and the "
                "names of victims' relatives and minors are redacted. Forum and aggregator material is marked "
                "unconfirmed and must not be published.")
        np_ = Paragraph(note, ParagraphStyle("cvn", fontName=F["serif"], fontSize=9.6, leading=14, textColor=INK))
        nw = W - hx - 46
        _, nh2 = np_.wrap(nw - 28, 260)
        c.setFillColor(colors.Color(1, 1, 1, alpha=0.55))
        c.rect(hx, mid_top - nh2 - 26, nw, nh2 + 26, fill=1, stroke=0)
        np_.drawOn(c, hx + 14, mid_top - nh2 - 13)

        # tally card
        tx, ty, tw, th = 46, 54, W - 92, 116
        c.setFillColor(colors.Color(0.2, 0.15, 0.05, alpha=0.16))
        c.rect(tx + 3, ty - 4, tw, th, fill=1, stroke=0)
        c.setFillColor(colors.HexColor("#FDFCF8"))
        c.rect(tx, ty, tw, th, fill=1, stroke=0)
        if self.record:
            head = "Record status: " + self.record["status"]
        elif self.case.profile == "crime":
            head = "Record status: no criminal-record search has been run for this case."
        else:
            head = f"Profile: {PROFILE_LABEL[self.case.profile]}."
        hp = Paragraph(t(head), ParagraphStyle("cvh", fontName=F["serif-b"], fontSize=11, leading=14.5, textColor=INK))
        _, hh = hp.wrap(tw - 40, 40)
        hp.drawOn(c, tx + 20, ty + th - 16 - hh)
        stats = [(len(self.leads), "leads"), (len(self.by_status["verified"]), "verified"),
                 (len(self.sources), "saved sources"), (len(self.photos()), "photos"),
                 (len(self.by_status["needs-public-confirm"]), "to confirm")]
        cw = (tw - 40) / len(stats)
        for i, (n, lab) in enumerate(stats):
            x = tx + 20 + i * cw
            c.setFillColor(INK)
            c.setFont(F["serif-b"], 24)
            c.drawString(x, ty + 30, str(n))
            c.setFillColor(INK2)
            c.setFont(F["sans"], 8.6)
            c.drawString(x, ty + 16, lab)
        c.restoreState()

    def draw_page(self, c, doc):
        W, H = A4
        c.saveState()
        c.setFillColor(KRAFT)
        c.rect(0, 0, 7 * mm, H, fill=1, stroke=0)
        c.setFillColor(INK2)
        c.setFont(F["sans"], 8)
        c.drawString(24 * mm, H - 14 * mm, f"{self.subj['name']}, file {self.case.slug}"[:90])
        c.setFillColor(STAMP)
        c.setFont(F["sans-b"], 8)
        c.drawRightString(W - 20 * mm, H - 14 * mm, "Confidential research file")
        c.setStrokeColor(RULE)
        c.setLineWidth(0.6)
        c.line(24 * mm, H - 16.5 * mm, W - 20 * mm, H - 16.5 * mm)
        c.setFillColor(INK3)
        c.setFont(F["sans"], 7.6)
        c.drawString(24 * mm, 12 * mm, f"Compiled {self.generated} by LeadChain from public sources only.")
        c.restoreState()

    # -------------------------------------------------- building blocks
    def h1(self, title: str, sub: str = "") -> list:
        self.section += 1
        out = [CondPageBreak(110 * mm),
               Paragraph(f'<font color="#7A6236">{self.section}</font>&nbsp;&nbsp;{t(title)}', self.S["h1"])]
        if sub:
            out.append(Paragraph(sub, self.S["h1sub"]))
        else:
            out.append(Spacer(1, 8))
        return out

    def h2(self, title: str) -> Paragraph:
        return Paragraph(t(title), self.S["h2"])

    def empty(self, text: str) -> Paragraph:
        return Paragraph(t(text), self.S["empty"])

    def badge(self, tier: str) -> Pill:
        return Pill(tier)

    def status_cell(self, status: str) -> Paragraph:
        col = STATUS.get(status, INK2).hexval()[2:]
        return Paragraph(f'<font color="#{col}"><b>{t(STATUS_LABEL.get(status, status))}</b></font>', self.S["cell"])

    def table(self, rows: list[list], widths: list[float], tier_col: int | None = None, head: bool = True,
              zebra: bool = True, valign: str = "TOP") -> Table:
        W = sum(widths)
        widths = [w * self._fw / W for w in widths]
        data = []
        for r, row in enumerate(rows):
            cells = []
            for c, v in enumerate(row):
                if isinstance(v, (Flowable, list)):
                    cells.append(v)
                elif head and r == 0:
                    cells.append(Paragraph(t(v), self.S["head"]))
                elif tier_col is not None and c == tier_col:
                    cells.append(self.badge(v))
                else:
                    cells.append(para(str(v), self.S["cell"]))
            data.append(cells)
        tb = Table(data, colWidths=widths, repeatRows=1 if head else 0)
        st = [("VALIGN", (0, 0), (-1, -1), valign), ("LEFTPADDING", (0, 0), (-1, -1), 4),
              ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 3.5),
              ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
        if head:
            st += [("LINEBELOW", (0, 0), (-1, 0), 0.8, INK), ("BOTTOMPADDING", (0, 0), (-1, 0), 5)]
        start = 1 if head else 0
        for r in range(start, len(rows)):
            if zebra and (r - start) % 2 == 1:
                st.append(("BACKGROUND", (0, r), (-1, r), ZEBRA))
        st.append(("LINEBELOW", (0, len(rows) - 1), (-1, len(rows) - 1), 0.6, RULE))
        tb.setStyle(TableStyle(st))
        return tb

    def kv_table(self, pairs: list[tuple[str, str]]) -> Table:
        data = [[Paragraph(t(k), self.S["key"]), para(v, self.S["val"])]
                for k, v in pairs]
        tb = Table(data, colWidths=[38 * mm, self._fw - 38 * mm])
        tb.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                                ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE)]))
        return tb

    def callout(self, text: str, color=INK) -> Table:
        tb = Table([[Paragraph(text, self.S["callout"])]], colWidths=[self._fw])
        tb.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 3.5, color), ("LEFTPADDING", (0, 0), (-1, -1), 12),
                                ("BACKGROUND", (0, 0), (-1, -1), ZEBRA), ("TOPPADDING", (0, 0), (-1, -1), 9),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 10)]))
        return tb

    def quote(self, text: str, cite: str) -> Table:
        tb = Table([[[Paragraph(f"“{t(text)}”", self.S["quote"]), Spacer(1, 3), Paragraph(cite, self.S["small"])]]],
                   colWidths=[self._fw])
        tb.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 1.6, KRAFT_BACK), ("LEFTPADDING", (0, 0), (-1, -1), 12),
                                ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
        return tb

    def cite(self, l) -> str:
        url = l.source_url
        dom = registered_domain(url) if url else "no source"
        return f"{t(l.source_tier)} · {link(url, dom) if url else t(dom)} · lead {t(l.lead_id)}"

    def status_bar(self) -> Drawing:
        order = ["verified", "open", "expanding", "needs-public-confirm", "namesake?", "not-subject", "dead"]
        total = max(1, len(self.leads))
        d = Drawing(self._fw, 40)
        x = 0
        for s in order:
            n = len(self.by_status[s])
            if not n:
                continue
            w = self._fw * n / total
            d.add(Rect(x, 22, max(w - 1.5, 0.5), 12, fillColor=STATUS[s], strokeColor=None))
            x += w
        x = 0
        for s in order:
            n = len(self.by_status[s])
            if not n:
                continue
            d.add(Rect(x, 4.5, 7, 7, fillColor=STATUS[s], strokeColor=None))
            label = f"{STATUS_LABEL[s]} {n}"
            d.add(String(x + 10, 5, label, fontName=F["sans"], fontSize=8, fillColor=INK2))
            x += 10 + pdfmetrics.stringWidth(label, F["sans"], 8) + 14
        return d

    # -------------------------------------------------- sections
    def contents(self) -> list:
        toc = TableOfContents()
        toc.levelStyles = [self.S["toc0"]]
        toc.dotsMinLevel = 0
        out = [Paragraph("Contents", ParagraphStyle("ct", parent=self.S["h1"])), Spacer(1, 6), toc, Spacer(1, 18),
               self.h2("How to read this file")]
        rows = [["Tier", "Meaning", "Counts toward verification"]]
        for k in ("T1", "T2", "T3", "T4"):
            rows.append([k, TIER_LABEL[k], {"T1": "Yes, on its own", "T2": "Yes, on its own",
                                            "T3": "Only with a second independent source",
                                            "T4": "Never; must be confirmed publicly"}[k]])
        out.append(self.table(rows, [10, 45, 45], tier_col=0))
        out.append(Spacer(1, 8))
        rows = [["Status", "Meaning"]]
        for s, mtxt in (("verified", "Backed by a T1 or T2 source, or two independent T3 sources."),
                        ("open", "Found but not yet confirmed. Do not rely on it."),
                        ("expanding", "Being followed up."),
                        ("needs-public-confirm", "Forum, aggregator or dark-web item. Confirm with a public source first."),
                        ("namesake?", "Same name, but fewer than two strong anchors (exact date of birth, exact "
                                      "age, the case's jurisdiction, case number, facility, sentence) agree. "
                                      "A possible namesake; never counted."),
                        ("not-subject", "Same name, but a hard contradiction (another date of birth or state, "
                                        "federal vs state custody, released vs life sentence) shows a different "
                                        "person. Kept with the reason; never counted."),
                        ("dead", "Checked and ruled out (for example a contradicting date of birth).")):
            rows.append([self.status_cell(s), mtxt])
        out.append(self.table(rows, [28, 72]))
        out.append(Spacer(1, 8))
        out.append(Paragraph("Lead IDs (L0001, L0002, …) match leads.csv and graph.html. Every link in this file "
                             "can be clicked. Saved copies of each page are in the case folder under raw/.",
                             self.S["small"]))
        out.append(PageBreak())
        return out

    def summary(self) -> list:
        c, s = self.case, self.subj
        verified = self.by_status["verified"]
        out = self.h1("Subject and summary")
        kind = PROFILE_LABEL[c.profile].lower()
        n_open = len(self.by_status['open']) + len(self.by_status['expanding'])
        n_conf = len(self.by_status['needs-public-confirm'])
        lede = (f"{t(s['name'])} is the subject of this {t(kind)} file. LeadChain recorded "
                f"{plural(len(self.leads), 'lead')} from {plural(len(self.sources), 'saved source')}. "
                f"Verified: {len(verified)}. Still open: {n_open}. Waiting on public confirmation: {n_conf}. "
                f"Possible namesakes set aside: {len(self.by_status['namesake?'])}. "
                f"Namesakes rejected as not the subject: {len(self.by_status['not-subject'])}.")
        out.append(Paragraph(lede, self.S["lede"]))
        if self.record:
            col = STAMP if "Convicted" in self.record["status"] else INK
            out += [self.callout(t("Record status: " + self.record["status"]), col), Spacer(1, 10)]
        country = intl.country(s.get("country") or "") or {}
        pairs = [("Name", s["name"]), ("Aliases", ", ".join(s.get("aliases") or []) or "—"),
                 ("Usernames", ", ".join(s.get("usernames") or []) or "—"),
                 # U5: what was typed is search input, never a finding; a found date of birth needs a source
                 ("Date of birth (search input, not a finding)", s.get("dob") or "—"),
                 ("Date of birth (stated by sources)", _sourced_dob(c)),
                 ("Age range (search input)", s.get("age_range") or "—"),
                 ("Location (search input, not a finding)", s.get("location") or "—"),
                 ("Country", country.get("name") or s.get("country") or "—"),
                 ("Employer", s.get("employer") or "—"), ("Role in case", s.get("role") or "unknown"),
                 ("Profile", PROFILE_LABEL[c.profile]), ("Case opened", self.m.get("created_at", "—")),
                 ("File compiled", self.generated)]
        biz = self.m.get("business") or {}
        if biz.get("name"):
            pairs.insert(8, ("Company", biz["name"]))
        if biz.get("domain"):
            pairs.insert(9, ("Company website", link("https://" + biz["domain"], biz["domain"])))
        out += [self.h2("Identifiers"), self.kv_table(pairs)]
        out += [self.h2("Leads by status"), self.status_bar()]
        tiers = Counter(r["tier"] for r in self.sources)
        rows = [["Tier", "Kind of source", "Saved sources"]] + [[k, TIER_LABEL[k], str(tiers.get(k, 0))]
                                                                for k in ("T1", "T2", "T3", "T4")]
        out += [self.h2("Sources by tier"), self.table(rows, [10, 70, 20], tier_col=0)]
        prot = self.m.get("protected") or []
        if prot:
            labels = sorted({p.get("redact_as") or p.get("role", "") for p in prot})
            out += [Spacer(1, 8), Paragraph(
                "<b>Protected people.</b> This case names people who get no footprint and whose names are redacted "
                f"in saved pages: {t(', '.join(labels))}. Only what T1 and T2 coverage reports about them is kept.",
                self.S["body"])]
        facts = [l for l in verified if is_fact(l) and _strong(c, l)]
        facts.sort(key=lambda x: (_date_of(x) or datetime.max, x.lead_id))
        out.append(self.h2("Key findings"))
        if facts:
            for l in facts[:10]:
                d = _date_of(l)
                pre = f"<b>{d:%d %b %Y}.</b> " if d else ""
                out.append(Paragraph(f"{pre}{t(l.summary)}", self.S["body"]))
                out.append(Paragraph(self.cite(l), self.S["small"]))
                out.append(Spacer(1, 5))
        else:
            out.append(self.empty("No verified court, government or news facts yet."))
        return out

    def record_section(self) -> list:
        import crimerecord
        dg = self.record
        out = self.h1("Criminal record",
                      t("Record facts come from court, government and established news sources only. A source counts "
                        "only if it names the subject in full and agrees on at least one more identifier (date of "
                        "birth, age at the source's date, location or case number). Juvenile records are excluded. Anyone not convicted is presumed innocent."))
        col = STAMP if "Convicted" in dg["status"] else INK
        out += [self.callout(t(dg["status"]), col), Spacer(1, 6)]
        ids = dg["ids"]
        used = [k for k, v in (("date of birth or age", ids.get("born") or ids.get("birth_year") or ids.get("age_range")),
                               ("location", ids.get("loc")), ("case number", ids.get("case_numbers"))) if v]
        out.append(Paragraph(f"Identifiers used to rule out namesakes: {t(', '.join(used) or 'none supplied')}.",
                             self.S["small"]))
        out.append(self.h2("Record events"))
        if dg["merged"]:
            rows = [["When", "Event", "What", "Where", "Sources"]]
            for (ev, _, _), m in dg["merged"].items():
                kv = m["kv"]
                srcs = "<br/>".join(f"{t(l.source_tier)} {link(l.source_url, registered_domain(l.source_url))}"
                                    for l in m["leads"][:4])
                rows.append([kv.get("when") or "not stated", crimerecord.EVENT_LABEL.get(ev, ev),
                             kv.get("what") or "—", kv.get("where") or "—", srcs])
            out.append(self.table(rows, [14, 13, 33, 20, 20]))
            out.append(self.h2("Why and how, in the sources' words"))
            for (ev, _, _), m in dg["merged"].items():
                for l in m["leads"][:2]:
                    out.append(KeepTogether(self.quote(l.summary, f"{t(crimerecord.EVENT_LABEL.get(ev, ev))} · "
                                                                  + self.cite(l))))
        else:
            out.append(self.empty("No matched, verified record events in the sources searched."))
        out += self.photo_grid([x for x in self.photos() if x[0].found_by == "record:photo"], "Photos")
        agg = [l for l in self.leads if l.found_by == "record:aggregator"]
        out.append(self.h2("Mugshot aggregator listings (T4)"))
        if agg:
            out.append(Paragraph("Aggregators copy booking photos and charges from jails and keep them up whatever the "
                                 "outcome. These listings are unconfirmed: never publish them, and confirm each with the "
                                 "booking agency or the court record first.", self.S["small"]))
            rows = [["Lead", "Listing", "Confirm with"]]
            for a in agg:
                steps = "<br/>".join(t(ch.summary) for ch in self.case.children(a.lead_id)
                                     if ch.found_by == "record:confirm") or "—"
                rows.append([a.lead_id, f"{t(a.summary)}<br/>{link(a.source_url, registered_domain(a.source_url))}",
                             steps])
            out.append(self.table(rows, [10, 55, 35]))
        else:
            out.append(self.empty("None found."))
        if dg["pending"]:
            out.append(self.h2("Matched to the subject, not yet verified"))
            rows = [["Event", "What the source says", "Tier", "Status"]]
            for l, kv in dg["pending"]:
                rows.append([crimerecord.EVENT_LABEL.get(kv.get("event"), kv.get("event") or "—"),
                             f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url))}",
                             l.source_tier, self.status_cell(l.status)])
            out.append(self.table(rows, [14, 62, 8, 16], tier_col=2))
        if dg.get("possible"):
            out.append(self.h2("Possible or future events (not facts)"))
            out.append(Paragraph("The source says the event could happen or was scheduled, or the page was published "
                                 "before the guilty plea. Never counted as a record event.", self.S["small"]))
            rows = [["Label", "What the source says", "Tier", "Status"]]
            for l, kv in dg["possible"]:
                rows.append([t(crimerecord.event_label(kv)),
                             f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url))}",
                             l.source_tier, self.status_cell(l.status)])
            out.append(self.table(rows, [18, 58, 8, 16], tier_col=2))
        out.append(self.h2("Possible namesakes (not this person)"))
        others = [l for l in self.leads if l.status == "namesake?" and l.found_by != "record:event"]
        if dg["namesakes"] or others:
            out.append(Paragraph("These sources use the subject's name but agree on nothing else (no date of birth, "
                                 "age at the time, location or case number). They are not counted anywhere in this "
                                 "file.", self.S["small"]))
            rows = [["Event", "What the source says", "Tier", "Why set aside"]]
            for l, kv in dg["namesakes"]:
                rows.append([crimerecord.EVENT_LABEL.get(kv.get("event"), kv.get("event") or "—"),
                             f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url))}",
                             l.source_tier, t(_why(l))])
            for l in others:
                rows.append([t(l.type), f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url))}",
                             l.source_tier, t(_why(l))])
            out.append(self.table(rows, [13, 55, 7, 25], tier_col=2))
        else:
            out.append(self.empty("None."))
        return out

    def photo_grid(self, items: list, title: str) -> list:
        out = [self.h2(title)]
        if not items:
            return out + [self.empty("No photos were saved for this case.")]
        out.append(Paragraph("Photos are shown for research only. The rights note under each one says whether it may "
                             "be published. Faces were never used to identify anyone.", self.S["small"]))
        out.append(Spacer(1, 4))
        cols, gap = 3, 6 * mm
        cw = (self._fw - gap * (cols - 1)) / cols
        cells = []
        for l, kv, p in items:
            dnp = is_aggregator(l.source_url) or "DO NOT PUBLISH" in kv.get("license", "") or \
                kv.get("license", "").startswith("Unknown")
            box = PhotoBox(p, cw, cw * 1.2, band="DO NOT PUBLISH" if dnp else "")
            cap = (f"<b>{t(l.lead_id)}</b> · {link(l.source_url, registered_domain(l.source_url))}"
                   f" · identity {t(kv.get('identity', 'unconfirmed'))}<br/>{t(kv.get('license', 'Rights unknown: do not publish.'))}")
            cells.append([box, Spacer(1, 3), Paragraph(cap, self.S["small"])])
        rows = [cells[i:i + cols] + [""] * (cols - len(cells[i:i + cols])) for i in range(0, len(cells), cols)]
        widths = []
        for i in range(cols):
            widths += [cw] + ([gap] if i < cols - 1 else [])
        data = []
        for r in rows:
            row = []
            for i, cell in enumerate(r):
                row.append(cell)
                if i < cols - 1:
                    row.append("")
            data.append(row)
        tb = Table(data, colWidths=widths)
        tb.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 12)]))
        out.append(tb)
        return out

    def facts_section(self) -> list:
        c = self.case
        verified = self.by_status["verified"]
        facts = [l for l in verified if is_fact(l)]
        strong = [l for l in facts if _strong(c, l)]
        out = self.h1("Verified facts and timeline",
                      t("Channel-safe facts have a court, government or established-news source. Other verified facts "
                        "rest on two independent open sources: cite them with care."))
        out.append(self.h2("Timeline"))
        dated = sorted([(d, l) for l in facts if (d := _date_of(l))], key=lambda x: x[0])
        if dated:
            rows = [["Date", "Fact", "Tier", "Source"]]
            for d, l in dated:
                rows.append([f"{d:%Y-%m-%d}", l.summary, l.source_tier,
                             f"{link(l.source_url, registered_domain(l.source_url))}<br/>lead {t(l.lead_id)}"])
            out.append(self.table(rows, [13, 57, 7, 23], tier_col=2))
        else:
            out.append(self.empty("No dated verified facts yet."))
        out.append(self.h2("Channel-safe facts (T1 and T2 sources)"))
        if strong:
            rows = [["Fact", "Tier", "Source"]]
            for l in sorted(strong, key=lambda x: (_date_of(x) or datetime.max, x.lead_id)):
                rows.append([l.summary, l.source_tier, f"{link(l.source_url, registered_domain(l.source_url))}<br/>"
                                                       f"lead {t(l.lead_id)}"])
            out.append(self.table(rows, [70, 7, 23], tier_col=1))
        else:
            out.append(self.empty("No verified T1 or T2 facts yet."))
        rest = [l for l in facts if l not in strong]
        if rest:
            out.append(self.h2("Verified by two independent open sources"))
            rows = [["Fact", "Tier", "Sources"]]
            for l in rest:
                srcs = "<br/>".join(link(e.url, registered_domain(e.url)) for e in c.evidence_for(l.lead_id)
                                    if e.raw_sha256)
                rows.append([l.summary, l.source_tier, srcs or "—"])
            out.append(self.table(rows, [70, 7, 23], tier_col=1))
        docs = [l for l in self.leads if l.type == "document" and l.found_by != "records:links"
                and not l.summary.lower().startswith("check by hand")]
        out.append(self.h2("Documents and articles"))
        if docs:
            rows = [["Lead", "Document", "Tier", "Status"]]
            for l in docs:
                rows.append([l.lead_id, f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url))}",
                             l.source_tier, self.status_cell(l.status)])
            out.append(self.table(rows, [9, 62, 7, 22], tier_col=2))
        else:
            out.append(self.empty("No documents yet."))
        return out

    def footprint_section(self) -> list:
        from guardrails import GuardrailError, check_footprint_allowed
        out = self.h1("Digital footprint",
                      t("Public accounts and posts. An account is verified only with a second signal, such as a "
                        "cross-link from another verified profile or a Wikidata identifier. Username matches alone stay "
                        "open."))
        try:
            check_footprint_allowed(self.case.meta, self.subj["name"])
            allowed = True
        except GuardrailError as e:
            allowed = False
            out.append(self.callout(t(f"No footprint was collected: {e}"), INK))
            out.append(Spacer(1, 6))
        except Exception:
            allowed = True
        acc = [l for l in self.leads if l.type == "account"]
        out.append(self.h2("Accounts"))
        if acc:
            rows = [["Lead", "Account", "Found by", "Tier", "Status"]]
            order = {"verified": 0, "open": 1, "expanding": 1, "needs-public-confirm": 2, "namesake?": 3,
                     "not-subject": 4, "dead": 5}
            for l in sorted(acc, key=lambda x: (order.get(x.status, 9), x.lead_id)):
                rows.append([l.lead_id, f"{t(l.summary)}<br/>{link(l.source_url)}", l.found_by, l.source_tier,
                             self.status_cell(l.status)])
            out.append(self.table(rows, [9, 52, 14, 7, 18], tier_col=3))
        elif allowed:
            out.append(self.empty("No accounts found yet. Run ./lc footprint CASE."))
        posts = [l for l in self.leads if l.type == "post"]
        out.append(self.h2("Posts"))
        if posts:
            rows = [["Lead", "Post", "Tier", "Status"]]
            for l in posts:
                rows.append([l.lead_id, f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url))}",
                             l.source_tier, self.status_cell(l.status)])
            out.append(self.table(rows, [9, 64, 7, 20], tier_col=2))
        else:
            out.append(self.empty("No posts saved."))
        ment = [l for l in self.leads if l.type == "mention" and not l.found_by.startswith("record")]
        if ment:
            out.append(self.h2("Mentions"))
            rows = [["Lead", "Mention", "Tier", "Status"]]
            for l in ment:
                rows.append([l.lead_id, f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url))}",
                             l.source_tier, self.status_cell(l.status)])
            out.append(self.table(rows, [9, 64, 7, 20], tier_col=2))
        return out

    def people_section(self) -> list:
        ppl = [l for l in self.leads if l.type in ("person", "company", "place") and l.parents]
        out = self.h1("People, organisations and places")
        if ppl:
            rows = [["Lead", "Type", "Summary", "Tier", "Status"]]
            for l in ppl:
                rows.append([l.lead_id, l.type, f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url)) if l.source_url else ''}",
                             l.source_tier, self.status_cell(l.status)])
            out.append(self.table(rows, [9, 11, 53, 7, 20], tier_col=3))
        else:
            out.append(self.empty("No related people, organisations or places recorded."))
        if self.m.get("people"):
            out.append(self.h2("People added to the case"))
            rows = [["Name", "Role"]] + [[p.get("redact_as") if p.get("role") in ("victim", "relative", "witness",
                                                                                     "minor", "child", "private")
                                          and p.get("redact_as") else p.get("name", ""), p.get("role", "")]
                                         for p in self.m["people"]]
            out.append(self.table(rows, [60, 40]))
        return out

    def media_section(self) -> list:
        media = [l for l in self.leads if l.type == "media"]
        out = self.h1("Media and licences")
        others = [x for x in self.photos() if x[0].found_by != "record:photo"]
        if others:
            out += self.photo_grid(others, "Images")
        if media:
            out.append(self.h2("All media items"))
            rows = [["Lead", "Item", "Licence", "Status"]]
            for l in media:
                kv = kv_notes(l.notes)
                lic = kv.get("license") or "Unknown: do not publish."
                rows.append([l.lead_id, f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url))}",
                             lic, self.status_cell(l.status)])
            out.append(self.table(rows, [9, 41, 34, 16]))
        else:
            out.append(self.empty("No media items."))
        return out

    def evidence_section(self) -> list:
        """lc evidence: the primary-evidence catalog (identity-matched items by kind; links unless downloaded)."""
        if not (self.case.dir / "evidence_items.csv").exists():
            return []
        from evidence.core import KIND_LABEL
        from evidence.guard import may_fetch
        from evidence.model import KINDS, MONETIZATION, Catalog
        items = sorted(Catalog(self.case).items.values(), key=lambda i: i.item_id)
        matched = [i for i in items if i.identity_status == "matched"]
        out = self.h1("Primary evidence", t("Court filings, agency releases, booking records and official video "
                                            "found in lawful public sources (lc evidence). " + MONETIZATION +
                                            " Copyrighted third-party video is a link only."))
        if not matched:
            out.append(self.empty("No identity-matched evidence items. See EVIDENCE.md for what was searched."))
        for k in KINDS:
            group = [i for i in matched if i.kind == k]
            if not group:
                continue
            out.append(self.h2(KIND_LABEL.get(k, k)))
            rows = [["Item", "Title and source", "Record status / licence", "Copy"]]
            for i in group:
                ok, why = may_fetch(i)
                copy = (f"downloaded<br/>{t(i.sha256[:16])}" if i.fetched else
                        ("can be downloaded" if ok else "link only"))
                rows.append([i.item_id, f"{t(i.title)}<br/>{link(i.url, registered_domain(i.url))} · {t(i.source_name)}",
                             f"{t(i.public_record_status)}<br/>{t(i.licence)}", copy])
            out.append(self.table(rows, [9, 55, 22, 14]))
        others = [i for i in items if i.identity_status != "matched"]
        if others:
            out.append(self.h2("Not this person, or not confirmed"))
            rows = [["Item", "Source", "Identity"]]
            for i in others:
                rows.append([i.item_id, registered_domain(i.url), t(f"{i.identity_status}: {i.identity_anchors}")])
            out.append(self.table(rows, [10, 30, 60]))
        return out

    def chains_section(self) -> list:
        out = self.h1("Lead chains", t("Each verified lead traced back to the case root, so every fact shows how it "
                                       "was found."))
        ver = [l for l in self.by_status["verified"] if l.type not in ("claim",) or is_fact(l)]
        if not ver:
            return out + [self.empty("No verified leads yet.")]
        rows = [["Chain", "Verified lead"]]
        for l in ver[:300]:
            chain = _chain(self.case, l)
            path = " › ".join(f"{c.lead_id} {c.type}" for c in chain)
            rows.append([path, l.summary])
        out.append(self.table(rows, [38, 62]))
        return out

    def status_section(self, status: str, title: str, sub: str) -> list:
        items = [l for l in self.by_status[status] + (self.by_status["expanding"] if status == "open" else [])
                 if l.parents]
        out = self.h1(title, t(sub))
        if not items:
            return out + [self.empty("None.")]
        ruled = status in ("dead", "not-subject")
        rows = [["Lead", "Type", "Summary", "Tier", "Why ruled out" if ruled else "Confidence"]]
        items = sorted(items, key=lambda x: (-float(x.confidence), x.lead_id)) if status == "open" else items
        for l in items:
            last = (f"{float(l.confidence):.2f}" if not ruled else
                    (rejection_reason(l.notes) if status == "not-subject" else "") or l.notes.split("|")[-1].strip()[:160] or "—")
            rows.append([l.lead_id, l.type, f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url)) if l.source_url else ''}",
                         l.source_tier, last])
        out.append(self.table(rows, [9, 10, 56, 7, 18], tier_col=3))
        return out

    def by_hand_section(self) -> list:
        links = [l for l in self.leads if l.found_by == "records:links" or l.summary.lower().startswith("check by hand")]
        out = self.h1("Check by hand",
                      t("Official portals whose terms do not allow automated searching. Open each link and search "
                        "the subject's name yourself."))
        if not links:
            return out + [self.empty("None.")]
        rows = [["Portal", "Link"]]
        for l in links:
            rows.append([l.summary.replace("Check by hand: ", ""), link(l.source_url)])
        out.append(self.table(rows, [45, 55]))
        return out

    def sources_section(self) -> list:
        out = [PageBreak()] + self.h1("Appendix A: saved sources",
                                      t("Every page LeadChain fetched and kept for this case. The SHA-256 is of the "
                                        "original page; the saved copy in raw/ has personal details redacted."))
        if not self.sources:
            return out + [self.empty("No sources saved yet.")]
        rows = [["#", "Tier", "Source and saved copy", "SHA-256", "Fetched", "Leads"]]
        for i, r in enumerate(self.sources, 1):
            rows.append([str(i), r["tier"], f"{link(r['url'])}<br/>"
                                            f'<font color="#8A95A3">{t(r["raw"] or "—")} · {t(", ".join(sorted(r["kinds"])))}</font>',
                         Paragraph(t(r["sha"]), self.S["mono"]), r["fetched"].replace("T", " ")[:16],
                         ", ".join(r["leads"][:12]) + (" …" if len(r["leads"]) > 12 else "")])
        out.append(self.table(rows, [4, 6, 43, 21, 12, 14], tier_col=1))
        return out

    def requests_section(self) -> list:
        out = self.h1("Appendix B: request log", t("Every request is logged in raw/requests.log, including the ones "
                                                    "refused by robots.txt or the guardrails."))
        log = self.case.raw_dir / "requests.log"
        if not log.exists():
            return out + [self.empty("No requests logged.")]
        lines = [x.split("\t") for x in log.read_text(errors="replace").splitlines()[1:] if x.strip()]
        lines = [x for x in lines if len(x) >= 6]
        if not lines:
            return out + [self.empty("No requests logged.")]
        statuses = Counter(x[2] for x in lines)
        hosts = Counter((re.match(r"https?://([^/]+)", x[5]) or [None, "?"])[1] for x in lines)
        pairs = [("Requests", str(len(lines))), ("Hosts", str(len(hosts))),
                 ("First request", lines[0][0]), ("Last request", lines[-1][0])]
        out.append(self.kv_table(pairs))
        out.append(self.h2("Outcomes"))
        rows = [["Status", "Requests"]] + [[k, str(v)] for k, v in statuses.most_common()]
        out.append(self.table(rows, [70, 30]))
        out.append(self.h2("Busiest hosts"))
        rows = [["Host", "Requests"]] + [[k, str(v)] for k, v in hosts.most_common(25)]
        out.append(self.table(rows, [70, 30]))
        return out

    def register_section(self) -> list:
        out = [PageBreak()] + self.h1("Appendix C: full lead register",
                                      t("Every lead in leads.csv, in order. Parents show where each lead came from."))
        rows = [["Lead", "Parents", "Type", "Summary", "Tier", "Status", "Conf."]]
        for l in self.leads:
            rows.append([l.lead_id, ", ".join(l.parents) or "root", l.type,
                         f"{t(l.summary)}<br/>{link(l.source_url, registered_domain(l.source_url)) if l.source_url else ''}",
                         l.source_tier, self.status_cell(l.status), f"{float(l.confidence):.2f}"])
        out.append(self.table(rows, [8, 9, 11, 45, 6, 13, 8], tier_col=4))
        return out

    def method_section(self) -> list:
        out = self.h1("Method, rules and limits")
        paras = [
            "<b>Public data only.</b> No logins, nothing behind a login, no paid people-search or data-broker sites, no "
            "breach or leaked data, and no tools that touch password-reset or account-recovery pages.",
            "<b>Polite collection.</b> Every source is rate-limited and robots.txt is respected. If a site's robots.txt "
            "cannot be read, the site is skipped.",
            "<b>Redaction.</b> Home addresses, personal phone numbers, personal emails and GPS coordinates are removed "
            "from saved pages in many national formats. Victims, their relatives, witnesses and minors get no "
            "footprint and their names are redacted; only what T1 and T2 coverage reports is kept.",
            "<b>Verification.</b> A lead is verified only with a T1 (court or government) or T2 (established news) "
            "source, or two independent T3 sources. T4 items (forums, mugshot aggregators, dark web) always need "
            "public confirmation.",
            "<b>Identity.</b> A source found by searching for the name counts only if it names the subject in full "
            "and agrees on a date of birth, an age at the source's date, a location or a case number. Name-only "
            "sources are listed as possible namesakes and never counted, whatever their tier.",
            "<b>Photos.</b> Photos are kept with their source page and a rights note. Faces are never used to "
            "identify anyone; no face-search services are used.",
            "<b>Limits.</b> Automated search misses records that are offline, sealed, expunged or behind court "
            "portals that forbid automation (see Check by hand). A missing record does not prove there is none. "
            "Namesakes are common: rely only on events marked as matched. Right-to-left scripts may not display "
            "correctly in this PDF.",
        ]
        out += [Paragraph(p, self.S["body"]) for p in paras]
        import discover
        gone = discover.unavailable_note(self.case)
        out.append(self.h2("Sources unavailable during this run"))
        if gone:
            out.append(Paragraph("These sources kept refusing (rate limits or bot challenges) after LeadChain backed "
                                 "off. Their results are missing from this file; run the search again later.",
                                 self.S["small"]))
            out += [Paragraph(t(g), self.S["body"]) for g in gone]
        else:
            out.append(self.empty("None: every source answered."))
        out.append(Spacer(1, 10))
        out.append(Paragraph(f"Case folder: {t(str(self.case.dir))}", self.S["small"]))
        return out

    # -------------------------------------------------- build
    def story(self) -> list:
        st = [Spacer(1, 1), NextPageTemplate("body"), PageBreak()]
        st += self.contents()
        st += self.summary()
        if self.record:
            st += self.record_section()
        st += self.facts_section()
        st += self.footprint_section()
        st += self.people_section()
        st += self.media_section()
        st += self.evidence_section()
        st += self.chains_section()
        st += self.status_section("open", "Open leads", "Found but not confirmed. Highest confidence first.")
        st += self.status_section("needs-public-confirm", "Needs public confirmation",
                                  "Forum, aggregator and dark-web items. Never publish these until a T1 or T2 source "
                                  "confirms them.")
        if not self.record:
            st += self.status_section("namesake?", "Possible namesakes (not this person)",
                                      "Same name, but no date of birth, age, location or case number agrees. "
                                      "Never counted.")
        st += self.status_section("not-subject", "Namesakes – not the subject",
                                  "Same name, but a hard contradiction shows a different person. Kept with the "
                                  "reason; never counted.")
        st += self.status_section("dead", "Dead ends", "Checked and ruled out.")
        st += self.by_hand_section()
        st += self.method_section()
        st += self.sources_section()
        st += self.requests_section()
        st += self.register_section()
        return st

    def write(self, path: Path | None = None) -> Path:
        path = Path(path or self.case.dir / "dossier.pdf")
        if path.exists():
            from store import backup
            backup(path)
        global _REDACT
        doc = _Doc(path, self)
        self._fw = doc.width - 12  # frame padding
        _REDACT = self.case.redact_output
        LAST_TEXT.clear()
        global LAST_CASE
        LAST_CASE = str(self.case.dir)
        try:
            doc.multiBuild(self.story(), canvasmaker=_NumberedCanvas)
        finally:
            _REDACT = None
        return path


def _why(lead) -> str:
    m = re.search(r"identity[= ](?:namesake\?|mismatch|unconfirmed)\s*\(([^)]*)\)", lead.notes or "")
    return m.group(1) if m else "name only"


def write(case, path: Path | None = None) -> Path:
    case.recompute_statuses()
    return Dossier(case).write(path)
