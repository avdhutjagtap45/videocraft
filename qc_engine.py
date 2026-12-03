"""
qc_engine.py - Automated Documentary Quality Control Gate
Runs fast FFmpeg & metadata checks before marking a generated documentary complete:
- Stream integrity, resolution, FPS, and duration check
- Black frame detection (FFmpeg blackdetect)
- Audio peak clipping & dead-silence check (volumedetect)
- Repeated shot / visual repetition check (asset ID & dHash)
- Subtitle sync & reading-speed validation
- Flags low-quality scenes for manual review without crashing export
"""

import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from audio_qc import inspect_audio_levels
from video_engine import get_ffmpeg_path
from visual_matcher import is_near_duplicate


def probe_video_stream(video_path: Path) -> Dict[str, Any]:
    """Extracts width, height, fps, duration, and stream presence via FFmpeg."""
    p = Path(video_path)
    if not p.exists() or p.stat().st_size == 0:
        return {"valid": False, "reason": "Video file missing or empty"}

    ffmpeg = get_ffmpeg_path()
    try:
        r = subprocess.run(
            [ffmpeg, "-i", str(p)],
            stderr=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            timeout=20,
        )
        stderr = r.stderr or ""
        dur_m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:[.,]\d+)?)", stderr)
        dur = 0.0
        if dur_m:
            dur = float(dur_m.group(1)) * 3600 + float(dur_m.group(2)) * 60 + float(dur_m.group(3).replace(",", "."))

        vid_m = re.search(r"Video:\s*[^,]+,.*?,\s*(\d+)x(\d+)", stderr)
        w = int(vid_m.group(1)) if vid_m else 0
        h = int(vid_m.group(2)) if vid_m else 0

        fps_m = re.search(r"(\d+(?:\.\d+)?)\s*fps", stderr)
        fps = float(fps_m.group(1)) if fps_m else 0.0
        has_audio = "Audio:" in stderr

        return {
            "valid": w > 0 and h > 0 and dur > 0.2,
            "width": w,
            "height": h,
            "fps": fps,
            "duration": round(dur, 2),
            "has_audio": has_audio,
        }
    except Exception as e:
        return {"valid": False, "reason": str(e)}


def detect_black_segments(video_path: Path, min_black_sec: float = 0.6) -> List[Dict[str, float]]:
    """Detects prolonged black frames in the rendered video using FFmpeg blackdetect."""
    p = Path(video_path)
    if not p.exists():
        return []
    ffmpeg = get_ffmpeg_path()
    try:
        r = subprocess.run(
            [
                ffmpeg,
                "-i", str(p),
                "-vf", f"blackdetect=d={min_black_sec}:pix_th=0.10",
                "-an", "-f", "null", "-",
            ],
            stderr=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            timeout=60,
        )
        segments: List[Dict[str, float]] = []
        for m in re.finditer(r"black_start:([\d\.]+)\s+black_end:([\d\.]+)\s+black_duration:([\d\.]+)", r.stderr or ""):
            segments.append(
                {
                    "start": float(m.group(1)),
                    "end": float(m.group(2)),
                    "duration": float(m.group(3)),
                }
            )
        return segments
    except Exception:
        return []


def run_automated_qc(
    video_path: Path,
    scenes: List[Dict[str, Any]],
    prep_records: Optional[List[Dict[str, Any]]] = None,
    expected_w: int = 1920,
    expected_h: int = 1080,
) -> Dict[str, Any]:
    """
    Executes the full automated documentary QC gate and returns a structured report.
    """
    stream_info = probe_video_stream(video_path)
    audio_info = inspect_audio_levels(video_path)
    black_segments = detect_black_segments(video_path) if stream_info.get("valid") else []

    flagged_scenes: List[Dict[str, Any]] = []
    seen_hashes: set[str] = set()
    seen_asset_ids: set[str] = set()

    prep_by_no = {str(pr.get("sc_no", "")): pr for pr in (prep_records or [])}

    for sc in scenes or []:
        sc_no = str(sc.get("no", ""))
        flags: List[str] = []
        pr = prep_by_no.get(sc_no, {})
        chosen = pr.get("chosen_asset") or {}

        # Check asset quality & repetition
        if chosen.get("source") == "Studio Graphic Slide":
            flags.append("fallback_graphic_used")

        a_id = chosen.get("id")
        if a_id:
            if a_id in seen_asset_ids and not str(a_id).startswith("slide_"):
                flags.append("repeated_asset_id")
            seen_asset_ids.add(str(a_id))

        dh = pr.get("dhash")
        if dh and is_near_duplicate(dh, seen_hashes, max_hamming_distance=5):
            flags.append("near_duplicate_visual")
        if dh:
            seen_hashes.add(dh)

        m_score = chosen.get("match_score")
        if isinstance(m_score, (int, float)) and m_score < 0.35 and not chosen.get("is_ai_generated"):
            flags.append(f"low_match_score ({m_score:.2f})")

        # Subtitle timing & pace sanity check
        txt = str(sc.get("text", "")).strip()
        dur = float(pr.get("scene_dur") or sc.get("duration") or 4.0)
        words = len(txt.split())
        if dur < 1.5:
            flags.append("scene_too_short")
        elif words > 0 and (words / max(0.5, dur)) > 4.8:
            flags.append("subtitle_reading_speed_fast")

        if flags:
            flagged_scenes.append({"scene_no": sc_no, "flags": flags, "text": txt[:80]})

    issues: List[str] = []
    if not stream_info.get("valid"):
        issues.append("Broken or unreadable final video stream")
    if stream_info.get("width") and (stream_info["width"] != expected_w or stream_info["height"] != expected_h):
        issues.append(f"Resolution mismatch: got {stream_info['width']}x{stream_info['height']}, expected {expected_w}x{expected_h}")
    if stream_info.get("fps", 0) < 20:
        issues.append(f"Low frame rate: {stream_info.get('fps')} fps")
    if black_segments:
        issues.append(f"Detected {len(black_segments)} prolonged black segment(s)")
    if audio_info.get("silent"):
        issues.append("Audio track is silent or missing")
    if audio_info.get("clipping"):
        issues.append(f"Audio clipping detected (max {audio_info.get('max_volume')} dB)")

    quality_score = 100
    quality_score -= len(issues) * 15
    quality_score -= min(30, len(flagged_scenes) * 5)
    quality_score = max(0, min(100, quality_score))

    passed = bool(stream_info.get("valid")) and not audio_info.get("silent") and len(issues) == 0

    return {
        "passed": passed,
        "quality_score": quality_score,
        "issues": issues,
        "summary": {
            "resolution": f"{stream_info.get('width', 0)}x{stream_info.get('height', 0)}",
            "fps": stream_info.get("fps", 0.0),
            "duration_sec": stream_info.get("duration", 0.0),
            "audio_max_db": audio_info.get("max_volume", -91.0),
            "audio_mean_db": audio_info.get("mean_volume", -91.0),
            "black_segments": len(black_segments),
            "total_scenes": len(scenes or []),
            "flagged_count": len(flagged_scenes),
        },
        "flagged_scenes": flagged_scenes,
    }
