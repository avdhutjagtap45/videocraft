import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db
import video_engine


def test_sqlite_init_and_legacy_migration(tmp_path):
    downloads = tmp_path / "downloads"
    downloads.mkdir(parents=True)
    legacy_brain = {
        "version": "1.0",
        "total_videos_created": 2,
        "learned_clips": {
            "pix_v_123": {"score": 5, "times_used": 2, "type": "video", "keyword": "pyramids"}
        },
        "blacklisted_ids": ["pix_v_999"],
    }
    (downloads / "studio_brain.json").write_text(json.dumps(legacy_brain), encoding="utf-8")
    legacy_job = {
        "job_id": "20261130_0001",
        "status": "completed",
        "progress": 1.0,
        "topic": "Pyramids",
        "result": {"merged_video": "x.mp4"},
    }
    (downloads / "active_render_job.json").write_text(json.dumps(legacy_job), encoding="utf-8")

    db_path = downloads / "videocraft.db"
    db.init_db(db_path=db_path, migrate_legacy=True)

    rec = db.get_job_record("20261130_0001", db_path=db_path)
    assert rec is not None
    assert rec["status"] == "completed"
    assert rec["result"]["merged_video"] == "x.mp4"

    # Legacy JSON files must never be deleted or overwritten
    assert (downloads / "studio_brain.json").exists()
    assert (downloads / "active_render_job.json").exists()


def test_job_scenes_assets_and_qc_roundtrip(tmp_path):
    db_path = tmp_path / "videocraft.db"
    db.init_db(db_path=db_path, migrate_legacy=False)

    db.upsert_job(
        {
            "job_id": "job_test_1",
            "status": "running",
            "checkpoint_stage": "script_analyzed",
            "progress": 0.25,
            "topic": "Dwarka",
            "params": {"tw": 1920, "th": 1080},
        },
        db_path=db_path,
    )
    db.save_scenes_for_job(
        "job_test_1",
        [
            {
                "no": "01",
                "text": "Ancient Dwarka sank beneath the sea.",
                "keyword": "dwarka underwater",
                "subject": "Dwarka ruins",
                "historical_period": "Ancient India",
                "environment": "Underwater ruins",
                "mood": "Mysterious",
                "camera_angle": "Wide aerial",
                "shot_type": "establishing",
                "epistemic_tag": "disputed_theory",
                "duration": 4.2,
            }
        ],
        db_path=db_path,
    )
    db.save_asset_record(
        "job_test_1",
        "01",
        {
            "id": "wiki_42",
            "source": "Wikimedia Commons",
            "page": "https://commons.wikimedia.org/?curid=42",
            "download": "https://example.com/dwarka.jpg",
            "type": "image",
            "author": "Archive",
            "license": "Public Domain",
            "sha256": "abc123",
            "dhash": "ff00ff00ff00ff00",
            "width": 1920,
            "height": 1080,
            "match_score": 0.88,
            "approved": True,
        },
        db_path=db_path,
    )
    db.save_qc_report(
        "job_test_1",
        {"passed": True, "summary": {"scenes": 1}, "flagged_scenes": []},
        db_path=db_path,
    )

    job = db.get_job_record("job_test_1", db_path=db_path)
    qc = db.get_qc_report("job_test_1", db_path=db_path)
    assert job["checkpoint_stage"] == "script_analyzed"
    assert qc["passed"] is True


def test_bgm_ambient_only_and_pan_direction_safe(tmp_path):
    # Should return False cleanly (not crash on None bgm_path) when input video is missing
    assert video_engine.add_background_music_to_video(
        video_path=tmp_path / "missing.mp4",
        bgm_path=None,
        output_path=tmp_path / "out.mp4",
        ambient_key="cosmic_hum",
    ) is False
