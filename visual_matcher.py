"""
visual_matcher.py - Lightweight Visual Intelligence, Deduplication & Match Scoring
Designed for Streamlit Cloud & CPU environments (zero PyTorch/OpenCLIP/OpenCV bloat):
- SHA-256 exact file duplicate detection
- Pillow dHash perceptual hashing for near-duplicate image/frame detection
- FFmpeg single-frame extraction for video clip perceptual hashing
- Multi-dimensional contextual match scoring (story relevance, subject, period, environment, framing, quality)
- Configurable threshold gating (never forces unrelated clips)
"""

import hashlib
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple
from PIL import Image

from video_engine import get_ffmpeg_path

_MODERN_ANACHRONISM_WORDS = {
    "smartphone", "iphone", "laptop", "selfie", "neon", "cyberpunk", "skyscraper",
    "highway", "traffic", "corporate", "office", "suit", "tie", "airplane", "drone",
}


def compute_sha256(file_path: Path) -> str:
    """Computes SHA-256 hash of a media file for exact duplicate detection."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_dhash_from_image(img: Image.Image, hash_size: int = 8) -> str:
    """Computes 64-bit difference hash (dHash) using Pillow."""
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = list(gray.get_flattened_data()) if hasattr(gray, "get_flattened_data") else list(gray.getdata())
    bits = 0
    for row in range(hash_size):
        row_start = row * (hash_size + 1)
        for col in range(hash_size):
            left = pixels[row_start + col]
            right = pixels[row_start + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def compute_dhash(media_path: Path, is_image: bool = True, temp_dir: Optional[Path] = None) -> Optional[str]:
    """
    Computes perceptual dHash for an image or a representative frame of a video
    using Pillow (for images) or FFmpeg frame extraction + Pillow (for videos).
    """
    p = Path(media_path)
    if not p.exists() or p.stat().st_size == 0:
        return None
    try:
        if is_image:
            with Image.open(p) as im:
                return compute_dhash_from_image(im)
        # Video: extract 1 representative frame at 0.5s (or 0s fallback)
        out_dir = temp_dir or p.parent
        frame_p = out_dir / f"_dhash_{p.stem}.jpg"
        ffmpeg = get_ffmpeg_path()
        r = subprocess.run(
            [ffmpeg, "-y", "-ss", "0.5", "-i", str(p), "-vframes", "1", "-q:v", "5", str(frame_p)],
            capture_output=True,
            timeout=10,
        )
        if not frame_p.exists() or frame_p.stat().st_size == 0:
            subprocess.run(
                [ffmpeg, "-y", "-i", str(p), "-vframes", "1", "-q:v", "5", str(frame_p)],
                capture_output=True,
                timeout=10,
            )
        if frame_p.exists() and frame_p.stat().st_size > 0:
            with Image.open(frame_p) as im:
                h = compute_dhash_from_image(im)
            try:
                frame_p.unlink(missing_ok=True)
            except Exception:
                pass
            return h
    except Exception:
        pass
    return None


def hamming_distance(hex1: str, hex2: str) -> int:
    try:
        return (int(hex1, 16) ^ int(hex2, 16)).bit_count()
    except Exception:
        return 64


def is_near_duplicate(
    dhash: Optional[str],
    seen_hashes: Set[str],
    max_hamming_distance: int = 6,
) -> bool:
    """Returns True if dhash visually matches any previously used scene frame."""
    if not dhash:
        return False
    for prev in seen_hashes:
        if hamming_distance(dhash, prev) <= max_hamming_distance:
            return True
    return False


def score_candidate_match(
    candidate: Dict[str, Any],
    scene_spec: Optional[Dict[str, Any]] = None,
    main_topic: str = "",
    orientation: str = "horizontal",
) -> Tuple[float, Dict[str, float]]:
    """
    Evaluates candidate suitability on a 0.0–1.0 scale across:
    - Story & subject overlap
    - Historical/environment context
    - Composition / orientation & resolution quality
    - Source authenticity (archival/public domain/AI vs generic stock)
    Note: Measures contextual/visual relevance only, NOT historical fact verification.
    """
    sc = scene_spec or {}
    cand_text = " ".join(
        str(candidate.get(k, "") or "")
        for k in ("tags", "matched_keyword", "author", "source")
    ).lower()

    topic_ref = f"{main_topic} {sc.get('subject', '')} {sc.get('keyword', '')}".lower()
    env_ref = f"{sc.get('environment', '')} {sc.get('historical_period', '')} {sc.get('mood', '')}".lower()

    stop = {"the", "and", "for", "with", "from", "scene", "video", "clip", "photo", "image", "documentary", "shot", "era"}
    subj_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", topic_ref) if w not in stop}
    env_tokens = {w for w in re.findall(r"[a-z0-9]{4,}", env_ref) if w not in stop}

    subj_hits = sum(1 for t in subj_tokens if t in cand_text)
    env_hits = sum(1 for t in env_tokens if t in cand_text)

    subject_score = min(1.0, subj_hits / max(1, min(3, len(subj_tokens)))) if subj_tokens else 0.5
    context_score = min(1.0, env_hits / max(1, min(3, len(env_tokens)))) if env_tokens else 0.5

    # Penalize anachronisms when scene period is ancient/historical
    period_low = str(sc.get("historical_period", "")).lower()
    anachronism_penalty = 0.0
    if any(k in period_low for k in ("ancient", "bce", "bc", "era", "historical", "medieval", "19th", "18")):
        if any(bad in cand_text for bad in _MODERN_ANACHRONISM_WORDS) and "nasa" not in cand_text:
            anachronism_penalty = 0.35

    # Resolution & orientation composition score
    w = int(candidate.get("width") or 1920)
    h = int(candidate.get("height") or 1080)
    res_score = 1.0 if (w >= 1920 or h >= 1080) else (0.75 if (w >= 1280 or h >= 720) else 0.4)

    orient_score = 0.8
    if orientation == "horizontal":
        orient_score = 1.0 if w >= h else 0.45
    elif orientation == "vertical":
        orient_score = 1.0 if h >= w else 0.45

    src_low = str(candidate.get("source", "")).lower()
    auth_score = 0.7
    if any(k in src_low for k in ("nasa", "wikimedia", "wikipedia", "internet archive", "flux", "openai")):
        auth_score = 1.0
    elif "pexels" in src_low or "pixabay" in src_low:
        auth_score = 0.85

    final_score = (
        0.42 * subject_score
        + 0.22 * context_score
        + 0.16 * res_score
        + 0.10 * orient_score
        + 0.10 * auth_score
        - anachronism_penalty
    )
    final_score = round(max(0.0, min(1.0, final_score)), 3)

    breakdown = {
        "subject_match": round(subject_score, 2),
        "context_match": round(context_score, 2),
        "resolution": round(res_score, 2),
        "orientation": round(orient_score, 2),
        "authenticity": round(auth_score, 2),
        "anachronism_penalty": round(anachronism_penalty, 2),
    }
    return final_score, breakdown
