"""
media_sources.py - Additional Free Documentary Media Source Adapters
Provides normalized adapters for:
1. NASA Image and Video Library (images-api.nasa.gov) - Space, Earth, Science, Apollo, JWST
2. Internet Archive (archive.org) - Public-domain / CC historical footage & archival images
3. Watermark / low-resolution filtering & normalized attribution/license metadata
"""

import urllib.parse
from typing import Any, Dict, List
import requests

WATERMARK_BLOCKLIST = (
    "shutterstock",
    "gettyimages",
    "istockphoto",
    "alamy",
    "123rf",
    "dreamstime",
    "depositphotos",
    "vecteezy",
    "stockphoto",
    "watermarked",
    "preview-watermark",
)


def is_watermarked_or_junk(item: Dict[str, Any]) -> bool:
    """Rejects known watermarked stock domains or unusable tiny assets."""
    blob = " ".join(
        str(item.get(k, "") or "")
        for k in ("download", "preview", "page", "source_url", "tags", "author")
    ).lower()
    if any(w in blob for w in WATERMARK_BLOCKLIST):
        return True
    w = int(item.get("width") or 0)
    h = int(item.get("height") or 0)
    if (w > 0 and w < 420) or (h > 0 and h < 280):
        return True
    return False


def enrich_asset_metadata(item: Dict[str, Any]) -> Dict[str, Any]:
    """Ensures every asset carries normalized source_url, asset_id, attribution, and license."""
    out = dict(item)
    src = str(out.get("source", "Unknown"))
    if not out.get("source_url"):
        out["source_url"] = out.get("page") or out.get("download") or ""
    if not out.get("attribution"):
        out["attribution"] = out.get("author") or src
    if not out.get("license"):
        src_low = src.lower()
        if "pixabay" in src_low:
            out["license"] = "Pixabay Content License (Royalty-Free)"
        elif "pexels" in src_low:
            out["license"] = "Pexels Free License"
        elif "nasa" in src_low:
            out["license"] = "NASA Public Domain"
        elif "wikimedia" in src_low or "wikipedia" in src_low:
            out["license"] = "Wikimedia / Public Domain or CC"
        elif "internet archive" in src_low:
            out["license"] = "Public Domain / Open Archive"
        elif "flux" in src_low or "openai" in src_low or out.get("is_ai_generated"):
            out["license"] = "AI Generated Illustration"
        else:
            out["license"] = "Verify Source Attribution"
    return out


def search_nasa_library(
    query: str,
    media_type: str = "both",
    per_page: int = 8,
    timeout: int = 10,
) -> List[Dict[str, Any]]:
    """
    Searches the official NASA Image and Video Library (no API key required).
    Ideal for space, cosmos, black holes, Apollo, planets, Earth, and science documentaries.
    """
    clean_q = (query or "").strip()
    if not clean_q:
        return []

    nasa_type = "image,video" if media_type == "both" else ("video" if media_type == "video" else "image")
    try:
        r = requests.get(
            "https://images-api.nasa.gov/search",
            params={"q": clean_q, "media_type": nasa_type, "page_size": max(3, min(per_page, 15))},
            headers={"User-Agent": "VideoCraftStudio/1.0"},
            timeout=timeout,
        )
        if r.status_code != 200:
            return []
        items = r.json().get("collection", {}).get("items", [])
        results: List[Dict[str, Any]] = []
        for entry in items:
            data_list = entry.get("data", [])
            links = entry.get("links", [])
            if not data_list:
                continue
            meta = data_list[0]
            nasa_id = meta.get("nasa_id")
            m_kind = meta.get("media_type", "image")
            title = meta.get("title", clean_q)
            desc = (meta.get("description") or "")[:160]
            keywords = " ".join(meta.get("keywords") or [])
            preview_url = ""
            for lnk in links:
                if lnk.get("href"):
                    preview_url = lnk["href"]
                    break
            if not nasa_id or not preview_url:
                continue

            dl_url = preview_url
            if m_kind == "video":
                # Fetch asset manifest quickly to locate an MP4 stream
                try:
                    m_resp = requests.get(
                        f"https://images-api.nasa.gov/asset/{urllib.parse.quote(str(nasa_id))}",
                        timeout=6,
                    )
                    if m_resp.status_code == 200:
                        m_items = m_resp.json().get("collection", {}).get("items", [])
                        mp4s = [
                            x.get("href", "")
                            for x in m_items
                            if x.get("href", "").lower().endswith(".mp4")
                        ]
                        preferred = [u for u in mp4s if "~medium" in u or "~large" in u or "~orig" in u]
                        if preferred:
                            dl_url = preferred[0]
                        elif mp4s:
                            dl_url = mp4s[0]
                        else:
                            m_kind = "image"
                except Exception:
                    m_kind = "image"

            results.append(
                enrich_asset_metadata(
                    {
                        "id": f"nasa_{nasa_id}",
                        "source": "NASA Image & Video Library",
                        "type": "video" if m_kind == "video" else "image",
                        "tags": f"{title} {keywords} {desc}".strip()[:200],
                        "preview": preview_url,
                        "download": dl_url,
                        "fallback_download": preview_url,
                        "width": 1920,
                        "height": 1080,
                        "duration": 10 if m_kind == "video" else None,
                        "author": meta.get("center", "NASA"),
                        "attribution": f"NASA / {meta.get('center', 'Public Domain')}",
                        "license": "NASA Public Domain (No Copyright)",
                        "page": f"https://images.nasa.gov/details/{nasa_id}",
                        "source_url": f"https://images.nasa.gov/details/{nasa_id}",
                        "matched_keyword": clean_q,
                    }
                )
            )
            if len(results) >= per_page:
                break
        return results
    except Exception as e:
        print(f"NASA library query notice: {e}")
        return []


def search_internet_archive(
    query: str,
    media_type: str = "both",
    per_page: int = 6,
    timeout: int = 10,
) -> List[Dict[str, Any]]:
    """
    Searches Internet Archive (archive.org) for public-domain / open-licensed
    historical photographs, archival illustrations, and documentary footage.
    """
    clean_q = (query or "").strip()
    if not clean_q:
        return []

    mediatypes = "(mediatype:movies OR mediatype:image)" if media_type == "both" else (
        "mediatype:movies" if media_type == "video" else "mediatype:image"
    )
    safe_q = clean_q.replace('"', "")
    adv_query = f'({safe_q}) AND {mediatypes} AND (licenseurl:*publicdomain* OR licenseurl:*creativecommons* OR collection:prelinger)'

    try:
        r = requests.get(
            "https://archive.org/advancedsearch.php",
            params={
                "q": adv_query,
                "fl[]": ["identifier", "title", "mediatype", "creator", "licenseurl", "subject"],
                "rows": max(3, min(per_page, 12)),
                "page": 1,
                "output": "json",
            },
            headers={"User-Agent": "VideoCraftStudio/1.0"},
            timeout=timeout,
        )
        if r.status_code != 200:
            return []
        docs = r.json().get("response", {}).get("docs", [])
        results: List[Dict[str, Any]] = []
        for doc in docs:
            ident = doc.get("identifier")
            if not ident:
                continue
            mtype = doc.get("mediatype", "image")
            title = doc.get("title", clean_q)
            if isinstance(title, list):
                title = title[0]
            subj = doc.get("subject", "")
            if isinstance(subj, list):
                subj = " ".join(subj[:5])
            creator = doc.get("creator", "Internet Archive")
            if isinstance(creator, list):
                creator = creator[0]
            lic_url = doc.get("licenseurl", "Public Domain / Archive")

            thumb_url = f"https://archive.org/services/img/{ident}"
            dl_url = thumb_url
            res_type = "image"

            if mtype == "movies":
                try:
                    meta_r = requests.get(f"https://archive.org/metadata/{ident}/files", timeout=6)
                    if meta_r.status_code == 200:
                        files = meta_r.json().get("result", [])
                        mp4s = [
                            f.get("name", "")
                            for f in files
                            if str(f.get("name", "")).lower().endswith(".mp4")
                            and int(f.get("size", 0) or 0) < 80_000_000
                        ]
                        if mp4s:
                            dl_url = f"https://archive.org/download/{ident}/{urllib.parse.quote(mp4s[0])}"
                            res_type = "video"
                except Exception:
                    pass

            results.append(
                enrich_asset_metadata(
                    {
                        "id": f"ia_{ident}",
                        "source": "Internet Archive",
                        "type": res_type,
                        "tags": f"{title} {subj}".strip()[:180],
                        "preview": thumb_url,
                        "download": dl_url,
                        "fallback_download": thumb_url,
                        "width": 1280,
                        "height": 720,
                        "duration": 12 if res_type == "video" else None,
                        "author": str(creator),
                        "attribution": f"{creator} (via Internet Archive)",
                        "license": str(lic_url),
                        "page": f"https://archive.org/details/{ident}",
                        "source_url": f"https://archive.org/details/{ident}",
                        "matched_keyword": clean_q,
                    }
                )
            )
            if len(results) >= per_page:
                break
        return results
    except Exception as e:
        print(f"Internet Archive query notice: {e}")
        return []
