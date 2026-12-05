"""Image provenance for a supplied photo: EXIF, hashes, reverse-search links.

Provenance only: where else does THIS image appear. There is no face
detection or face recognition here, and face-search services (PimEyes,
FaceCheck, Clearview and similar) are blocked in guardrails.py.
GPS coordinates found in EXIF are never stored (only "GPS present").
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import urllib.parse
from pathlib import Path

from guardrails import GuardrailError, check_path

try:
    from PIL import ExifTags, Image
except ImportError:  # Pillow lives in the venv
    Image = None

REVERSE_SEARCH = {
    "TinEye": "https://tineye.com/search?url={u}",
    "Bing Visual Search": "https://www.bing.com/images/search?view=detailv2&iss=sbi&q=imgurl:{u}",
    "Google Lens": "https://lens.google.com/uploadbyurl?url={u}",
    "Yandex (images, not faces)": "https://yandex.com/images/search?rpt=imageview&url={u}",
}
UPLOAD_PAGES = {
    "TinEye": "https://tineye.com/",
    "Bing Visual Search": "https://www.bing.com/visualsearch",
    "Google Lens": "https://lens.google.com/",
}
SENSITIVE_EXIF = {"GPSInfo", "GPSLatitude", "GPSLongitude", "BodySerialNumber", "CameraOwnerName",
                  "SerialNumber", "LensSerialNumber", "ImageUniqueID", "OwnerName", "Artist", "HostComputer"}


def _need_pillow():
    if Image is None:
        raise RuntimeError("Pillow is required: .venv/bin/pip install Pillow (run via ./lc)")


def _gray(img, w, h):
    small = img.convert("L").resize((w, h), Image.LANCZOS)
    getter = getattr(small, "get_flattened_data", None) or small.getdata
    return list(getter())


def ahash(img) -> str:
    px = _gray(img, 8, 8)
    avg = sum(px) / 64
    return _bits_to_hex([p > avg for p in px])


def dhash(img) -> str:
    px = _gray(img, 9, 8)
    bits = [px[r * 9 + c] > px[r * 9 + c + 1] for r in range(8) for c in range(8)]
    return _bits_to_hex(bits)


def phash(img) -> str:
    n = 32
    px = _gray(img, n, n)
    m = [px[i * n:(i + 1) * n] for i in range(n)]
    cos = [[math.cos((2 * x + 1) * u * math.pi / (2 * n)) for x in range(n)] for u in range(8)]
    dct = [[sum(m[y][x] * cos[u][x] * cos[v][y] for y in range(n) for x in range(n)) for u in range(8)]
           for v in range(8)]
    flat = [dct[v][u] for v in range(8) for u in range(8)][1:]
    med = sorted(flat)[len(flat) // 2]
    return _bits_to_hex([True] + [c > med for c in flat])


def _bits_to_hex(bits) -> str:
    v = 0
    for b in bits:
        v = (v << 1) | int(b)
    return f"{v:016x}"


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def hashes_from_bytes(data: bytes) -> dict:
    _need_pillow()
    img = Image.open(io.BytesIO(data))
    return {"sha256": hashlib.sha256(data).hexdigest(), "ahash": ahash(img), "dhash": dhash(img),
            "phash": phash(img), "size": list(img.size), "format": img.format}


def exif_of(img) -> dict:
    out, gps = {}, False
    raw = img.getexif() if hasattr(img, "getexif") else {}
    for k, v in (raw or {}).items():
        name = ExifTags.TAGS.get(k, str(k))
        if name in SENSITIVE_EXIF:
            gps = gps or name.startswith("GPS")
            out[name] = "[present, not stored]"
            continue
        if isinstance(v, bytes):
            v = f"<{len(v)} bytes>"
        out[name] = str(v)[:200]
    try:
        if raw and raw.get_ifd(0x8825):
            gps = True
            out["GPSInfo"] = "[present, not stored]"
    except Exception:
        pass
    out["_gps_present"] = gps
    return out


def analyse(photo: str | None = None, url: str | None = None, data: bytes | None = None) -> dict:
    """Analyse a local photo (path) and/or a public image URL."""
    if not (photo or url or data):
        raise ValueError("give a photo path, an image URL or bytes")
    result = {"source": photo or url, "no_face_recognition": True}
    if photo:
        p = check_path(photo)
        data = p.read_bytes()
    if data:
        _need_pillow()
        img = Image.open(io.BytesIO(data))
        result.update(hashes_from_bytes(data))
        result["exif"] = exif_of(img)
    if url:
        u = urllib.parse.quote(url, safe="")
        result["reverse_search"] = {k: v.format(u=u) for k, v in REVERSE_SEARCH.items()}
    else:
        result["reverse_search"] = {k: v + "  (upload the file manually)" for k, v in UPLOAD_PAGES.items()}
    return result


def add_to_case(case, photo: str | None = None, url: str | None = None, parent: str | None = None) -> list:
    """Record a provenance analysis as leads. Returns new leads."""
    for bad in ("pimeyes", "facecheck", "clearview"):
        if url and bad in url.lower():
            raise GuardrailError("face-recognition services are not used by LeadChain")
    res = analyse(photo=photo, url=url)
    parent = parent or min(case.leads)
    from store import safe_write
    name = f"photo-{res.get('sha256', hashlib.sha256((url or '').encode()).hexdigest())[:12]}.json"
    safe_write(case.raw_dir / name, json.dumps(res, indent=2))
    case.meta.setdefault("photos", []).append({"file": f"raw/{name}", "dhash": res.get("dhash", ""),
                                               "phash": res.get("phash", "")})
    leads = []
    m = case.add_lead("media", f"Supplied photo {Path(photo).name if photo else url} — sha256 "
                      f"{res.get('sha256', '')[:16]}…, dHash {res.get('dhash', '')}, pHash {res.get('phash', '')}",
                      [parent], source_url=url or "", found_by="image_provenance", confidence=0.5,
                      notes=f"EXIF: {json.dumps({k: v for k, v in res.get('exif', {}).items() if not k.startswith('_')})[:600]}"
                            f"; GPS present: {res.get('exif', {}).get('_gps_present', False)} (never stored); "
                            f"license: unknown (user-supplied)")
    leads.append(m)
    for engine, link in res["reverse_search"].items():
        leads.append(case.add_lead("document", f"Reverse-image search to run manually: {engine}",
                                   [m.lead_id], source_url=link.split("  ")[0], found_by="image_provenance",
                                   confidence=0.2, notes="provenance link (where else this exact image appears)"))
    return leads
