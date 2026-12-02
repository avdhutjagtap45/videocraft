import os
import sys
import time
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_pipeline import (
    QualitySelfRepairAgent,
    ScriptDirectorAgent,
    ViralHookAgent,
    VisualCuratorAgent,
)
from visual_matcher import compute_dhash, compute_sha256


def test_viral_hook_agent_upgrades_weak_greeting_without_inventing_facts():
    weak_script = (
        "Hello everyone!\n"
        "Today, I am going to talk about World War 2.\n"
        "It started on 1st September 1939 when Germany invaded Poland.\n"
        "In 1945, the war finally ended."
    )
    upgraded, report = ViralHookAgent.upgrade_script_with_hook(
        weak_script,
        main_topic="world war history",
        language="en-US",
        enabled=True,
        use_ai=False,
    )
    assert report["hook_added"] is True
    assert report["removed_greeting"] == "Hello everyone!"
    first_line = upgraded.splitlines()[0]
    assert "hello" not in first_line.lower()
    # Grounded in real script dates/facts (1939, 1945)
    assert "1939" in first_line or "1945" in first_line
    # Original content lines preserved
    assert "Today, I am going to talk about World War 2." in upgraded
    assert "In 1945, the war finally ended." in upgraded


def test_viral_hook_agent_keeps_strong_opening_and_supports_marathi():
    strong_script = (
        "Wait, what if everything you learned about the Pyramids in 1922 is wrong?\n"
        "Engineers found limestone blocks weighing tons."
    )
    unchanged, report_strong = ViralHookAgent.upgrade_script_with_hook(
        strong_script, main_topic="Pyramids", enabled=True, use_ai=False
    )
    assert report_strong["hook_added"] is False
    assert unchanged == strong_script

    mr_weak = (
        "नमस्कार मित्रांनो!\n"
        "आज आपण 1674 मधील छत्रपती शिवाजी महाराजांच्या राज्याभिषेकाची माहिती पाहणार आहोत."
    )
    mr_up, mr_rep = ViralHookAgent.upgrade_script_with_hook(
        mr_weak, main_topic="Chhatrapati Shivaji Maharaj", language="mr-IN", enabled=True, use_ai=False
    )
    assert mr_rep["hook_added"] is True
    assert "1674" in mr_up.splitlines()[0]


def test_script_director_agent_splits_dense_scenes_and_varies_shots():
    long_line = " ".join(["word"] * 50)
    scenes = [
        {"no": "01", "text": "Intro hook.", "duration": 3.0, "shot_type": "establishing", "media_pref": "both"},
        {"no": "02", "text": long_line, "duration": 16.0, "shot_type": "medium_context", "media_pref": "both"},
        {"no": "03", "text": "Next fact.", "duration": 4.0, "shot_type": "medium_context", "media_pref": "both"},
    ]
    refined, summary = ScriptDirectorAgent.review_and_refine_scenes(scenes, media_pref="invideo_mix")
    assert summary["split_count"] == 1
    assert len(refined) == 4
    assert refined[0]["no"] == "01"
    assert refined[0]["is_hook"] is True
    assert refined[0]["media_pref"] == "video"
    # Never 3 consecutive identical shot_types
    for i in range(2, len(refined)):
        assert not (
            refined[i]["shot_type"] == refined[i - 1]["shot_type"] == refined[i - 2]["shot_type"]
        )


def test_visual_curator_agent_retries_weak_scores():
    calls = []

    def fake_search(**kwargs):
        q = kwargs.get("query", "")
        calls.append(q)
        if len(calls) == 1:
            return [{"id": "weak_1", "match_score": 0.12, "type": "image"}]
        return [{"id": "strong_1", "match_score": 0.88, "type": "image"}]

    sc_item = {
        "no": "02",
        "text": "In 1939 Germany invaded Poland.",
        "keyword": "world war",
        "subject": "World War 1939",
        "entities": ["Germany", "Poland", "1939"],
        "media_pref": "both",
    }
    res, retried = VisualCuratorAgent.curate_scene_assets(
        search_fn=fake_search,
        sc_item=sc_item,
        pb_key="k",
        pexels_key="",
        ai_key="",
        main_topic="world war history",
        orient="horizontal",
    )
    assert retried is True
    assert len(calls) >= 2
    assert res[0]["id"] == "strong_1"


def test_quality_self_repair_agent_fixes_duplicate_before_encode(tmp_path):
    from PIL import ImageDraw

    img1 = tmp_path / "img1.jpg"
    img2 = tmp_path / "img2.jpg"
    im1 = Image.new("RGB", (64, 64), (20, 40, 80))
    ImageDraw.Draw(im1).rectangle([0, 0, 32, 64], fill=(240, 240, 240))
    im1.save(img1, "JPEG")

    im2 = Image.new("RGB", (64, 64), (200, 120, 30))
    ImageDraw.Draw(im2).ellipse([10, 10, 54, 54], fill=(10, 20, 40))
    im2.save(img2, "JPEG")

    sha1 = compute_sha256(img1)
    dh1 = compute_dhash(img1, is_image=True, temp_dir=tmp_path)

    prep_results = [
        {
            "index": 0,
            "sc": {"no": "01", "text": "Scene 1"},
            "sc_no": "01",
            "raw_path": img1,
            "is_img": True,
            "chosen_asset": {"id": "a1", "type": "image", "sha256": sha1, "dhash": dh1},
            "dhash": dh1,
        },
        {
            "index": 1,
            "sc": {"no": "02", "text": "Scene 2"},
            "sc_no": "02",
            "raw_path": img1,  # duplicate of Scene 1!
            "is_img": True,
            "chosen_asset": {"id": "a1_dup", "type": "image", "sha256": sha1, "dhash": dh1},
            "dhash": dh1,
        },
    ]

    scene_assets = {
        "02": [
            {"id": "a1_dup", "type": "image", "download": str(img1)},
            {"id": "a2_unique", "type": "image", "download": str(img2)},
        ]
    }

    def fake_dl(url: str, dest: Path) -> bool:
        dest.write_bytes(Path(url).read_bytes())
        return True

    fixed, summary = QualitySelfRepairAgent.repair_before_encode(
        prep_results=prep_results,
        scene_assets_dict=scene_assets,
        download_fn=fake_dl,
        sha_fn=compute_sha256,
        dhash_fn=compute_dhash,
        job_dir=tmp_path,
    )
    assert summary["repaired_duplicates"] == 1
    assert fixed[1]["chosen_asset"]["id"] == "a2_unique"
    assert fixed[1]["chosen_asset"]["sha256"] != sha1


def test_post_completion_30_min_timer_starts_only_after_completion(tmp_path):
    import job_manager

    orig_logs = job_manager.JOB_LOGS_DIR
    try:
        job_manager.JOB_LOGS_DIR = tmp_path / "job_logs"
        job_manager.JOB_LOGS_DIR.mkdir(parents=True, exist_ok=True)
        out_vid = tmp_path / "merged_video_done.mp4"
        out_vid.write_bytes(b"mp4bytes")
        # Simulate file written earlier before final touch (e.g. 40 mins old before completion timestamp)
        old_ts = time.time() - 2400
        os.utime(out_vid, (old_ts, old_ts))
        assert out_vid.stat().st_mtime < time.time() - 1800

        # Refresh completion timestamp right when job finishes, then start expiry timer
        os.utime(out_vid, None)
        assert (time.time() - out_vid.stat().st_mtime) < 5.0

        job_manager.BackgroundRenderManager.schedule_expiry_cleanup(
            [out_vid], delay_seconds=0.35, job_id="post_comp_test"
        )
        time.sleep(0.1)
        assert out_vid.exists()  # Still alive immediately after completion
        time.sleep(0.45)
        assert not out_vid.exists()  # Removed after expiry window finishes
    finally:
        job_manager.JOB_LOGS_DIR = orig_logs
