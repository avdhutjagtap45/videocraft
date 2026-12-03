import sys
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audio_qc import apply_pronunciation_guide, inspect_audio_levels, parse_pronunciation_glossary
from qc_engine import run_automated_qc
from tts_engine import compute_beat_prosody, format_speech_cadence, VOICE_CATALOG
from video_engine import create_overlay_image, process_scene_clip


def test_pronunciation_glossary_and_parsing():
    custom = parse_pronunciation_glossary("Raigad=Ray-gadh\nChhatrapati=Chha-tra-pa-ti")
    out = apply_pronunciation_guide(
        "The Voynich Manuscript and Raigad fort remain iconic.",
        use_default_historical=True,
        custom_glossary=custom,
    )
    assert "Voy-nitch" in out
    assert "Ray-gadh" in out


def test_automated_qc_passes_valid_1080p_video_and_flags_bad_scenes(tmp_path):
    img = tmp_path / "good.jpg"
    Image.new("RGB", (1280, 720), (45, 90, 150)).save(img)
    ov = tmp_path / "ov.png"
    create_overlay_image(1920, 1080, "01", ov, scene_text="Valid historical footage.")
    clip = tmp_path / "final.mp4"

    assert process_scene_clip(
        media_path=img,
        output_path=clip,
        target_w=1920,
        target_h=1080,
        duration=2.5,
        is_image=True,
        overlay_path=ov,
        scene_index=0,
        sfx_vol=0.35,
    )

    audio_stats = inspect_audio_levels(clip)
    assert audio_stats["silent"] is False

    report = run_automated_qc(
        video_path=clip,
        scenes=[
            {"no": "01", "text": "Valid historical footage.", "duration": 2.5},
            {"no": "02", "text": "Repeated scene text", "duration": 2.5},
        ],
        prep_records=[
            {"sc_no": "01", "dhash": "aaaa0000aaaa0000", "scene_dur": 2.5, "chosen_asset": {"id": "pix_1", "match_score": 0.85}},
            {"sc_no": "02", "dhash": "aaaa0000aaaa0000", "scene_dur": 2.5, "chosen_asset": {"id": "pix_1", "match_score": 0.20}},
        ],
        expected_w=1920,
        expected_h=1080,
    )
    assert report["summary"]["resolution"] == "1920x1080"
    assert report["summary"]["flagged_count"] == 1
    assert "repeated_asset_id" in report["flagged_scenes"][0]["flags"]
    assert "near_duplicate_visual" in report["flagged_scenes"][0]["flags"]


def test_human_voice_prosody_and_story_cadence():
    assert "en-US-SteffanNeural" in VOICE_CATALOG
    r_hook, p_hook = compute_beat_prosody("hook", "unknown", "+0%")
    r_twist, p_twist = compute_beat_prosody("twist", "disputed_theory", "+0%")
    assert r_hook == "+2%" and p_hook == "+1Hz"
    assert r_twist == "-4%" and p_twist == "-3Hz"
    formatted = format_speech_cadence("Germany invaded Poland however the allies responded later.")
    assert ", however" in formatted
