import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from script_intelligence import analyze_documentary_script
from script_parser import parse_script_to_scenes


def test_full_script_continuity_and_epistemic_tagging():
    lines = [
        "What if everything you knew about the Great Pyramid of Giza built in 2560 BCE was wrong?",
        "In 1993, engineers sent a robot inside the subterranean granite shaft and recorded strange copper pins.",
        "Some researchers claim the monument acted as a planetary wireless power grid.",
        "Inside these silent chambers, modern radar still reveals unexplained voids.",
    ]
    plan = analyze_documentary_script(lines, topic="Great Pyramid of Giza")
    assert len(plan.scenes) == 4
    assert plan.scenes[0].retention_beat == "hook"
    assert plan.scenes[0].epistemic_tag in ("speculation", "disputed_theory")
    assert plan.scenes[1].epistemic_tag == "fact"
    assert plan.scenes[1].timeline_label == "1993"
    assert plan.scenes[2].epistemic_tag in ("speculation", "disputed_theory")
    # Scene 4 ("these silent chambers") inherits historical context and topic queries
    assert any("Pyramid" in q or "Giza" in q for q in plan.scenes[3].search_queries)
    assert len({s.shot_type for s in plan.scenes}) >= 2


def test_parse_script_to_scenes_preserves_legacy_contract():
    script = (
        "In 1959, nine hikers entered the Ural Mountains.\n"
        "Could an unknown force have driven them out into the snow?"
    )
    scenes = parse_script_to_scenes(script, main_topic="Dyatlov Pass", deep_analysis=True)
    assert len(scenes) == 2
    for key in ("no", "text", "keyword", "scenario", "dalle_prompt", "type", "duration", "main_topic"):
        assert key in scenes[0]
    assert scenes[0]["epistemic_tag"] == "fact"
    assert scenes[1]["epistemic_tag"] in ("speculation", "disputed_theory")
    assert len(scenes[0]["search_queries"]) >= 1
