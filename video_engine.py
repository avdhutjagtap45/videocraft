import os
import re
import time
import subprocess
import zipfile
import shutil
from pathlib import Path
from typing import List, Optional, Dict, Any, Tuple
import requests
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFilter, ImageFont

BGM_DIR = Path(__file__).parent / "bgm"
BGM_DIR.mkdir(parents=True, exist_ok=True)

BGM_CATALOG: Dict[str, Dict[str, Any]] = {
    "suspense_stormfront": {
        "name": "⚡ Cinematic Stormfront (Epic Tension & Suspense)",
        "filename": "Stormfront.mp3",
        "mood": "Intense Epic Suspense",
        "default_volume": 0.12
    },
    "suspense_distant_tension": {
        "name": "🌌 Distant Tension (Eerie Atmospheric Suspense)",
        "filename": "Distant_Tension.mp3",
        "mood": "Psychological Mystery",
        "default_volume": 0.14
    },
    "suspense_dark_walk": {
        "name": "👣 Dark Walk (Slow Horror / Crime Mystery)",
        "filename": "Dark_Walk.mp3",
        "mood": "Dark Crime Suspense",
        "default_volume": 0.13
    },
    "suspense_gathering_darkness": {
        "name": "🌑 Gathering Darkness (Deep Suspense & Dread)",
        "filename": "Gathering_Darkness.mp3",
        "mood": "Deep Dread & Tension",
        "default_volume": 0.12
    },
    "suspense_industrial_cinematic": {
        "name": "⚙️ Industrial Cinematic (Action Thriller Tension)",
        "filename": "Industrial_Cinematic.mp3",
        "mood": "Thriller Pulse",
        "default_volume": 0.10
    },
    "none": {
        "name": "🔇 None (Pure Voice Narration)",
        "filename": None,
        "mood": "Voiceover Only",
        "default_volume": 0.0
    }
}

def get_ffmpeg_path() -> str:
    """Returns absolute path to the bundled FFmpeg binary."""
    return imageio_ffmpeg.get_ffmpeg_exe()

_cached_best_encoder: Optional[Tuple[str, List[str], str]] = None

def get_best_video_encoder() -> Tuple[str, List[str], str]:
    """
    Auto-detects hardware GPU video encoder (Intel QSV / NVIDIA NVENC / AMD AMF)
    with seamless fallback to CPU libx264.
    Returns: (encoder_name, encoder_cli_args, human_readable_label)
    """
    global _cached_best_encoder
    if _cached_best_encoder is not None:
        return _cached_best_encoder

    ffmpeg = get_ffmpeg_path()
    candidates = [
        ("h264_qsv", ["-preset", "veryfast", "-global_quality", "23", "-pix_fmt", "nv12"], "⚡ Intel Quick Sync Video (QSV GPU)"),
        ("h264_nvenc", ["-preset", "p4", "-cq", "23", "-pix_fmt", "yuv420p"], "⚡ NVIDIA NVENC (GPU Accelerated)"),
        ("h264_amf", ["-usage", "transcoding", "-quality", "speed", "-pix_fmt", "nv12"], "⚡ AMD AMF (GPU Accelerated)"),
        ("libx264", ["-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p"], "💻 CPU Ultrafast x264")
    ]

    for enc, flags, label in candidates:
        try:
            cmd = [
                ffmpeg, "-y",
                "-f", "lavfi", "-i", "testsrc=duration=0.1:size=320x240:rate=30",
                "-c:v", enc, *flags,
                "-f", "null", "-"
            ]
            r = subprocess.run(cmd, capture_output=True, timeout=5)
            if r.returncode == 0:
                _cached_best_encoder = (enc, flags, label)
                print(f"[VideoEngine] Active Video Hardware Acceleration: {label}")
                return _cached_best_encoder
        except Exception:
            continue

    _cached_best_encoder = ("libx264", ["-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p"], "💻 CPU Ultrafast x264")
    return _cached_best_encoder

COLOR_GRADE_CATALOG: Dict[str, Dict[str, str]] = {
    "cinematic_standard": {
        "name": "🎬 Cinematic Documentary (Balanced Pop + Vignette)",
        "filter": "eq=contrast=1.08:saturation=1.12,vignette=angle=PI/6",
    },
    "ancient_gold": {
        "name": "🏛️ Ancient History (Warm Gold & Rich Contrast)",
        "filter": "eq=contrast=1.10:saturation=1.16:gamma_r=1.04:gamma_b=0.95,vignette=angle=PI/5.5",
    },
    "dark_noir": {
        "name": "🕵️ Dark Mystery Noir (Moody Slate Contrast)",
        "filter": "eq=contrast=1.14:brightness=-0.03:saturation=0.84,vignette=angle=PI/5",
    },
    "cosmic_deep": {
        "name": "🌌 Cosmic Deep Space (Rich Blues & Highlights)",
        "filter": "eq=contrast=1.12:saturation=1.18:gamma_b=1.05,vignette=angle=PI/6",
    },
    "clean_broadcast": {
        "name": "📺 Clean Broadcast (Natural Neutral)",
        "filter": "eq=contrast=1.03:saturation=1.04",
    },
}

AMBIENT_CATALOG: Dict[str, Dict[str, Any]] = {
    "none": {
        "name": "🔇 None (Pure Voice & BGM)",
        "filter": None
    },
    "rain_storm": {
        "name": "⛈️ Rain & Distant Thunder (Mystery / Horror)",
        "filter": "anoisesrc=color=pink:duration={dur}:amplitude=0.22,bandpass=f=750:width_type=h:width=1100,volume=0.18"
    },
    "cosmic_hum": {
        "name": "🌌 Cosmic Drone & Deep Space (Sci-Fi / Universe)",
        "filter": "sine=frequency=68:duration={dur},lowpass=f=120,volume=0.14"
    },
    "clock_tension": {
        "name": "⏳ Ticking Clock Pulse (Thriller / Suspense)",
        "filter": "anoisesrc=color=white:duration={dur}:amplitude=0.3,bandpass=f=2200:width_type=h:width=300,volume=0.12"
    },
    "deep_abyss": {
        "name": "🌊 Deep Ocean Abyss (Submerged Mystery)",
        "filter": "anoisesrc=color=brown:duration={dur}:amplitude=0.3,lowpass=f=200,volume=0.15"
    }
}

def _ensure_all_sfx_assets() -> Dict[str, Path]:
    """Guarantees Hook Boom, Whoosh, Archival Paper Flip, and Timeline Tick SFX exist in bgm/."""
    whoosh_path = BGM_DIR / "whoosh.mp3"
    boom_path = BGM_DIR / "hook_boom.mp3"
    tick_path = BGM_DIR / "doc_tick.mp3"
    paper_path = BGM_DIR / "paper_flip.mp3"
    ffmpeg = get_ffmpeg_path()

    # 1. Transition Whoosh
    if not whoosh_path.exists() or whoosh_path.stat().st_size == 0:
        try:
            subprocess.run([
                ffmpeg, "-y", "-f", "lavfi",
                "-i", "anoisesrc=color=pink:duration=0.45:amplitude=0.45,bandpass=f=1100:width_type=h:width=900,afade=t=in:st=0:d=0.08,afade=t=out:st=0.08:d=0.35,volume=0.38",
                str(whoosh_path)
            ], capture_output=True, timeout=10)
        except Exception:
            pass

    # 2. Hook Boom
    if not boom_path.exists() or boom_path.stat().st_size == 0:
        try:
            filter_boom = (
                "[0:a]volume=1.8,lowpass=f=140,afade=t=out:st=0.2:d=1.4[sub];"
                "[1:a]volume=0.45,lowpass=f=400,afade=t=out:st=0.08:d=1.2[punch];"
                "[sub][punch]amix=inputs=2:duration=first,volume=1.2[aout]"
            )
            subprocess.run([
                ffmpeg, "-y",
                "-f", "lavfi", "-i", "sine=frequency=80:duration=1.6",
                "-f", "lavfi", "-i", "anoisesrc=color=pink:duration=1.6:amplitude=0.5",
                "-filter_complex", filter_boom,
                "-map", "[aout]",
                "-c:a", "libmp3lame", "-q:a", "2",
                str(boom_path)
            ], capture_output=True, timeout=12)
        except Exception:
            pass

    # 3. Timeline Clock Tick (for dated / map_timeline scenes)
    if not tick_path.exists() or tick_path.stat().st_size == 0:
        try:
            subprocess.run([
                ffmpeg, "-y", "-f", "lavfi",
                "-i", "sine=frequency=1650:duration=0.14,afade=t=out:st=0.02:d=0.11,volume=0.28",
                "-c:a", "libmp3lame", "-q:a", "4",
                str(tick_path)
            ], capture_output=True, timeout=10)
        except Exception:
            pass

    # 4. Archival Paper / Dossier Texture (for archival_document scenes)
    if not paper_path.exists() or paper_path.stat().st_size == 0:
        try:
            subprocess.run([
                ffmpeg, "-y", "-f", "lavfi",
                "-i", "anoisesrc=color=white:duration=0.28:amplitude=0.25,highpass=f=1800,lowpass=f=5200,afade=t=in:st=0:d=0.04,afade=t=out:st=0.08:d=0.18,volume=0.28",
                "-c:a", "libmp3lame", "-q:a", "4",
                str(paper_path)
            ], capture_output=True, timeout=10)
        except Exception:
            pass

    return {
        "whoosh": whoosh_path,
        "boom": boom_path,
        "doc_tick": tick_path,
        "paper_flip": paper_path,
    }


def _ensure_sfx_assets() -> Tuple[Path, Path]:
    """Legacy tuple helper returning (whoosh_path, boom_path)."""
    sfx_map = _ensure_all_sfx_assets()
    return sfx_map["whoosh"], sfx_map["boom"]

_ensure_all_sfx_assets()


def download_file(url: str, dest_path: Path, timeout: int = 25) -> bool:
    """Download a remote media file with streaming or copy local media file (supports large 1GB+ files)."""
    if not url:
        return False
    try:
        local_p = Path(str(url))
        if local_p.exists() and local_p.is_file():
            if local_p.resolve() != dest_path.resolve():
                import shutil
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(local_p, dest_path)
            return dest_path.exists() and dest_path.stat().st_size > 0

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "*/*"
        }
        if "pixabay.com" in str(url):
            headers["Referer"] = "https://pixabay.com/"
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        for attempt in range(2):
            try:
                with requests.get(url, stream=True, headers=headers, timeout=timeout) as r:
                    if r.status_code == 200:
                        with open(dest_path, "wb") as f:
                            for chunk in r.iter_content(chunk_size=1024 * 64):
                                if chunk:
                                    f.write(chunk)
                        if dest_path.exists() and dest_path.stat().st_size > 1000:
                            return True
            except Exception as attempt_err:
                if attempt == 1:
                    print(f"Error downloading {url}: {attempt_err}")
                continue

        if dest_path.exists() and dest_path.stat().st_size < 1000:
            try:
                dest_path.unlink()
            except Exception:
                pass
        return False
    except Exception as e:
        print(f"Error in download_file {url}: {e}")
        if dest_path.exists() and dest_path.stat().st_size < 1000:
            try:
                dest_path.unlink()
            except Exception:
                pass
        return False

def _has_non_latin(text: str) -> bool:
    """Checks if text contains Devanagari, Indic, Arabic, Asian, or other non-Latin scripts."""
    if not text:
        return False
    return any(ord(c) > 0x024F for c in text)

def _font_supports_text(font: ImageFont.ImageFont, text: str) -> bool:
    """Verifies that the loaded TrueType font does not render .notdef (tofu boxes) for the text characters."""
    if not font or not text:
        return True
    try:
        notdef_mask = list(font.getmask(chr(0xFFFF)))
        sample = [c for c in text if ord(c) > 0x024F][:20]
        for c in sample:
            if list(font.getmask(c)) == notdef_mask:
                return False
        return True
    except Exception:
        return True

def _get_system_font(size: int, bold: bool = True, impact: bool = False, text: str = "") -> ImageFont.ImageFont:
    """
    Load system font with robust fallbacks on Windows/Linux/Mac.
    Automatically detects Hindi/Devanagari, Marathi, and Indic scripts to select Nirmala UI / Arial Unicode / Mangal,
    completely preventing missing character tofu boxes (▯▯▯).
    """
    is_indic = _has_non_latin(text)

    if is_indic:
        # Prioritize Windows/Linux Indic fonts with native Devanagari glyphs
        if bold or impact:
            candidates = [
                "NirmalaB.ttf", "mangal.ttf", "mangalb.ttf", "ARIALUNI.TTF",
                "Nirmala.ttf", "aparajb.ttf", "kokilab.ttf", "utsahb.ttf",
                "NotoSansDevanagari-Bold.ttf", "NotoSans-Bold.ttf",
                "segoeuib.ttf", "arialbd.ttf"
            ]
        else:
            candidates = [
                "Nirmala.ttf", "NirmalaS.ttf", "mangal.ttf", "ARIALUNI.TTF",
                "NirmalaB.ttf", "aparaj.ttf", "kokila.ttf", "utsah.ttf",
                "NotoSansDevanagari-Regular.ttf", "NotoSans-Regular.ttf",
                "segoeui.ttf", "arial.ttf"
            ]
    else:
        impact_candidates = [
            "impact.ttf", "arialbd.ttf", "segoeuib.ttf", "calibrib.ttf",
            "NirmalaB.ttf", "DejaVuSans-Bold.ttf"
        ]
        bold_candidates = [
            "segoeuib.ttf", "arialbd.ttf", "calibrib.ttf", "NirmalaB.ttf",
            "arial.ttf", "DejaVuSans-Bold.ttf"
        ]
        regular_candidates = [
            "segoeui.ttf", "arial.ttf", "calibri.ttf", "Nirmala.ttf",
            "DejaVuSans.ttf"
        ]
        if impact:
            candidates = impact_candidates
        elif bold:
            candidates = bold_candidates
        else:
            candidates = regular_candidates

    # Search candidates and ensure font supports the text without tofu boxes
    for font_name in candidates:
        try:
            f = ImageFont.truetype(font_name, size)
            if is_indic and text:
                if not _font_supports_text(f, text):
                    continue
            return f
        except Exception:
            continue

    # Explicit Windows Fonts directory check for Indic scripts
    if is_indic and os.name == 'nt':
        win_fonts_dir = Path("C:/Windows/Fonts")
        for f_name in ["NirmalaB.ttf", "Nirmala.ttf", "mangal.ttf", "ARIALUNI.TTF", "aparaj.ttf"]:
            p = win_fonts_dir / f_name
            if p.exists():
                try:
                    f = ImageFont.truetype(str(p), size)
                    if not text or _font_supports_text(f, text):
                        return f
                except Exception:
                    pass

    try:
        return ImageFont.load_default()
    except Exception:
        return None

def _wrap_text(text: str, font: ImageFont.ImageFont, max_width: int, draw: ImageDraw.ImageDraw) -> List[str]:
    """Wrap text to fit within a specified pixel width."""
    words = text.split()
    lines = []
    curr_line = []
    for word in words:
        test_line = " ".join(curr_line + [word])
        bbox = draw.textbbox((0, 0), test_line, font=font)
        w = bbox[2] - bbox[0]
        if w <= max_width:
            curr_line.append(word)
        else:
            if curr_line:
                lines.append(" ".join(curr_line))
                curr_line = [word]
            else:
                lines.append(word)
    if curr_line:
        lines.append(" ".join(curr_line))
    return lines

def _is_script_trigger_word(word: str, line_words: Optional[List[str]] = None, word_idx: int = -1) -> bool:
    """
    Dynamically identifies high-impact trigger words directly from the script context:
    1. Numbers, metrics, and scale quantities (e.g. '7000', '7000-year', '99%', '$10M', '24h', '10x', '2-million')
    2. Units, timeframes, and scale measures (e.g. 'years', 'saal', 'centuries', 'hours', 'million', 'billion', 'tons')
    3. Emotionally emphasized words written in ALL-CAPS in the creator's script (e.g. 'SECRET', 'IMPOSSIBLE', 'DANGER')
    4. Quoted or emphasized terms (e.g. '"Forbidden"', 'Warning!')
    5. Core curiosity & suspense words in English and Hindi
    """
    raw = word.strip()
    clean = re.sub(r'[^\w%$-]', '', raw.lower())
    if not clean:
        return False

    # 1. Any word containing digits (7000, 2M, 99%, 10x, 24/7, 500BC, etc.)
    if re.search(r'\d', clean):
        return True

    # 2. Time spans, quantities, and scale metrics from the script
    quantity_units = {
        'years', 'year', 'saal', 'centuries', 'century', 'hours', 'hour', 'ghante',
        'days', 'din', 'weeks', 'months', 'million', 'billion', 'trillion', 'tons',
        'ton', 'kilos', 'percent', 'zero', 'millions', 'billions', 'crore', 'lakh'
    }
    if clean in quantity_units:
        if line_words and word_idx > 0:
            prev_clean = re.sub(r'[^\w%$-]', '', line_words[word_idx - 1].lower())
            if re.search(r'\d', prev_clean):
                return True
        return True

    # 3. All-Caps Emphasis directly from the creator's script (length >= 3)
    clean_alpha = re.sub(r'[^a-zA-Z]', '', raw)
    if clean_alpha.isupper() and len(clean_alpha) >= 3:
        return True

    # 4. Quoted or exclamation words in script
    if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")) or raw.endswith('!') or raw.endswith('!?'):
        if len(clean) >= 3:
            return True

    # 5. Core curiosity power keywords (English & Hindi)
    power_keywords = {
        'secret', 'secrets', 'mystery', 'mysterious', 'truth', 'impossible',
        'shocking', 'terrifying', 'danger', 'dangerous', 'forbidden', 'hidden',
        'ancient', 'alien', 'aliens', 'lie', 'lies', 'proof', 'warning',
        'strange', 'weird', 'unexplained', 'never', 'banned', 'lost',
        'insane', 'unbelievable', 'mindblowing', 'dark', 'monster', 'gold',
        'death', 'dead', 'cursed', 'haunted', 'killer', 'conspiracy', 'billion', 'million',
        'rahasya', 'khatarnak', 'sach', 'jhooth', 'chamatkar', 'asambhav', 'anokha',
        'khazana', 'mout', 'khooni', 'shrapit', 'bhoot', 'chupaya', 'gayab', 'duniya'
    }
    if clean in power_keywords:
        return True

    return False

def create_overlay_image(
    width: int,
    height: int,
    scene_no: str,
    output_png: Path,
    scene_text: Optional[str] = None,
    show_badge: bool = True,
    badge_style: str = "Pill (#01)",
    badge_position: str = "Top Left",
    show_subtitle: bool = True,
    subtitle_style: str = "Creator Viral",
    epistemic_tag: str = "",
    timeline_label: str = "",
    subtitle_position: str = "Bottom",
    subtitle_scale: float = 1.0,
) -> bool:
    """
    Renders a studio-grade RGBA overlay with:
    1. Elegant Scene Number Badge (#01, Scene 01, 01)
    2. Broadcast/Creator-quality subtitles (Hormozi / Top Creator Viral or Classic Studio)
    3. Full responsiveness for both 16:9 YouTube Long and 9:16 Shorts/Reels formats
    """
    try:
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        is_vertical = height > width
        base_w = 1080.0 if is_vertical else 1920.0
        scale_factor = width / base_w

        # Scale typography dynamically based on resolution and aspect ratio
        sub_mult = max(0.70, min(1.40, float(subtitle_scale or 1.0)))
        if is_vertical:
            badge_font_size = max(22, int(32 * scale_factor))
            sub_font_size = max(24, int(46 * scale_factor * sub_mult))
        else:
            badge_font_size = max(18, int(26 * scale_factor))
            sub_font_size = max(16, int(34 * scale_factor * sub_mult))

        badge_font = _get_system_font(badge_font_size, bold=True, text=scene_no)
        sub_font = _get_system_font(sub_font_size, bold=True, text=scene_text or "")

        # 1. Studio-grade Scene Number Badge
        if show_badge:
            if "Scene" in badge_style:
                badge_label = f"Scene {scene_no}"
            elif "#" in badge_style:
                badge_label = f"#{scene_no}"
            else:
                badge_label = f"{scene_no}"

            bbox = draw.textbbox((0, 0), badge_label, font=badge_font)
            bw = bbox[2] - bbox[0]
            bh = bbox[3] - bbox[1]
            pad_x = int(22 * scale_factor)
            pad_y = int(12 * scale_factor)
            box_w = bw + pad_x * 2
            box_h = bh + pad_y * 2
            margin = int(45 * scale_factor)

            pos_lower = badge_position.lower()
            if "top left" in pos_lower:
                bx, by = margin, margin
            elif "top right" in pos_lower:
                bx, by = width - box_w - margin, margin
            elif "bottom right" in pos_lower:
                bx, by = width - box_w - margin, height - box_h - margin
            else:  # bottom left
                bx, by = margin, height - box_h - margin

            # Frosted glass pill badge with subtle translucent glow
            draw.rounded_rectangle(
                [bx, by, bx + box_w, by + box_h],
                radius=int(14 * scale_factor),
                fill=(15, 23, 42, 225),  # Deep modern dark slate
                outline=(56, 189, 248, 190),  # Cyan neon accent border
                width=max(1, int(2 * scale_factor))
            )
            draw.text(
                (bx + pad_x, by + pad_y - int(1 * scale_factor)),
                badge_label,
                font=badge_font,
                fill=(248, 250, 252, 255)
            )

        # Optional Documentary Epistemic / Timeline Context Pill (opposite top corner)
        ctx_badge = ""
        ctx_outline = (148, 163, 184, 190)
        if timeline_label:
            ctx_badge = f"⏳ {timeline_label}"
            ctx_outline = (250, 204, 21, 210)
        elif epistemic_tag == "disputed_theory":
            ctx_badge = "⚖️ DISPUTED THEORY"
            ctx_outline = (251, 191, 36, 210)
        elif epistemic_tag == "speculation":
            ctx_badge = "🔍 HYPOTHESIS"
            ctx_outline = (167, 139, 250, 210)

        if ctx_badge:
            ctx_font = _get_system_font(max(16, int(22 * scale_factor)), bold=True, text=ctx_badge)
            cb = draw.textbbox((0, 0), ctx_badge, font=ctx_font)
            cw = (cb[2] - cb[0]) + int(34 * scale_factor)
            ch = (cb[3] - cb[1]) + int(18 * scale_factor)
            margin_ctx = int(45 * scale_factor)
            cx = margin_ctx if "right" in badge_position.lower() else (width - cw - margin_ctx)
            cy = margin_ctx
            draw.rounded_rectangle(
                [cx, cy, cx + cw, cy + ch],
                radius=int(12 * scale_factor),
                fill=(15, 23, 42, 215),
                outline=ctx_outline,
                width=max(1, int(2 * scale_factor)),
            )
            draw.text((cx + int(17 * scale_factor), cy + int(8 * scale_factor)), ctx_badge, font=ctx_font, fill=(248, 250, 252, 255))

        is_hormozi = "hormozi" in subtitle_style.lower()
        is_mrbeast = "mrbeast" in subtitle_style.lower()
        is_doc_clean = "documentary" in subtitle_style.lower()
        is_no_box = "no box" in subtitle_style.lower() or "floating" in subtitle_style.lower()
        is_creator_viral = "creator" in subtitle_style.lower() or "viral" in subtitle_style.lower() or is_hormozi or is_mrbeast or is_no_box
        sub_font = _get_system_font(sub_font_size, bold=True, impact=(is_hormozi or is_mrbeast), text=scene_text or "")

        # 2. Studio / Creator Subtitles (auto-scaled so long lines stay within 3 readable lines)
        if show_subtitle and scene_text and scene_text.strip():
            max_sub_w = int(width * (0.88 if is_vertical else 0.82))
            lines = _wrap_text(scene_text.strip(), sub_font, max_sub_w, draw)
            if len(lines) > 3:
                sub_font_size = max(14, int(sub_font_size * 0.82))
                sub_font = _get_system_font(sub_font_size, bold=True, impact=(is_hormozi or is_mrbeast), text=scene_text or "")
                lines = _wrap_text(scene_text.strip(), sub_font, max_sub_w, draw)
            if len(lines) > 3:
                lines = lines[:2] + [" ".join(lines[2:])[:72]]
            if lines:
                line_height = int(sub_font_size * 1.36)
                total_text_h = len(lines) * line_height
                pad_sub_x = int(28 * scale_factor)
                pad_sub_y = int(14 * scale_factor)
                box_sub_h = total_text_h + pad_sub_y * 2

                max_w_line = 0
                for line in lines:
                    lb = draw.textbbox((0, 0), line, font=sub_font)
                    max_w_line = max(max_w_line, lb[2] - lb[0])
                box_sub_w = max_w_line + pad_sub_x * 2

                sub_x = (width - box_sub_w) // 2

                pos_low = (subtitle_position or "bottom").lower()
                if "top" in pos_low:
                    sub_y = int(height * 0.14)
                elif "middle" in pos_low or "center" in pos_low:
                    sub_y = (height - box_sub_h) // 2
                else:
                    # Bottom: for vertical Shorts keep slightly above bottom UI controls
                    if is_vertical:
                        sub_y = int(height * 0.68) - (box_sub_h // 2)
                    else:
                        bottom_margin = int(84 * scale_factor)
                        sub_y = height - box_sub_h - bottom_margin

                # Soft bottom gradient scrim for broadcast contrast over bright sky/snow footage
                if "bottom" in pos_low or (not pos_low):
                    scrim_h = int(height * 0.20)
                    scrim_y0 = height - scrim_h
                    for sy in range(scrim_y0, height, 3):
                        frac = (sy - scrim_y0) / max(1, scrim_h)
                        alpha_sc = int(125 * (frac ** 1.4))
                        draw.line([(0, sy), (width, sy)], fill=(4, 8, 16, alpha_sc), width=3)

                # Backdrop styling
                if not is_no_box:
                    if is_hormozi:
                        card_fill = (8, 12, 22, 245)
                        card_outline = (250, 204, 21, 245)  # Viral Gold
                        card_border_w = max(2, int(3.0 * scale_factor))
                    elif is_mrbeast:
                        card_fill = (10, 18, 15, 245)
                        card_outline = (34, 197, 94, 245)  # MrBeast Emerald
                        card_border_w = max(2, int(3.0 * scale_factor))
                    elif is_doc_clean:
                        card_fill = (10, 14, 24, 190)
                        card_outline = (217, 119, 6, 200)  # Documentary Amber
                        card_border_w = max(1, int(2.0 * scale_factor))
                    elif is_creator_viral:
                        card_fill = (10, 15, 29, 235)
                        card_outline = (250, 204, 21, 230)  # Classic Creator Gold
                        card_border_w = max(2, int(2.5 * scale_factor))
                    else:
                        card_fill = (8, 12, 22, 215)
                        card_outline = (255, 255, 255, 120)
                        card_border_w = max(1, int(1.5 * scale_factor))

                    draw.rounded_rectangle(
                        [sub_x, sub_y, sub_x + box_sub_w, sub_y + box_sub_h],
                        radius=int(18 * scale_factor),
                        fill=card_fill,
                        outline=card_outline,
                        width=card_border_w
                    )

                # Render text lines with crisp outline stroke & viral word-level trigger highlighting
                space_box = draw.textbbox((0, 0), " ", font=sub_font)
                space_w = space_box[2] - space_box[0]

                trigger_color = (74, 222, 128, 255) if is_mrbeast else (254, 224, 60, 255)
                stroke_w = max(3, int(4.0 * scale_factor)) if (is_hormozi or is_mrbeast) else max(2, int(3.0 * scale_factor))

                for i, line in enumerate(lines):
                    ly = sub_y + pad_sub_y + i * line_height
                    line_words = line.split()
                    if not line_words:
                        continue

                    # Accurate word measurements
                    word_boxes = [draw.textbbox((0, 0), w, font=sub_font) for w in line_words]
                    word_widths = [b[2] - b[0] for b in word_boxes]
                    total_line_w = sum(word_widths) + space_w * max(0, len(line_words) - 1)
                    cur_x = sub_x + (box_sub_w - total_line_w) // 2

                    for w_idx, (word, w_w) in enumerate(zip(line_words, word_widths)):
                        is_trigger = is_creator_viral and _is_script_trigger_word(word, line_words, w_idx)

                        if is_trigger:
                            # Dynamic Script Trigger Highlight: Radiant Golden Yellow or Emerald (Viral retention pop)
                            draw.text(
                                (cur_x, ly),
                                word,
                                font=sub_font,
                                fill=trigger_color,
                                stroke_width=stroke_w,
                                stroke_fill=(0, 0, 0, 255)
                            )
                        else:
                            if is_creator_viral:
                                # Clean Studio White with bold dark stroke
                                draw.text(
                                    (cur_x, ly),
                                    word,
                                    font=sub_font,
                                    fill=(255, 255, 255, 255),
                                    stroke_width=stroke_w,
                                    stroke_fill=(0, 0, 0, 255)
                                )
                            else:
                                # Soft shadow + clean white
                                draw.text((cur_x + 2, ly + 2), word, font=sub_font, fill=(0, 0, 0, 200))
                                draw.text((cur_x, ly), word, font=sub_font, fill=(255, 255, 255, 255))

                        cur_x += w_w + space_w

        output_png.parent.mkdir(parents=True, exist_ok=True)
        img.save(output_png, "PNG")
        return True
    except Exception as e:
        print(f"Error generating overlay: {e}")
        return False


def create_timed_subtitle_overlays(
    width: int,
    height: int,
    scene_no: str,
    output_dir: Path,
    scene_text: str,
    duration: float,
    show_badge: bool = False,
    badge_style: str = "Pill (#01)",
    badge_position: str = "Top Left",
    subtitle_style: str = "Creator Viral",
    epistemic_tag: str = "",
    timeline_label: str = "",
    subtitle_position: str = "Bottom",
    subtitle_scale: float = 1.0,
) -> Tuple[Optional[Path], List[Tuple[Path, float, float]]]:
    """
    Splits longer narration lines (>7 words) into synced 4-6 word dynamic subtitle phrases
    so captions stay snappy and visually rhythmic without requiring heavy ML aligners.
    Returns (base_badge_overlay_path, [(chunk_png_path, start_sec, end_sec), ...]).
    """
    words = (scene_text or "").strip().split()
    if len(words) <= 7 or duration < 3.0:
        return None, []

    chunk_size = 5 if width >= height else 4
    chunks: List[str] = []
    for idx in range(0, len(words), chunk_size):
        seg = words[idx : idx + chunk_size]
        # Avoid lonely 1-2 word orphan tail by folding into previous chunk
        if len(seg) <= 2 and chunks:
            chunks[-1] = f"{chunks[-1]} {' '.join(seg)}".strip()
        else:
            chunks.append(" ".join(seg))

    if len(chunks) <= 1:
        return None, []

    base_overlay: Optional[Path] = None
    if show_badge or epistemic_tag or timeline_label:
        base_p = output_dir / f"overlay_{scene_no}_base.png"
        if create_overlay_image(
            width=width,
            height=height,
            scene_no=scene_no,
            output_png=base_p,
            scene_text=None,
            show_badge=show_badge,
            badge_style=badge_style,
            badge_position=badge_position,
            show_subtitle=False,
            epistemic_tag=epistemic_tag,
            timeline_label=timeline_label,
        ):
            base_overlay = base_p

    # Weight chunk timings proportionally by spoken character length
    weights = [max(4, len(c)) for c in chunks]
    total_w = float(sum(weights))
    timed_list: List[Tuple[Path, float, float]] = []
    t_cur = 0.0
    for c_idx, (chunk_txt, w_val) in enumerate(zip(chunks, weights)):
        c_dur = duration * (w_val / total_w)
        t_end = duration if c_idx == len(chunks) - 1 else min(duration, round(t_cur + c_dur, 2))
        chunk_png = output_dir / f"overlay_{scene_no}_t{c_idx}.png"
        ok = create_overlay_image(
            width=width,
            height=height,
            scene_no=scene_no,
            output_png=chunk_png,
            scene_text=chunk_txt,
            show_badge=False,
            show_subtitle=True,
            subtitle_style=subtitle_style,
            subtitle_position=subtitle_position,
            subtitle_scale=subtitle_scale,
        )
        if ok and chunk_png.exists():
            timed_list.append((chunk_png, round(t_cur, 2), round(t_end, 2)))
        t_cur = t_end

    if not timed_list:
        return None, []
    return base_overlay, timed_list


def _prepare_portrait_blur_backdrop(
    media_path: Path,
    target_w: int,
    target_h: int,
    temp_dir: Path,
) -> Optional[Path]:
    """
    When placing a portrait/vertical archival image into a 16:9 horizontal frame,
    builds a cinema blurred-glass backdrop so faces and heads are never cropped off.
    Returns path to composite JPEG, or None if source is already landscape/compatible.
    """
    if target_w <= target_h:
        return None
    try:
        with Image.open(media_path) as src_im:
            src_w, src_h = src_im.size
            if src_w <= 0 or src_h <= 0:
                return None
            if (src_w / float(src_h)) >= 0.85:
                return None

            rgb_src = src_im.convert("RGB")
            # Blurred darkened backdrop covering full 16:9 canvas
            bg_scale = max(target_w / src_w, target_h / src_h)
            bw, bh = max(target_w, int(src_w * bg_scale)), max(target_h, int(src_h * bg_scale))
            bg_img = rgb_src.resize((bw, bh), Image.Resampling.BILINEAR)
            left = (bw - target_w) // 2
            top = (bh - target_h) // 2
            bg_img = bg_img.crop((left, top, left + target_w, top + target_h))
            bg_img = bg_img.filter(ImageFilter.GaussianBlur(radius=22))
            dark_tint = Image.new("RGB", (target_w, target_h), (8, 12, 22))
            bg_img = Image.blend(bg_img, dark_tint, alpha=0.52)

            # Fit full sharp portrait cleanly inside 88% height with crisp border
            fg_scale = min((target_w * 0.82) / src_w, (target_h * 0.90) / src_h)
            fw, fh = max(2, int(src_w * fg_scale)), max(2, int(src_h * fg_scale))
            fg_img = rgb_src.resize((fw, fh), Image.Resampling.LANCZOS)
            px = (target_w - fw) // 2
            py = (target_h - fh) // 2
            draw = ImageDraw.Draw(bg_img)
            draw.rectangle([px - 4, py - 4, px + fw + 3, py + fh + 3], outline=(212, 175, 55), width=2)
            bg_img.paste(fg_img, (px, py))

            out_blur = temp_dir / f"_blur_{media_path.stem}.jpg"
            out_blur.parent.mkdir(parents=True, exist_ok=True)
            bg_img.save(out_blur, "JPEG", quality=92)
            return out_blur
    except Exception:
        return None

def create_fallback_slide(
    output_path: Path,
    width: int = 1920,
    height: int = 1080,
    title: str = "Scene",
    text: str = ""
) -> bool:
    """Creates a beautiful cinematic gradient backdrop card when media download fails."""
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (width, height), color=(15, 23, 42))  # Deep slate
        draw = ImageDraw.Draw(img)

        # Draw subtle gradient
        for y in range(0, height, 2):
            ratio = y / max(1, height)
            r = int(15 + ratio * 15)
            g = int(23 + ratio * 20)
            b = int(42 + ratio * 35)
            draw.line([(0, y), (width, y)], fill=(r, g, b), width=2)

        scale_factor = width / 1920.0
        font_title = _get_system_font(max(24, int(46 * scale_factor)), bold=True, text=title)
        font_body = _get_system_font(max(18, int(30 * scale_factor)), bold=False, text=text)

        margin_x = int(width * 0.10)
        margin_y = int(height * 0.12)
        box_w = width - margin_x * 2
        box_h = height - margin_y * 2

        # Glowing frosted card container
        draw.rounded_rectangle(
            [margin_x, margin_y, margin_x + box_w, margin_y + box_h],
            radius=int(24 * scale_factor),
            fill=(26, 36, 56),
            outline=(56, 189, 248),
            width=max(2, int(3 * scale_factor))
        )

        if title:
            draw.text(
                (margin_x + int(48 * scale_factor), margin_y + int(40 * scale_factor)),
                title,
                font=font_title,
                fill=(56, 189, 248)
            )

        if text:
            max_w = box_w - int(96 * scale_factor)
            lines = _wrap_text(text.strip(), font_body, max_w, draw)
            start_y = margin_y + int(120 * scale_factor)
            line_h = int(42 * scale_factor)
            for idx, line in enumerate(lines[:8]):
                draw.text(
                    (margin_x + int(48 * scale_factor), start_y + idx * line_h),
                    line,
                    font=font_body,
                    fill=(241, 245, 249)
                )

        img.save(output_path, "JPEG", quality=92)
        return output_path.exists() and output_path.stat().st_size > 0
    except Exception as e:
        print(f"Error creating fallback slide: {e}")
        return False

def _probe_duration_seconds(media_path: Path) -> float:
    ffmpeg = get_ffmpeg_path()
    try:
        r = subprocess.run([ffmpeg, "-i", str(media_path)], stderr=subprocess.PIPE, stdout=subprocess.PIPE, text=True, timeout=12)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:[.,]\d+)?)", r.stderr)
        if m:
            return max(0.2, float(m.group(1)) * 3600 + float(m.group(2)) * 60 + float(m.group(3).replace(",", ".")))
    except Exception:
        pass
    return 4.0


def process_scene_clip(
    media_path: Path,
    output_path: Path,
    target_w: int = 1920,
    target_h: int = 1080,
    duration: float = 4.0,
    is_image: bool = False,
    overlay_path: Optional[Path] = None,
    audio_path: Optional[Path] = None,
    fit_mode: str = "cover",
    ken_burns_style: str = "auto",
    scene_index: int = 0,
    cinematic_grade: bool = True,
    color_grade_preset: str = "cinematic_standard",
    whoosh_sfx: bool = True,
    sfx_vol: float = 0.35,
    long_video_mode: bool = False,
    timed_overlays: Optional[List[Tuple[Path, float, float]]] = None,
    shot_type: str = "",
    smooth_cuts: bool = False,
) -> bool:
    """
    Master Human Pro Video Processor:
    - Smart portrait blur-glass framing (never crops faces/heads on 16:9)
    - Ken Burns dynamic documentary camera zoom for photos (alternating Zoom-In, Zoom-Out, Pan)
    - Smart stock video action trim (skips slow 0s intros when clip has headroom)
    - Timed phrase subtitle overlays + bottom gradient scrim readability
    - Smooth cinema edge transitions (Cloud-safe for 20-min+ videos)
    - Anti-clipping alimiter narration + multi-SFX documentary sound design
    """
    ffmpeg = get_ffmpeg_path()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fps = 30
    total_frames = max(30, int(duration * fps))
    temp_blur_path: Optional[Path] = None

    cmd = [ffmpeg, "-y"]

    if is_image:
        # Preserve portrait/tall archival photos cleanly on 16:9 with blurred cinema backdrop
        temp_blur_path = _prepare_portrait_blur_backdrop(media_path, target_w, target_h, output_path.parent)
        effective_img_path = temp_blur_path or media_path

        bw = int(target_w * 1.2)
        bh = int(target_h * 1.2)
        bw = bw if bw % 2 == 0 else bw + 1
        bh = bh if bh % 2 == 0 else bh + 1
        scale_pad = f"scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh}"
        
        style_choice = ken_burns_style.lower() if ken_burns_style else "auto"
        if style_choice == "auto" or "auto" in style_choice:
            modes = ["zoom_in", "zoom_out", "pan_lr", "pan_rl"]
            style_choice = modes[scene_index % len(modes)]
        
        if "out" in style_choice:
            kb_motion = f"zoompan=z='1.15-0.15*(on/{total_frames})':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={target_w}x{target_h}:fps={fps}"
        elif "pan_lr" in style_choice or "left to right" in style_choice:
            kb_motion = f"zoompan=z='1.12':d={total_frames}:x='(iw-iw/zoom)*(on/{total_frames})':y='ih/2-(ih/zoom/2)':s={target_w}x{target_h}:fps={fps}"
        elif "pan_rl" in style_choice or "right to left" in style_choice:
            kb_motion = f"zoompan=z='1.12':d={total_frames}:x='(iw-iw/zoom)*(1-on/{total_frames})':y='ih/2-(ih/zoom/2)':s={target_w}x{target_h}:fps={fps}"
        else:
            kb_motion = f"zoompan=z='1.0+0.15*(on/{total_frames})':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={target_w}x{target_h}:fps={fps}"
        
        base_video_filter = f"{scale_pad},{kb_motion},setsar=1"
        cmd += ["-loop", "1", "-i", str(effective_img_path)]
    else:
        if fit_mode == "fit":
            scale_filter = f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={fps}"
        else:
            if duration >= 3.8 and (scene_index % 2 == 1):
                pw = int(target_w * 1.08)
                ph = int(target_h * 1.08)
                pw = pw if pw % 2 == 0 else pw + 1
                ph = ph if ph % 2 == 0 else ph + 1
                scale_filter = f"scale={pw}:{ph}:force_original_aspect_ratio=increase,crop={target_w}:{target_h},setsar=1,fps={fps}"
            else:
                scale_filter = f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h},setsar=1,fps={fps}"
        
        base_video_filter = scale_filter
        src_vid_dur = _probe_duration_seconds(media_path)
        trim_start = "1.0" if src_vid_dur > (duration + 2.5) else "0"
        cmd += ["-stream_loop", "-1", "-ss", trim_start, "-t", str(duration), "-i", str(media_path)]

    # High-Performance Cinematic Color Grading (+ edge vignette)
    if cinematic_grade:
        grade_spec = COLOR_GRADE_CATALOG.get(color_grade_preset, COLOR_GRADE_CATALOG["cinematic_standard"])
        base_video_filter += f",{grade_spec['filter']}"

    # Micro-smooth cinema cut edge polish (safe for 200+ clip 20-min timelines)
    if smooth_cuts and scene_index > 0 and duration >= 1.2:
        base_video_filter += ",fade=t=in:st=0:d=0.14"

    input_count = 1
    overlay_input_idx = None
    if overlay_path and overlay_path.exists():
        cmd += ["-i", str(overlay_path)]
        overlay_input_idx = input_count
        input_count += 1

    timed_inputs: List[Tuple[int, float, float]] = []
    if timed_overlays:
        for t_path, t_start, t_end in timed_overlays:
            if t_path and Path(t_path).exists():
                cmd += ["-i", str(t_path)]
                timed_inputs.append((input_count, float(t_start), float(t_end)))
                input_count += 1

    # Audio track (Mastered Narration with anti-clipping alimiter + Multi-SFX Sound Design)
    sfx_map = _ensure_all_sfx_assets()
    has_custom_audio = bool(audio_path and Path(audio_path).exists() and Path(audio_path).stat().st_size > 0)

    active_sfx = None
    cur_sfx_vol = sfx_vol
    if whoosh_sfx and sfx_vol > 0.01:
        if scene_index == 0 and sfx_map["boom"].exists():
            active_sfx = sfx_map["boom"]
            cur_sfx_vol = min(1.0, sfx_vol * 1.35)
        elif shot_type == "archival_document" and sfx_map["paper_flip"].exists():
            active_sfx = sfx_map["paper_flip"]
            cur_sfx_vol = min(0.65, sfx_vol * 0.95)
        elif shot_type == "map_timeline" and sfx_map["doc_tick"].exists():
            active_sfx = sfx_map["doc_tick"]
            cur_sfx_vol = min(0.55, sfx_vol * 0.85)
        elif scene_index > 0 and (scene_index % 2 == 1) and sfx_map["whoosh"].exists():
            active_sfx = sfx_map["whoosh"]
            cur_sfx_vol = min(0.50, sfx_vol * 0.85)

    edge_afade = ",afade=t=in:st=0:d=0.04" if (smooth_cuts and scene_index > 0 and duration >= 1.0) else ""

    if active_sfx:
        cmd += ["-i", str(active_sfx)]
        sfx_input_idx = input_count
        input_count += 1

        if has_custom_audio:
            cmd += ["-i", str(audio_path)]
            audio_input_idx = input_count
            input_count += 1
            audio_filter = (
                f"[{sfx_input_idx}:a]volume={cur_sfx_vol},apad=whole_dur={duration}[sfx_a];"
                f"[{audio_input_idx}:a]volume=1.10,alimiter=limit=0.92{edge_afade},apad=whole_dur={duration}[v_a];"
                f"[v_a][sfx_a]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.94,aformat=channel_layouts=stereo:sample_rates=44100[a]"
            )
        else:
            audio_filter = (
                f"[{sfx_input_idx}:a]volume={cur_sfx_vol},apad=whole_dur={duration},aformat=channel_layouts=stereo:sample_rates=44100[a]"
            )
    else:
        if has_custom_audio:
            cmd += ["-i", str(audio_path)]
            audio_input_idx = input_count
            input_count += 1
            audio_filter = f"[{audio_input_idx}:a]volume=1.10,alimiter=limit=0.92{edge_afade},apad=whole_dur={duration},aformat=channel_layouts=stereo:sample_rates=44100[a]"
        else:
            cmd += ["-f", "lavfi", "-t", str(duration), "-i", "anullsrc=r=44100:cl=stereo"]
            audio_input_idx = input_count
            input_count += 1
            audio_filter = f"[{audio_input_idx}:a]aformat=channel_layouts=stereo:sample_rates=44100[a]"

    v_steps = [f"[0:v]{base_video_filter}[v_s0]"]
    cur_v_label = "[v_s0]"
    step_num = 1
    if overlay_input_idx is not None:
        nxt_label = f"[v_s{step_num}]"
        v_steps.append(f"{cur_v_label}[{overlay_input_idx}:v]overlay=0:0{nxt_label}")
        cur_v_label = nxt_label
        step_num += 1
    for t_in_idx, t0, t1 in timed_inputs:
        nxt_label = f"[v_s{step_num}]"
        v_steps.append(f"{cur_v_label}[{t_in_idx}:v]overlay=0:0:enable='between(t,{t0:.2f},{t1:.2f})'{nxt_label}")
        cur_v_label = nxt_label
        step_num += 1
    v_steps[-1] = v_steps[-1].rsplit(cur_v_label, 1)[0] + "[v]"
    filter_complex = ";".join(v_steps) + f";{audio_filter}"

    best_enc, best_flags, _ = get_best_video_encoder()
    enc_flags = list(best_flags)
    audio_bitrate = "192k"
    if long_video_mode:
        # Cloud-safe 1080p bitrate budget so even 40-50 min videos fit comfortably under ~450 MB
        if best_enc == "libx264":
            enc_flags = ["-preset", "veryfast", "-crf", "24", "-maxrate", "1350k", "-bufsize", "2700k", "-pix_fmt", "yuv420p"]
        else:
            enc_flags = [*enc_flags, "-b:v", "1250k", "-maxrate", "1500k", "-bufsize", "3000k"]
        audio_bitrate = "128k"

    cmd += [
        "-threads", "0",
        "-filter_complex", filter_complex,
        "-map", "[v]",
        "-map", "[a]",
        "-c:v", best_enc,
        *enc_flags,
        "-c:a", "aac",
        "-b:a", audio_bitrate,
        "-t", str(duration),
        "-movflags", "+faststart",
        str(output_path)
    ]

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=140)
        if temp_blur_path and temp_blur_path.exists():
            try:
                temp_blur_path.unlink(missing_ok=True)
            except Exception:
                pass
        if res.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0:
            return True
        else:
            print(f"FFmpeg error for {output_path.name}: {res.stderr[-300:]}")
            # Fallback if zoompan failed on rare image format
            if is_image:
                cmd_fallback = [
                    ffmpeg, "-y",
                    "-loop", "1", "-t", str(duration), "-i", str(media_path)
                ]
                fb_in_count = 1
                fb_overlay_idx = None
                if overlay_path and overlay_path.exists():
                    cmd_fallback += ["-i", str(overlay_path)]
                    fb_overlay_idx = fb_in_count
                    fb_in_count += 1

                if has_custom_audio:
                    cmd_fallback += ["-i", str(audio_path)]
                    fb_a_idx = fb_in_count
                    fb_in_count += 1
                    fb_a_filter = f"[{fb_a_idx}:a]apad=whole_dur={duration},aformat=channel_layouts=stereo:sample_rates=44100[a]"
                else:
                    cmd_fallback += ["-f", "lavfi", "-t", str(duration), "-i", "anullsrc=r=44100:cl=stereo"]
                    fb_a_idx = fb_in_count
                    fb_in_count += 1
                    fb_a_filter = f"[{fb_a_idx}:a]aformat=channel_layouts=stereo:sample_rates=44100[a]"

                v_filter = f"[0:v]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h},setsar=1,fps=30"
                if cinematic_grade:
                    v_filter += ",eq=contrast=1.08:saturation=1.12"
                v_filter += "[bg]"
                if fb_overlay_idx is not None:
                    fb_complex = f"{v_filter};[bg][{fb_overlay_idx}:v]overlay=0:0[v];{fb_a_filter}"
                else:
                    fb_complex = f"{v_filter.replace('[bg]', '[v]')};{fb_a_filter}"

                cmd_fallback += [
                    "-threads", "0",
                    "-filter_complex", fb_complex,
                    "-map", "[v]",
                    "-map", "[a]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-maxrate", "6000k", "-bufsize", "12000k", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-t", str(duration), "-movflags", "+faststart",
                    str(output_path)
                ]
                res_fb = subprocess.run(cmd_fallback, capture_output=True, text=True, timeout=100)
                return res_fb.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0
            return False
    except Exception as e:
        print(f"FFmpeg exception for {output_path.name}: {e}")
        return False

def add_background_music_to_video(
    video_path: Path,
    bgm_path: Optional[Path],
    output_path: Path,
    bgm_volume: float = 0.12,
    fade_out_duration: float = 2.0,
    ambient_key: str = "none",
    ducking_ratio: float = 8.0,
) -> bool:
    """
    Mixes suspense/cinematic background music & atmospheric soundscape under the video's voiceover narration track:
    - Auto-loops BGM to cover total video runtime seamlessly
    - Ducks BGM to configured subtle volume (e.g. 0.12) with sidechain compression
    - Injects optional atmospheric ambient layers (Rain/Thunder, Cosmic Drone, Clock Ticking, Ocean Abyss)
    - Keeps video stream intact via stream copy (lightning fast, lossless video)
    """
    if not video_path.exists():
        return False

    has_bgm = bool(bgm_path and Path(bgm_path).exists())
    has_ambient = bool(ambient_key and ambient_key != "none" and ambient_key in AMBIENT_CATALOG and AMBIENT_CATALOG[ambient_key].get("filter"))

    if not has_bgm and not has_ambient:
        import shutil
        shutil.copy2(video_path, output_path)
        return output_path.exists()

    ffmpeg = get_ffmpeg_path()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Measure video duration
    dur = 0.0
    try:
        r = subprocess.run(
            [ffmpeg, "-i", str(video_path)],
            stderr=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            timeout=15
        )
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:[.,]\d+)?)", r.stderr)
        if m:
            h = float(m.group(1))
            mn = float(m.group(2))
            s = float(m.group(3).replace(",", "."))
            dur = round(h * 3600 + mn * 60 + s, 2)
    except Exception as e:
        print(f"Error checking video duration: {e}")

    if dur <= 0:
        try:
            from tts_engine import get_audio_duration
            dur = get_audio_duration(video_path)
        except Exception:
            pass

    if dur <= 0:
        dur = 30.0

    st_fade = max(0.0, dur - fade_out_duration)
    bgm_peak = min(0.20, max(0.08, bgm_volume * 1.5))

    cmd = [
        ffmpeg, "-y",
        "-fflags", "+genpts",
        "-avoid_negative_ts", "make_zero",
        "-i", str(video_path)
    ]
    cur_idx = 1
    bgm_in_idx = None
    ambient_in_idx = None

    if has_bgm:
        cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]
        bgm_in_idx = cur_idx
        cur_idx += 1

    if has_ambient:
        amb_spec = AMBIENT_CATALOG[ambient_key]["filter"].format(dur=max(10, int(dur + 5)))
        cmd += ["-f", "lavfi", "-i", amb_spec]
        ambient_in_idx = cur_idx
        cur_idx += 1

    mix_inputs = ["[narr]"]
    filter_parts = [
        f"[0:a]alimiter=limit=0.92,aformat=channel_layouts=stereo:sample_rates=44100[narr]"
    ]

    if bgm_in_idx is not None:
        safe_ratio = max(1.0, min(20.0, float(ducking_ratio or 8.0)))
        filter_parts.append(
            f"[{bgm_in_idx}:a]volume={bgm_peak:.3f},"
            f"afade=t=in:st=0:d=1.0,"
            f"afade=t=out:st={st_fade:.2f}:d={fade_out_duration:.2f},"
            f"aformat=channel_layouts=stereo:sample_rates=44100[bgm_raw];"
            f"[bgm_raw][narr]sidechaincompress=threshold=0.03:ratio={safe_ratio:.1f}:attack=40:release=350[ducked_bgm]"
        )
        mix_inputs.append("[ducked_bgm]")

    if ambient_in_idx is not None:
        filter_parts.append(
            f"[{ambient_in_idx}:a]afade=t=in:st=0:d=1.0,afade=t=out:st={st_fade:.2f}:d={fade_out_duration:.2f},"
            f"aformat=channel_layouts=stereo:sample_rates=44100[amb_audio]"
        )
        mix_inputs.append("[amb_audio]")

    if dur >= 3.0:
        filter_parts.append(
            f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=0:normalize=0,"
            f"loudnorm=I=-14:TP=-1.5:LRA=11,alimiter=limit=0.94[aout]"
        )
    else:
        filter_parts.append(
            f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=0:normalize=0,"
            f"alimiter=limit=0.94[aout]"
        )
    filter_complex = ";".join(filter_parts)

    cmd += [
        "-filter_complex", filter_complex,
        "-map", "0:v",
        "-map", "[aout]",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k",
        "-t", str(dur),
        "-movflags", "+faststart",
        str(output_path)
    ]

    bgm_timeout = max(600, int(dur * 3))
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=bgm_timeout)
        if res.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0:
            try:
                os.utime(output_path, None)
            except Exception:
                pass
            return True
        else:
            print(f"Sidechain BGM error: {res.stderr[-300:]}")
    except Exception as e:
        print(f"Sidechain BGM exception: {e}")

    # Fallback 2: Standard amix ducking with video stream copy (only when bgm_path exists)
    if has_bgm:
        filter_complex_amix = (
            f"[1:a]volume={bgm_volume:.3f},"
            f"afade=t=in:st=0:d=1.0,"
            f"afade=t=out:st={st_fade:.2f}:d={fade_out_duration:.2f},"
            f"aformat=channel_layouts=stereo:sample_rates=44100[bgm];"
            f"[0:a]volume=1.30,aformat=channel_layouts=stereo:sample_rates=44100[narr];"
            f"[narr][bgm]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]"
        )

        cmd_amix = [
            ffmpeg, "-y",
            "-fflags", "+genpts",
            "-avoid_negative_ts", "make_zero",
            "-i", str(video_path),
            "-stream_loop", "-1", "-i", str(bgm_path),
            "-filter_complex", filter_complex_amix,
            "-map", "0:v",
            "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k",
            "-t", str(dur),
            "-movflags", "+faststart",
            str(output_path)
        ]
        try:
            res2 = subprocess.run(cmd_amix, capture_output=True, text=True, timeout=bgm_timeout)
            if res2.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0:
                try:
                    os.utime(output_path, None)
                except Exception:
                    pass
                return True
        except Exception as e_amix:
            print(f"Amix fallback error: {e_amix}")

        # Fallback 3: Re-encode video if stream copy container failed
        try:
            cmd_fb = [
                ffmpeg, "-y",
                "-fflags", "+genpts",
                "-avoid_negative_ts", "make_zero",
                "-i", str(video_path),
                "-stream_loop", "-1", "-i", str(bgm_path),
                "-filter_complex", filter_complex_amix,
                "-map", "0:v",
                "-map", "[aout]",
                "-threads", "0",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-maxrate", "6000k", "-bufsize", "12000k",
                "-c:a", "aac", "-b:a", "192k",
                "-t", str(dur),
                "-movflags", "+faststart",
                str(output_path)
            ]
            res_fb = subprocess.run(cmd_fb, capture_output=True, text=True, timeout=max(1800, int(dur * 4)))
            ok_fb = res_fb.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0
            if ok_fb:
                try:
                    os.utime(output_path, None)
                except Exception:
                    pass
            return ok_fb
        except Exception as e2:
            print(f"BGM fallback exception: {e2}")
    return False


def _xfade_batch_clips(batch_clips: List[Path], out_path: Path, transition_duration: float = 0.35) -> bool:
    """Applies smooth xfade + acrossfade to a bounded batch (<= 15 clips) to stay Cloud-RAM safe."""
    if len(batch_clips) == 1:
        shutil.copy2(batch_clips[0], out_path)
        return out_path.exists() and out_path.stat().st_size > 0
    ffmpeg = get_ffmpeg_path()
    durs = [_probe_duration_seconds(p) for p in batch_clips]
    td = min(0.5, max(0.2, float(transition_duration)))
    if not all(d > td * 2.5 for d in durs):
        return False
    inputs = []
    for p in batch_clips:
        inputs.extend(["-i", str(p)])
    v_filters = []
    a_filters = []
    cur_v = "[0:v]"
    cur_a = "[0:a]"
    cum = durs[0]
    for idx in range(1, len(batch_clips)):
        offset = max(0.1, round(cum - td, 3))
        v_out = f"[v{idx}]" if idx < len(batch_clips) - 1 else "[vout]"
        a_out = f"[a{idx}]" if idx < len(batch_clips) - 1 else "[aout]"
        v_filters.append(f"{cur_v}[{idx}:v]xfade=transition=fade:duration={td}:offset={offset}{v_out}")
        a_filters.append(f"{cur_a}[{idx}:a]acrossfade=d={td}{a_out}")
        cur_v = v_out
        cur_a = a_out
        cum = cum + durs[idx] - td
    fc = ";".join(v_filters + a_filters)
    best_enc, best_flags, _ = get_best_video_encoder()
    cmd_xf = [
        ffmpeg, "-y", *inputs,
        "-filter_complex", fc,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", best_enc, *best_flags,
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        str(out_path),
    ]
    r_xf = subprocess.run(cmd_xf, capture_output=True, text=True, timeout=max(300, len(batch_clips) * 20))
    return r_xf.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0


def merge_clips_to_final_video(
    clip_paths: List[Any],
    output_video_path: Path,
    transition_mode: str = "none",
    transition_duration: float = 0.35,
) -> bool:
    """Concatenate multiple scene clips into one final video using FFmpeg with optional smooth xfade dissolve and resilient fallback."""
    if not clip_paths:
        return False
    
    # 1. Normalize and validate inputs
    valid_clips = []
    for p in clip_paths:
        if not p:
            continue
        p_obj = Path(p) if not isinstance(p, Path) else p
        if p_obj.exists() and p_obj.stat().st_size > 0:
            valid_clips.append(p_obj)

    if not valid_clips:
        print("merge_clips_to_final_video: No valid clip files found to merge.")
        return False

    output_video_path = Path(output_video_path) if not isinstance(output_video_path, Path) else output_video_path
    output_video_path.parent.mkdir(parents=True, exist_ok=True)

    # Fast path: Single clip
    if len(valid_clips) == 1:
        try:
            shutil.copy2(valid_clips[0], output_video_path)
            return output_video_path.exists() and output_video_path.stat().st_size > 0
        except Exception as e:
            print(f"Single clip copy error: {e}")

    ffmpeg = get_ffmpeg_path()
    temp_dir = output_video_path.parent / f"temp_merge_{int(time.time()*1000)}"
    temp_dir.mkdir(parents=True, exist_ok=True)

    # Optional Strategy 0: Smooth Cinematic Dissolve (xfade) — single batch for <=15 clips, chunked for longer documentaries
    if transition_mode == "fade_dissolve" and len(valid_clips) >= 2:
        try:
            if len(valid_clips) <= 15:
                if _xfade_batch_clips(valid_clips, output_video_path, transition_duration):
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    return True
            else:
                chunk_size = 10
                chunk_outputs: List[Path] = []
                batch_ok = True
                for b_idx in range(0, len(valid_clips), chunk_size):
                    chunk = valid_clips[b_idx : b_idx + chunk_size]
                    c_out = temp_dir / f"xf_chunk_{b_idx}.mp4"
                    if _xfade_batch_clips(chunk, c_out, transition_duration):
                        chunk_outputs.append(c_out)
                    else:
                        batch_ok = False
                        break
                if batch_ok and chunk_outputs:
                    valid_clips = chunk_outputs
        except Exception as xf_err:
            print(f"xfade transition fallback to fast concat: {xf_err}")

    # Strategy 1: Concat Demuxer with Stream Copy (Instant 1-second merge, zero quality loss, 0 MB disk bloat)
    try:
        concat_list = temp_dir / "concat_list.txt"
        with open(concat_list, "w", encoding="utf-8") as f:
            for p in valid_clips:
                safe_p = str(p.resolve()).replace("\\", "/").replace("'", "'\\''")
                f.write(f"file '{safe_p}'\n")

        cmd = [
            ffmpeg, "-y",
            "-fflags", "+genpts",
            "-f", "concat",
            "-safe", "0",
            "-i", str(concat_list),
            "-c", "copy",
            "-avoid_negative_ts", "make_zero",
            "-movflags", "+faststart",
            str(output_video_path)
        ]
        # Dynamic timeout scaling based on clip count (supports 20-60+ min videos with 200-500 clips)
        concat_timeout = max(600, len(valid_clips) * 4)
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=concat_timeout)
        if res.returncode == 0 and output_video_path.exists() and output_video_path.stat().st_size > 0:
            shutil.rmtree(temp_dir, ignore_errors=True)
            return True
    except Exception as e:
        print(f"Direct concat stream copy failed, falling back to MPEG-TS: {e}")

    # Strategy 2: Direct Binary MPEG-TS Concat (Resilient fallback)
    try:
        ts_files = []
        transmux_ok = True
        for idx, p in enumerate(valid_clips):
            ts_p = temp_dir / f"clip_{idx}.ts"
            # Try fast stream copy to TS
            cmd_ts = [
                ffmpeg, "-y",
                "-i", str(p),
                "-c", "copy",
                "-bsf:v", "h264_mp4toannexb",
                "-f", "mpegts",
                str(ts_p)
            ]
            r_ts = subprocess.run(cmd_ts, capture_output=True, text=True, timeout=60)
            
            # If copy failed (e.g. audio missing or incompatible codec), transmux with audio fallback
            if r_ts.returncode != 0 or not ts_p.exists() or ts_p.stat().st_size == 0:
                # 1. First attempt: re-encode audio to AAC to preserve speech if clip has sound
                cmd_ts_rec = [
                    ffmpeg, "-y",
                    "-i", str(p),
                    "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                    "-bsf:v", "h264_mp4toannexb",
                    "-f", "mpegts",
                    str(ts_p)
                ]
                r_rec = subprocess.run(cmd_ts_rec, capture_output=True, text=True, timeout=80)
                if r_rec.returncode != 0 or not ts_p.exists() or ts_p.stat().st_size == 0:
                    # 2. Only if clip literally had no audio stream, inject silent baseline
                    cmd_ts_fix = [
                        ffmpeg, "-y",
                        "-i", str(p),
                        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                        "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                        "-shortest",
                        "-bsf:v", "h264_mp4toannexb",
                        "-f", "mpegts",
                        str(ts_p)
                    ]
                    r_fix = subprocess.run(cmd_ts_fix, capture_output=True, text=True, timeout=80)
                    if r_fix.returncode != 0 or not ts_p.exists() or ts_p.stat().st_size == 0:
                        transmux_ok = False
                        break

            ts_files.append(ts_p)

        if transmux_ok and len(ts_files) == len(valid_clips):
            combined_ts = temp_dir / "combined.ts"
            with open(combined_ts, "wb") as out_f:
                for ts_p in ts_files:
                    with open(ts_p, "rb") as in_f:
                        shutil.copyfileobj(in_f, out_f, 1024 * 1024)
                    try:
                        ts_p.unlink(missing_ok=True)
                    except Exception:
                        pass

            cmd_ts_merge = [
                ffmpeg, "-y",
                "-i", str(combined_ts),
                "-c", "copy",
                "-bsf:a", "aac_adtstoasc",
                "-movflags", "+faststart",
                str(output_video_path)
            ]
            ts_merge_timeout = max(600, len(valid_clips) * 4)
            r_tm = subprocess.run(cmd_ts_merge, capture_output=True, text=True, timeout=ts_merge_timeout)
            if r_tm.returncode == 0 and output_video_path.exists() and output_video_path.stat().st_size > 0:
                shutil.rmtree(temp_dir, ignore_errors=True)
                return True
    except Exception as e_ts:
        print(f"TS binary concat error: {e_ts}")

    # Strategy 3: Concat Demuxer with Fast Re-encoding (Handles any codec/rate discrepancy)
    try:
        concat_list = temp_dir / "concat_list.txt"
        if not concat_list.exists():
            with open(concat_list, "w", encoding="utf-8") as f:
                for p in valid_clips:
                    safe_p = str(p.resolve()).replace("\\", "/").replace("'", "'\\''")
                    f.write(f"file '{safe_p}'\n")

        cmd_reencode = [
            ffmpeg, "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(concat_list),
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "23",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-ar", "44100",
            "-ac", "2",
            "-movflags", "+faststart",
            str(output_video_path)
        ]
        reencode_timeout = max(2400, len(valid_clips) * 20)
        res = subprocess.run(cmd_reencode, capture_output=True, text=True, timeout=reencode_timeout)
        if res.returncode == 0 and output_video_path.exists() and output_video_path.stat().st_size > 0:
            shutil.rmtree(temp_dir, ignore_errors=True)
            return True
    except Exception as e:
        print(f"Concat re-encoding failed: {e}")

    # Strategy 4: Filter Complex Fallback (Only safe for <= 80 clips to prevent Windows CLI overflow)
    if len(valid_clips) <= 80:
        try:
            inputs = []
            filter_parts = []
            for i, p in enumerate(valid_clips):
                inputs.extend(["-i", str(p)])
                filter_parts.append(f"[{i}:v][{i}:a]")
            
            filter_str = f"{''.join(filter_parts)}concat=n={len(valid_clips)}:v=1:a=1[v][a]"
            cmd_fallback = [
                ffmpeg, "-y",
                *inputs,
                "-filter_complex", filter_str,
                "-map", "[v]",
                "-map", "[a]",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "25",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "128k",
                "-movflags", "+faststart",
                str(output_video_path)
            ]
            res = subprocess.run(cmd_fallback, capture_output=True, text=True, timeout=max(1200, len(valid_clips) * 15))
            ok = res.returncode == 0 and output_video_path.exists() and output_video_path.stat().st_size > 0
            shutil.rmtree(temp_dir, ignore_errors=True)
            return ok
        except Exception as e:
            print(f"Fallback filter concat error: {e}")
            shutil.rmtree(temp_dir, ignore_errors=True)
            return False

    shutil.rmtree(temp_dir, ignore_errors=True)
    return False

def make_numbered_zip(file_paths: List[Path], zip_output_path: Path) -> bool:
    """Pack individual numbered asset clips into a ZIP file."""
    try:
        zip_output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_output_path, "w", zipfile.ZIP_DEFLATED) as z:
            for p in file_paths:
                if p.exists():
                    z.write(p, p.name)
        return zip_output_path.exists()
    except Exception as e:
        print(f"ZIP error: {e}")
        return False


def render_single_short_video(
    short_data: Dict[str, Any],
    output_path: Path,
    job_dir: Path,
    pixabay_key: str = "",
    openai_key: str = "",
    voice: str = "hi-IN-MadhurNeural",
    rate: str = "+25%",
    bgm_path: Optional[Path] = None,
    bgm_volume: float = 0.12,
    ken_burns_style: str = "auto",
    subtitle_style: str = "Creator Viral",
    status_callback = None
) -> Optional[Path]:
    """
    Renders an elite 9:16 vertical (1080x1920) YouTube Short video:
    - Extreme triggering hook pacing
    - 1.25x high-energy voice narration
    - Creator Viral centered subtitles (Hormozi / Top YouTuber style)
    - Dynamic Ken Burns documentary camera push-in
    - Ducked suspense/cinematic background music
    """
    try:
        from script_parser import extract_scenario_search
        from pixabay_api import search_assets, generate_ai_image
        from tts_engine import generate_human_voiceover, estimate_speech_duration
    except ImportError:
        try:
            from pixabay_api import search_assets
        except ImportError:
            pass

    short_id = short_data.get("id", "short_1")
    script_text = short_data.get("script", "")
    if not script_text.strip():
        return None

    raw_lines = [l.strip() for l in script_text.splitlines() if len(l.strip()) > 3]
    if not raw_lines:
        raw_lines = [s.strip() for s in re.split(r'(?<=[.!?])\s+', script_text) if len(s.strip()) > 3]

    target_w, target_h = 1080, 1920
    short_dir = job_dir / short_id
    short_dir.mkdir(parents=True, exist_ok=True)

    processed_clips = []

    for i, line in enumerate(raw_lines):
        sc_num = str(i + 1).zfill(2)
        if status_callback:
            status_callback(f"🎬 Rendering {short_data.get('title', short_id)} · Scene {i+1}/{len(raw_lines)}...")

        # 1. Voice narration at 1.25x speed
        voice_file = short_dir / f"voice_{sc_num}.mp3"
        voice_dur = generate_human_voiceover(line, voice_file, voice=voice, rate=rate)
        if voice_dur and voice_file.exists() and voice_file.stat().st_size > 500:
            scene_dur = round(max(1.8, voice_dur + 0.20), 2)
            audio_track = voice_file
        else:
            scene_dur = round(estimate_speech_duration(line, speed=1.25), 2)
            audio_track = None

        # 2. Visual asset search (vertical orientation preferred)
        kw_data = extract_scenario_search(line) if 'extract_scenario_search' in locals() else {"keyword": "cinematic dramatic view"}
        kw = kw_data.get("keyword", "cinematic dramatic")
        
        raw_media = None
        is_img = False

        if pixabay_key:
            results = search_assets(query=kw, key=pixabay_key, media_type="both", orientation="vertical", per_page=6, openai_key=openai_key)
            if not results:
                results = search_assets(query=kw, key=pixabay_key, media_type="both", orientation="all", per_page=6, openai_key=openai_key)
            
            if results:
                chosen = results[0]
                ext = ".jpg" if chosen.get("type") == "image" else ".mp4"
                try_dest = short_dir / f"raw_{sc_num}{ext}"
                if download_file(chosen.get("download", ""), try_dest) and try_dest.exists() and try_dest.stat().st_size > 1000:
                    raw_media = try_dest
                    is_img = (chosen.get("type") == "image")

        # Fallback AI visual
        if not raw_media or not raw_media.exists():
            ai_path = short_dir / f"raw_{sc_num}_ai.jpg"
            generate_ai_image(prompt=f"Vertical 9:16 mobile format dramatic scene: {line}", openai_key=openai_key, dest_path=ai_path)
            if ai_path.exists() and ai_path.stat().st_size > 500:
                raw_media = ai_path
                is_img = True

        # Ultimate fallback slide
        if not raw_media or not raw_media.exists():
            slide_path = short_dir / f"raw_{sc_num}_slide.jpg"
            create_fallback_slide(slide_path, width=target_w, height=target_h, title=short_data.get("hook_type", "YouTube Short"), text=line)
            raw_media = slide_path
            is_img = True

        # 3. Creator Viral centered subtitle overlay (9:16 vertical optimized)
        ov_path = short_dir / f"overlay_{sc_num}.png"
        create_overlay_image(
            width=target_w,
            height=target_h,
            scene_no=sc_num,
            output_png=ov_path,
            scene_text=line,
            show_badge=True,
            badge_style="Minimal (01)",
            badge_position="Top Right",
            show_subtitle=True,
            subtitle_style=subtitle_style
        )

        # 4. Process scene clip
        clip_path = short_dir / f"clip_{sc_num}.mp4"
        ok = process_scene_clip(
            media_path=raw_media,
            output_path=clip_path,
            target_w=target_w,
            target_h=target_h,
            duration=scene_dur,
            is_image=is_img,
            overlay_path=ov_path,
            audio_path=audio_track,
            fit_mode="cover",
            ken_burns_style=ken_burns_style,
            scene_index=i
        )

        if ok and clip_path.exists() and clip_path.stat().st_size > 0:
            processed_clips.append(clip_path)

    if not processed_clips:
        return None

    # Merge scenes
    raw_merged = short_dir / f"{short_id}_raw_merged.mp4"
    if not merge_clips_to_final_video(processed_clips, raw_merged):
        return None

    # Mix BGM if provided
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if bgm_path and bgm_path.exists():
        ok_bgm = add_background_music_to_video(
            video_path=raw_merged,
            bgm_path=bgm_path,
            output_path=output_path,
            bgm_volume=bgm_volume,
            fade_out_duration=1.5
        )
        if not ok_bgm or not output_path.exists():
            import shutil
            shutil.copy2(raw_merged, output_path)
    else:
        import shutil
        shutil.copy2(raw_merged, output_path)

    return output_path if output_path.exists() and output_path.stat().st_size > 0 else None


def render_shorts_package(
    shorts_list: List[Dict[str, Any]],
    output_dir: Path,
    job_dir: Path,
    pixabay_key: str = "",
    openai_key: str = "",
    voice: str = "hi-IN-MadhurNeural",
    rate: str = "+25%",
    bgm_path: Optional[Path] = None,
    bgm_volume: float = 0.12,
    ken_burns_style: str = "auto",
    subtitle_style: str = "Creator Viral",
    progress_callback = None
) -> List[Dict[str, Any]]:
    """
    Renders 3 to 4 complete YouTube Shorts in parallel/sequence and returns result metadata list.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    rendered_shorts = []
    total = len(shorts_list)

    for idx, s_data in enumerate(shorts_list):
        s_id = s_data.get("id", f"short_{idx+1}")
        out_p = output_dir / f"{s_id}_{int(time.time())}.mp4"
        
        if progress_callback:
            progress_callback(f"📱 [{idx+1}/{total}] Generating {s_data.get('title', s_id)}...", (idx) / total)

        res_path = render_single_short_video(
            short_data=s_data,
            output_path=out_p,
            job_dir=job_dir,
            pixabay_key=pixabay_key,
            openai_key=openai_key,
            voice=voice,
            rate=rate,
            bgm_path=bgm_path,
            bgm_volume=bgm_volume,
            ken_burns_style=ken_burns_style,
            subtitle_style=subtitle_style,
            status_callback=progress_callback
        )

        if res_path and res_path.exists():
            from tts_engine import get_audio_duration
            dur = get_audio_duration(res_path)
            rendered_shorts.append({
                "id": s_id,
                "title": s_data.get("title", f"Short #{idx+1}"),
                "hook_type": s_data.get("hook_type", "Pattern Interrupt"),
                "script": s_data.get("script", ""),
                "video_path": str(res_path),
                "duration": dur
            })

    if progress_callback:
        progress_callback("✅ All YouTube Shorts generated successfully!", 1.0)

    return rendered_shorts
