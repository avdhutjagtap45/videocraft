import sys
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from media_sources import enrich_asset_metadata, is_watermarked_or_junk
from visual_matcher import (
    compute_dhash,
    compute_sha256,
    hamming_distance,
    is_near_duplicate,
    score_candidate_match,
)


def test_watermark_and_metadata_enrichment():
    junk = {"download": "https://cdn.shutterstock.com/preview.jpg", "width": 1920, "height": 1080}
    assert is_watermarked_or_junk(junk) is True

    tiny = {"download": "https://example.com/a.jpg", "width": 200, "height": 150}
    assert is_watermarked_or_junk(tiny) is True

    valid = enrich_asset_metadata({"id": "nasa_1", "source": "NASA Image & Video Library", "download": "https://images.nasa.gov/1.jpg", "width": 1920, "height": 1080})
    assert "NASA Public Domain" in valid["license"]
    assert valid["attribution"]


def test_sha256_and_perceptual_dhash_deduplication(tmp_path):
    p1 = tmp_path / "img1.png"
    p2 = tmp_path / "img2.png"
    p3 = tmp_path / "img3.png"

    im1 = Image.new("RGB", (320, 180), (20, 40, 80))
    d1 = ImageDraw.Draw(im1)
    d1.rectangle([40, 40, 260, 140], fill=(240, 200, 60))
    im1.save(p1)

    # Near duplicate: slightly shifted brightness
    im2 = Image.new("RGB", (320, 180), (24, 44, 84))
    d2 = ImageDraw.Draw(im2)
    d2.rectangle([42, 42, 258, 138], fill=(235, 195, 65))
    im2.save(p2)

    # Visually distinct image
    im3 = Image.new("RGB", (320, 180), (220, 30, 30))
    d3 = ImageDraw.Draw(im3)
    d3.ellipse([10, 10, 100, 170], fill=(10, 20, 200))
    im3.save(p3)

    assert compute_sha256(p1) != compute_sha256(p2)
    h1 = compute_dhash(p1, is_image=True)
    h2 = compute_dhash(p2, is_image=True)
    h3 = compute_dhash(p3, is_image=True)
    assert h1 and h2 and h3
    assert is_near_duplicate(h2, {h1}, max_hamming_distance=8) is True
    assert hamming_distance(h1, h3) > 8


def test_contextual_match_scoring_rejects_anachronism():
    scene_spec = {
        "subject": "Great Pyramid limestone blocks",
        "environment": "desert ancient monument",
        "historical_period": "Ancient Era (2560 BCE)",
        "keyword": "ancient egypt pyramid",
    }
    good = {
        "source": "Wikimedia Commons",
        "tags": "Great Pyramid of Giza ancient desert monument",
        "width": 1920,
        "height": 1080,
    }
    bad = {
        "source": "Pixabay",
        "tags": "corporate office smartphone neon city",
        "width": 1920,
        "height": 1080,
    }
    s_good, _ = score_candidate_match(good, scene_spec, main_topic="Pyramids")
    s_bad, _ = score_candidate_match(bad, scene_spec, main_topic="Pyramids")
    assert s_good > 0.70
    assert s_bad < 0.30
