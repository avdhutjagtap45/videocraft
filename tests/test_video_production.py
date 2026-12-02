import sys
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from documentary_graphics import create_document_highlight_card, create_timeline_card
from video_engine import (
    BGM_DIR,
    COLOR_GRADE_CATALOG,
    add_background_music_to_video,
    create_overlay_image,
    create_timed_subtitle_overlays,
    merge_clips_to_final_video,
    process_scene_clip,
)


def test_documentary_graphics_and_overlays(tmp_path):
    t_card = tmp_path / "timeline.jpg"
    d_card = tmp_path / "doc.jpg"
    ov = tmp_path / "overlay.png"

    assert create_timeline_card(
        t_card,
        width=1280,
        height=720,
        timeline_label="1959",
        title="Dyatlov Pass Expedition",
        subtitle_text="Nine experienced hikers ventured into the Ural Mountains.",
        location_label="Ural Mountains",
    )
    assert t_card.exists() and t_card.stat().st_size > 1000

    assert create_document_highlight_card(
        d_card,
        width=1280,
        height=720,
        header="ARCHIVAL RECORD",
        excerpt="Engineers recorded unexplained electromagnetic pulses inside the chamber.",
    )
    assert d_card.exists() and d_card.stat().st_size > 1000

    assert create_overlay_image(
        width=1280,
        height=720,
        scene_no="01",
        output_png=ov,
        scene_text="Wait, what if everything you were taught about the Great Pyramid is wrong?",
        epistemic_tag="speculation",
        timeline_label="2560 BCE",
    )
    assert ov.exists() and ov.stat().st_size > 500

    for pos, style, scale in [
        ("Top", "🚫 Clean Floating (No Box + Bold Shadow)", 1.2),
        ("Center / Middle", "📜 Documentary Clean (Translucent Gold)", 0.85),
        ("Bottom", "🔥 Hormozi Viral Pop", 1.0),
    ]:
        p_ov = tmp_path / f"ov_{pos[:3]}.png"
        assert create_overlay_image(
            width=640,
            height=360,
            scene_no="02",
            output_png=p_ov,
            scene_text="Testing subtitle position and style.",
            subtitle_style=style,
            subtitle_position=pos,
            subtitle_scale=scale,
        )
        assert p_ov.exists() and p_ov.stat().st_size > 200


def test_1080p_clip_render_and_xfade_merge(tmp_path):
    img1 = tmp_path / "s1.jpg"
    img2 = tmp_path / "s2.jpg"
    Image.new("RGB", (1280, 720), (30, 60, 120)).save(img1)
    Image.new("RGB", (1280, 720), (120, 50, 30)).save(img2)

    ov1 = tmp_path / "ov1.png"
    create_overlay_image(1920, 1080, "01", ov1, scene_text="Scene one narration.")

    c1 = tmp_path / "clip1.mp4"
    c2 = tmp_path / "clip2.mp4"
    assert "ancient_gold" in COLOR_GRADE_CATALOG

    assert process_scene_clip(
        media_path=img1,
        output_path=c1,
        target_w=1920,
        target_h=1080,
        duration=2.0,
        is_image=True,
        overlay_path=ov1,
        ken_burns_style="Cinematic Pan (Left to Right)",
        color_grade_preset="ancient_gold",
        scene_index=0,
    )
    assert process_scene_clip(
        media_path=img2,
        output_path=c2,
        target_w=1920,
        target_h=1080,
        duration=2.0,
        is_image=True,
        ken_burns_style="Cinematic Pan (Right to Left)",
        color_grade_preset="ancient_gold",
        scene_index=1,
    )

    merged = tmp_path / "merged_xfade.mp4"
    assert merge_clips_to_final_video([c1, c2], merged, transition_mode="fade_dissolve", transition_duration=0.35)
    assert merged.exists() and merged.stat().st_size > 5000


def test_timed_subtitles_portrait_blur_and_smooth_cuts(tmp_path):
    portrait_img = tmp_path / "portrait_hist.jpg"
    Image.new("RGB", (600, 1200), (140, 110, 80)).save(portrait_img)

    base_ov, timed_list = create_timed_subtitle_overlays(
        width=1920,
        height=1080,
        scene_no="04",
        output_dir=tmp_path,
        scene_text="On first September nineteen thirty nine Germany invaded Poland changing history forever.",
        duration=4.5,
        show_badge=False,
        epistemic_tag="fact",
        timeline_label="1939",
    )
    assert base_ov is not None and base_ov.exists()
    assert len(timed_list) >= 2

    out_clip = tmp_path / "portrait_smooth.mp4"
    assert process_scene_clip(
        media_path=portrait_img,
        output_path=out_clip,
        target_w=1920,
        target_h=1080,
        duration=4.5,
        is_image=True,
        overlay_path=base_ov,
        timed_overlays=timed_list,
        shot_type="map_timeline",
        smooth_cuts=True,
        scene_index=3,
    )
    assert out_clip.exists() and out_clip.stat().st_size > 5000

    bgm = BGM_DIR / "Dark_Walk.mp3"
    mastered = tmp_path / "mastered.mp4"
    assert add_background_music_to_video(
        out_clip,
        bgm if bgm.exists() else None,
        mastered,
        bgm_volume=0.12,
        ambient_key="cosmic_hum",
    )
    assert mastered.exists() and mastered.stat().st_size > 5000
    from audio_qc import inspect_audio_levels
    levels = inspect_audio_levels(mastered)
    # Anti-clipping alimiter + loudnorm should keep true peak cleanly below -0.3 dB (never clipping at 0.0)
    assert levels["max_volume"] <= -0.3
    assert levels["clipping"] is False
