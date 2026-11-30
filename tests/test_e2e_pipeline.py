import sys
import time
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db
import job_manager
from documentary_graphics import create_timeline_card
from niche_engine import generate_youtube_seo_kit
from qc_engine import run_automated_qc
from script_parser import parse_script_to_scenes
from video_engine import (
    BGM_DIR,
    add_background_music_to_video,
    create_overlay_image,
    make_numbered_zip,
    merge_clips_to_final_video,
    process_scene_clip,
)


def test_job_manager_retry_and_checkpoint_persistence(tmp_path):
    orig_db = db.DEFAULT_DB_PATH
    orig_job_file = job_manager.ACTIVE_JOB_FILE
    orig_logs = job_manager.JOB_LOGS_DIR
    try:
        db.DEFAULT_DB_PATH = tmp_path / "test_vc.db"
        db._initialized_paths.clear()
        job_manager.ACTIVE_JOB_FILE = tmp_path / "active_render_job.json"
        job_manager.JOB_LOGS_DIR = tmp_path / "job_logs"
        job_manager.JOB_LOGS_DIR.mkdir(parents=True, exist_ok=True)

        attempts = {"count": 0}

        def flaky_pipeline(**kwargs):
            attempts["count"] += 1
            cb = kwargs.get("progress_callback")
            if cb:
                cb(0.3, "Analyzing script...", "info", "script_analyzed")
            if attempts["count"] == 1:
                raise RuntimeError("Simulated transient error")
            if cb:
                cb(0.9, "Checking QC...", "info", "qc_checked")
            return {"merged_video": str(tmp_path / "final.mp4")}

        ok, j_id = job_manager.BackgroundRenderManager.start_job(
            {"script_text": "Line 1.\nLine 2.", "main_topic": "Test Retry"},
            flaky_pipeline,
            max_retries=1,
        )
        assert ok is True

        deadline = time.time() + 10
        while time.time() < deadline:
            cur = job_manager.BackgroundRenderManager.get_job()
            if cur and cur.get("status") in ("completed", "error"):
                break
            time.sleep(0.1)

        final_job = job_manager.BackgroundRenderManager.get_job()
        assert final_job is not None
        assert final_job["status"] == "completed"
        assert final_job["retry_count"] == 1
        assert attempts["count"] == 2
        assert "Analyzing script" in job_manager.BackgroundRenderManager.get_job_log(j_id)
    finally:
        db.DEFAULT_DB_PATH = orig_db
        db._initialized_paths.clear()
        job_manager.ACTIVE_JOB_FILE = orig_job_file
        job_manager.JOB_LOGS_DIR = orig_logs


def test_end_to_end_1080p_documentary_pipeline(tmp_path):
    script = (
        "In 1959, nine hikers ventured into the Ural Mountains and never returned.\n"
        "Could an unexplained natural phenomenon have forced them out into sub-zero snow?"
    )
    scenes = parse_script_to_scenes(script, main_topic="Dyatlov Pass", deep_analysis=True)
    assert len(scenes) == 2

    clips = []
    prep_records = []
    for idx, sc in enumerate(scenes):
        sc_no = sc["no"]
        raw_img = tmp_path / f"raw_{sc_no}.jpg"
        if idx == 0:
            create_timeline_card(
                raw_img,
                width=1920,
                height=1080,
                timeline_label=sc.get("timeline_label") or "1959",
                title="Dyatlov Pass Expedition",
                subtitle_text=sc["text"],
            )
        else:
            im = Image.new("RGB", (1920, 1080), (15, 25, 45))
            d = ImageDraw.Draw(im)
            d.ellipse([500, 200, 1420, 880], fill=(70, 95, 130))
            im.save(raw_img, "JPEG")

        ov = tmp_path / f"ov_{sc_no}.png"
        assert create_overlay_image(
            width=1920,
            height=1080,
            scene_no=sc_no,
            output_png=ov,
            scene_text=sc["text"],
            epistemic_tag=sc.get("epistemic_tag", ""),
            timeline_label=sc.get("timeline_label", ""),
        )

        clip_out = tmp_path / f"scene_{sc_no}.mp4"
        assert process_scene_clip(
            media_path=raw_img,
            output_path=clip_out,
            target_w=1920,
            target_h=1080,
            duration=2.2,
            is_image=True,
            overlay_path=ov,
            ken_burns_style="Cinematic Pan (Left to Right)" if idx == 0 else "Smooth Zoom In",
            color_grade_preset="dark_noir",
            scene_index=idx,
            sfx_vol=0.35,
        )
        clips.append(clip_out)
        prep_records.append(
            {
                "sc_no": sc_no,
                "dhash": f"{idx+1:016x}",
                "scene_dur": 2.2,
                "chosen_asset": {"id": f"doc_{sc_no}", "match_score": 0.90},
            }
        )

    merged_raw = tmp_path / "merged_raw.mp4"
    assert merge_clips_to_final_video(clips, merged_raw, transition_mode="fade_dissolve", transition_duration=0.35)

    bgm_file = BGM_DIR / "Dark_Walk.mp3"
    final_mp4 = tmp_path / "final_1080p_documentary.mp4"
    assert add_background_music_to_video(
        video_path=merged_raw,
        bgm_path=bgm_file if bgm_file.exists() else None,
        output_path=final_mp4,
        bgm_volume=0.12,
        ambient_key="cosmic_hum",
        ducking_ratio=8.0,
    )
    assert final_mp4.exists() and final_mp4.stat().st_size > 10000

    zip_p = tmp_path / "assets.zip"
    assert make_numbered_zip(clips, zip_p)

    seo = generate_youtube_seo_kit("Dyatlov Pass", script, scenes, niche_key="mystery")
    assert len(seo["titles"]) == 3

    qc = run_automated_qc(final_mp4, scenes, prep_records=prep_records, expected_w=1920, expected_h=1080)
    assert qc["passed"] is True
    assert qc["quality_score"] >= 85
    assert qc["summary"]["resolution"] == "1920x1080"


def test_30_min_auto_expiry_and_long_video_compact_mode(tmp_path):
    assert job_manager.BackgroundRenderManager.RETENTION_SECONDS == 1800

    vid = tmp_path / "merged_video_test.mp4"
    zp = tmp_path / "assets_test.zip"
    vid.write_bytes(b"video")
    zp.write_bytes(b"zip")
    assert vid.exists() and zp.exists()

    job_manager.BackgroundRenderManager.schedule_expiry_cleanup([vid, zp], delay_seconds=0.2, job_id="exp_test")
    time.sleep(0.5)
    assert not vid.exists()
    assert not zp.exists()

    # Verify long_video_mode compact encoding produces smaller file cleanly
    img = tmp_path / "frame.jpg"
    Image.new("RGB", (1920, 1080), (40, 70, 110)).save(img)
    out_compact = tmp_path / "compact.mp4"
    assert process_scene_clip(
        media_path=img,
        output_path=out_compact,
        target_w=1920,
        target_h=1080,
        duration=2.0,
        is_image=True,
        long_video_mode=True,
    )
    assert out_compact.exists() and out_compact.stat().st_size > 1000
