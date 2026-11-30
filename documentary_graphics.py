"""
documentary_graphics.py - High-Retention Documentary Graphics Generator
Creates crisp 1080p visual cards using Pillow (zero extra dependencies):
- Animated-ready Historical Timeline Cards (for Ken Burns zoom/pan)
- Archival Document Highlight Cards (classified/manuscript feel)
- Optional Map/Location Marker Graphics
"""

from pathlib import Path
from typing import Optional
from PIL import Image, ImageDraw

from video_engine import _get_system_font, _wrap_text


def create_timeline_card(
    output_path: Path,
    width: int = 1920,
    height: int = 1080,
    timeline_label: str = "HISTORICAL ERA",
    title: str = "Historical Event",
    subtitle_text: str = "",
    location_label: str = "",
) -> bool:
    """Creates a clean high-contrast documentary timeline card suitable for Ken Burns motion."""
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (width, height), (11, 18, 32))
        draw = ImageDraw.Draw(img)

        # Subtle gradient background
        for y in range(0, height, 4):
            ratio = y / max(1, height)
            draw.line(
                [(0, y), (width, y)],
                fill=(int(10 + 14 * ratio), int(16 + 20 * ratio), int(30 + 32 * ratio)),
                width=4,
            )

        # Subtle cartographic/blueprint grid
        step = max(60, width // 18)
        for gx in range(0, width, step):
            draw.line([(gx, 0), (gx, height)], fill=(28, 42, 68), width=1)
        for gy in range(0, height, step):
            draw.line([(0, gy), (width, gy)], fill=(28, 42, 68), width=1)

        scale = width / 1920.0
        f_era = _get_system_font(max(32, int(68 * scale)), bold=True, impact=True, text=timeline_label)
        f_title = _get_system_font(max(22, int(38 * scale)), bold=True, text=title)
        f_body = _get_system_font(max(18, int(28 * scale)), bold=False, text=subtitle_text)
        f_loc = _get_system_font(max(16, int(22 * scale)), bold=True, text=location_label)

        # Timeline horizontal axis
        axis_y = int(height * 0.36)
        margin_x = int(width * 0.10)
        draw.line([(margin_x, axis_y), (width - margin_x, axis_y)], fill=(245, 158, 11), width=max(3, int(5 * scale)))

        # Glowing timeline node
        cx = int(width * 0.22)
        r_outer = int(22 * scale)
        r_inner = int(10 * scale)
        draw.ellipse([cx - r_outer, axis_y - r_outer, cx + r_outer, axis_y + r_outer], fill=(15, 23, 42), outline=(250, 204, 21), width=max(3, int(4 * scale)))
        draw.ellipse([cx - r_inner, axis_y - r_inner, cx + r_inner, axis_y + r_inner], fill=(250, 204, 21))

        # Era label above node
        era_txt = (timeline_label or "TIMELINE").upper()
        draw.text((cx - r_outer, axis_y - int(96 * scale)), era_txt, font=f_era, fill=(250, 204, 21))

        if location_label:
            draw.text((width - margin_x - int(460 * scale), axis_y - int(55 * scale)), f"📍 {location_label[:38]}", font=f_loc, fill=(148, 163, 184))

        # Card body below axis
        card_top = axis_y + int(48 * scale)
        card_bottom = height - int(height * 0.16)
        draw.rounded_rectangle(
            [margin_x, card_top, width - margin_x, card_bottom],
            radius=int(20 * scale),
            fill=(18, 28, 48),
            outline=(56, 189, 248),
            width=max(2, int(2 * scale)),
        )

        tx = margin_x + int(42 * scale)
        ty = card_top + int(34 * scale)
        draw.text((tx, ty), title[:75], font=f_title, fill=(248, 250, 252))

        if subtitle_text:
            lines = _wrap_text(subtitle_text.strip(), f_body, (width - margin_x * 2) - int(84 * scale), draw)
            line_h = int(40 * scale)
            for idx, ln in enumerate(lines[:4]):
                draw.text((tx, ty + int(62 * scale) + idx * line_h), ln, font=f_body, fill=(203, 213, 225))

        img.save(output_path, "JPEG", quality=92)
        return output_path.exists() and output_path.stat().st_size > 0
    except Exception as e:
        print(f"Timeline card error: {e}")
        return False


def create_document_highlight_card(
    output_path: Path,
    width: int = 1920,
    height: int = 1080,
    header: str = "ARCHIVAL RECORD",
    excerpt: str = "",
) -> bool:
    """Creates a high-contrast archival document highlight card."""
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (width, height), (20, 18, 16))
        draw = ImageDraw.Draw(img)

        scale = width / 1920.0
        mx = int(width * 0.14)
        my = int(height * 0.14)
        # Warm parchment dossier sheet
        draw.rounded_rectangle(
            [mx, my, width - mx, height - my],
            radius=int(16 * scale),
            fill=(238, 229, 210),
            outline=(180, 150, 100),
            width=max(2, int(4 * scale)),
        )

        f_head = _get_system_font(max(20, int(34 * scale)), bold=True, text=header)
        f_body = _get_system_font(max(18, int(30 * scale)), bold=False, text=excerpt)

        tx = mx + int(56 * scale)
        ty = my + int(46 * scale)
        draw.rectangle([tx, ty, tx + int(340 * scale), ty + int(52 * scale)], fill=(153, 27, 27))
        draw.text((tx + int(16 * scale), ty + int(8 * scale)), header[:24].upper(), font=f_head, fill=(255, 255, 255))

        if excerpt:
            lines = _wrap_text(excerpt.strip(), f_body, (width - mx * 2) - int(112 * scale), draw)
            start_y = ty + int(90 * scale)
            line_h = int(48 * scale)
            for idx, ln in enumerate(lines[:6]):
                ly = start_y + idx * line_h
                if idx < 2:
                    # Documentary yellow marker highlight behind key opening lines
                    bbox = draw.textbbox((0, 0), ln, font=f_body)
                    lw = bbox[2] - bbox[0]
                    draw.rectangle([tx - 6, ly - 4, tx + lw + 8, ly + int(38 * scale)], fill=(253, 224, 71))
                draw.text((tx, ly), ln, font=f_body, fill=(28, 25, 23))

        img.save(output_path, "JPEG", quality=92)
        return output_path.exists() and output_path.stat().st_size > 0
    except Exception as e:
        print(f"Document highlight card error: {e}")
        return False
