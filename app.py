import audio_qc
from tests import test_audio_and_qc
from typing import Any, Dict, Optional
import subprocess
import io
import csv
import re
import time
import zipfile
from pathlib import Path
import requests
import streamlit as st
from concurrent.futures import ThreadPoolExecutor, as_completed
import db
from job_manager import BackgroundRenderManager
from studio_brain import StudioBrain

from script_parser import parse_script_to_scenes, SAMPLE_PRESETS
try:
    from script_parser import extract_scenario_search, calculate_content_duration, generate_creator_scripts_and_shorts
except ImportError:
    pass

import os
import shutil
DEFAULT_PIXABAY_KEY = os.environ.get("PIXABAY_API_KEY", "57909969-ce94fac88b6effdff830e1aff")
DEFAULT_PEXELS_KEY = os.environ.get("PEXELS_API_KEY", "")
DEFAULT_OPENAI_KEY = os.environ.get("OPENAI_API_KEY", "")

try:
    from pixabay_api import (
        search_assets,
        DEFAULT_PIXABAY_KEY,
        DEFAULT_PEXELS_KEY,
        DEFAULT_OPENAI_KEY,
        generate_ai_image,
        ensure_unique_selections,
        pick_unique_candidate
    )
except ImportError:
    try:
        from pixabay_api import search_assets
    except ImportError:
        pass
    try:
        from pixabay_api import generate_ai_image
    except ImportError:
        def generate_ai_image(prompt, openai_key=DEFAULT_OPENAI_KEY, dest_path=None, width=1280, height=720, **kwargs):
            return None


    try:
        from pixabay_api import ensure_unique_selections, pick_unique_candidate
    except ImportError:
        def pick_unique_candidate(candidates, used_ids):
            if not candidates:
                return -1, None
            for idx, c in enumerate(candidates):
                if c.get("id") not in used_ids:
                    return idx, c
            return 0, candidates[0]

        def ensure_unique_selections(scenes, scene_assets, selected_assets):
            return selected_assets
import inspect
import video_engine
import script_parser
import pixabay_api
import tts_engine
import niche_engine
from niche_engine import NICHE_CATALOG, generate_youtube_seo_kit, generate_youtube_thumbnail
import ai_script_writer
from ai_script_writer import generate_ai_script, translate_script_free



from video_engine import (
    download_file,
    create_overlay_image,
    create_timed_subtitle_overlays,
    create_fallback_slide,
    process_scene_clip,
    merge_clips_to_final_video,
    make_numbered_zip,
    get_ffmpeg_path,
    get_best_video_encoder,
    AMBIENT_CATALOG,
    COLOR_GRADE_CATALOG,
    BGM_CATALOG,
    BGM_DIR,
    add_background_music_to_video,
    render_single_short_video,
    render_shorts_package
)

def safe_process_scene_clip(**kwargs):
    """Safely executes process_scene_clip with supported parameters only."""
    sig = inspect.signature(video_engine.process_scene_clip)
    valid_args = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return video_engine.process_scene_clip(**valid_args)

try:
    from tts_engine import generate_human_voiceover, estimate_speech_duration, get_audio_duration, VOICE_CATALOG, DEFAULT_VOICE, synthesize_paragraph_story_voices
except ImportError:
    def synthesize_paragraph_story_voices(*args, **kwargs):
        return {}
    VOICE_CATALOG = {
        "hi-IN-MadhurNeural": "🇮🇳 Madhur (Hindi Male - Deep & Cinematic Storyteller)",
        "hi-IN-SwaraNeural": "🇮🇳 Swara (Hindi Female - Expressive & Clear Narration)",
        "en-IN-PrabhatNeural": "🇮🇳 Prabhat (Hinglish Male - Modern YouTube Creator)",
        "en-IN-NeerjaExpressiveNeural": "🇮🇳 Neerja (Hinglish Female - Ultra Expressive)",
        "mr-IN-ManoharNeural": "🚩 Manohar (Marathi Male - Deep & Realistic Storyteller)",
        "mr-IN-AarohiNeural": "🚩 Aarohi (Marathi Female - Natural & Clear Narration)",
        "en-US-ChristopherNeural": "🇺🇸 Christopher (Storyteller Male - Documentary / Mystery)",
        "en-US-JennyNeural": "🇺🇸 Jenny (Natural Crisp Female - Clean Narration)"
    }
    DEFAULT_VOICE = "hi-IN-MadhurNeural"
    def generate_human_voiceover(text, output_path, voice=DEFAULT_VOICE, rate="+25%", **kwargs):
        return None
    def estimate_speech_duration(text, speed=1.25, **kwargs):
        return 4.0
    def get_audio_duration(path, **kwargs):
        return 5.0



APP_DIR = Path(__file__).parent
DOWNLOADS_DIR = APP_DIR / "downloads"
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)

def remove_old_video_files(delete_current: bool = True):
    """
    Directly removes old generated videos, archives, and temporary job directories from disk.
    Called when the user clicks 'New Video' or starts generating a fresh video.
    Guarantees files are not permanently stored on disk once work is completed.
    Safely protects studio_brain.json, active_render_job.json, and system assets.
    """
    try:
        if not DOWNLOADS_DIR.exists():
            return 0

        active_job = BackgroundRenderManager.get_job()
        active_job_id = active_job.get("job_id") if (active_job and BackgroundRenderManager.is_running()) else None

        cur_vid = None
        cur_zip = None
        if not delete_current and hasattr(st, "session_state"):
            if st.session_state.get("merged_video"):
                try:
                    cur_vid = Path(st.session_state.merged_video).resolve()
                except Exception:
                    pass
            if st.session_state.get("assets_zip"):
                try:
                    cur_zip = Path(st.session_state.assets_zip).resolve()
                except Exception:
                    pass

        removed_count = 0
        for item in DOWNLOADS_DIR.iterdir():
            try:
                # System critical files that must NEVER be deleted
                if item.name in ("studio_brain.json", "active_render_job.json", "videocraft.db", "videocraft.db-wal", "videocraft.db-shm", "job_logs", "sfx", "ai_generated", ".gitkeep"):
                    continue

                # Never delete active render job in progress
                if active_job_id and active_job_id in item.name:
                    continue

                # Skip current video if delete_current is False
                if not delete_current:
                    if cur_vid and item.resolve() == cur_vid:
                        continue
                    if cur_zip and item.resolve() == cur_zip:
                        continue

                # Delete merged videos, asset archives, intermediate scene merges & uploaded BGM
                if item.is_file():
                    if (
                        item.name.startswith("merged_video_")
                        or item.name.startswith("assets_")
                        or item.name.startswith("scenes_merged_")
                        or item.name.startswith("upload_bgm_")
                        or item.name.startswith("csv_merged_")
                        or item.name.startswith("csv_assets_")
                    ):
                        item.unlink(missing_ok=True)
                        removed_count += 1
                        print(f"[Storage Cleanup] Removed video file: {item.name}")

                # Delete intermediate job directories
                elif item.is_dir():
                    if item.name.startswith("job_") or item.name.startswith("csv_job_"):
                        shutil.rmtree(item, ignore_errors=True)
                        removed_count += 1
                        print(f"[Storage Cleanup] Removed job folder: {item.name}")

            except Exception as e:
                print(f"[Storage Cleanup] Error removing {item.name}: {e}")
        return removed_count
    except Exception as ex:
        print(f"[Storage Cleanup] remove_old_video_files exception: {ex}")
        return 0

RETENTION_MINUTES = 30.0

def cleanup_storage_cache(max_age_minutes: float = RETENTION_MINUTES, max_folder_mb: float = 450.0):
    """
    Automatic 30-Minute Storage Manager:
    - Keeps generated videos & ZIPs for ONLY 30 minutes after completion, then removes them directly.
    - Protects only actively running render jobs, SQLite DB, studio_brain.json, and system assets.
    """
    try:
        if not DOWNLOADS_DIR.exists():
            return

        now = time.time()
        max_age_sec = max_age_minutes * 60.0
        protect_window_sec = max_age_sec

        active_job = BackgroundRenderManager.get_job()
        active_job_id = active_job.get("job_id") if (active_job and BackgroundRenderManager.is_running()) else None

        protected_names = {"studio_brain.json", "active_render_job.json", "videocraft.db", "videocraft.db-wal", "videocraft.db-shm", "job_logs", "sfx", "ai_generated", ".gitkeep"}

        items = []
        total_bytes = 0

        for item in DOWNLOADS_DIR.iterdir():
            try:
                mtime = item.stat().st_mtime
                if item.is_dir():
                    sz = sum(f.stat().st_size for f in item.rglob('*') if f.is_file())
                else:
                    sz = item.stat().st_size
                items.append((item, mtime, sz))
                total_bytes += sz
            except Exception:
                continue

        # Rule 1: Directly purge generated videos, zips, and old temp folders older than 30 minutes
        remaining_items = []
        for item, mtime, sz in items:
            if (
                item.name in protected_names
                or (active_job_id and active_job_id in item.name)
                or (active_job_id and item.is_dir() and item.name.startswith("job_"))
            ):
                remaining_items.append((item, mtime, sz))
                continue

            age = now - mtime
            if age > max_age_sec:
                try:
                    if item.is_dir():
                        shutil.rmtree(item, ignore_errors=True)
                    else:
                        item.unlink(missing_ok=True)
                    total_bytes -= sz
                except Exception:
                    pass
            else:
                remaining_items.append((item, mtime, sz))

        # Rule 2: If total folder size exceeds max_folder_mb, purge oldest unprotected items
        max_bytes = max_folder_mb * 1024 * 1024
        if total_bytes > max_bytes:
            remaining_items.sort(key=lambda x: x[1])
            for item, mtime, sz in remaining_items:
                if item.name in protected_names or (active_job_id and active_job_id in item.name):
                    continue
                if (now - mtime) < 120 and item.name.startswith("merged_video_"):
                    continue
                if total_bytes <= (max_bytes * 0.7):
                    break
                try:
                    if item.is_dir():
                        shutil.rmtree(item, ignore_errors=True)
                    else:
                        item.unlink(missing_ok=True)
                    total_bytes -= sz
                except Exception:
                    pass
    except Exception as e:
        print(f"Storage cleanup exception: {e}")

# Run automatic cleanup on app start
cleanup_storage_cache()

# Page configuration
st.set_page_config(
    page_title="VideoCraft Pro Studio · AI Video Engine",
    page_icon="🎬",
    layout="wide",
    initial_sidebar_state="auto"
)

# Mobile PWA & Responsive Viewport Meta Tags
st.markdown("""
<head>
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
    <meta name="mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-status-bar-style" content="default">
    <meta name="theme-color" content="#2563EB">
</head>
""", unsafe_allow_html=True)

# Custom Modern Minimalist Creator Studio CSS
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap');

    /* Global Typography & Light Canvas */
    html, body, [class*="css"], .stApp {
        font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, sans-serif !important;
        background-color: #F8FAFC !important;
        color: #0F172A !important;
    }

    /* Ambient Clean Light Background */
    .stApp {
        background: radial-gradient(ellipse 80% 50% at 50% -10%, rgba(37, 99, 235, 0.03) 0%, transparent 60%), #F8FAFC !important;
    }

    /* Minimalist Light Sidebar */
    section[data-testid="stSidebar"] {
        background-color: #FFFFFF !important;
        border-right: 1px solid #E2E8F0 !important;
        box-shadow: none !important;
    }
    section[data-testid="stSidebar"] hr {
        border-color: #F1F5F9 !important;
        margin: 1rem 0 !important;
    }

    /* Minimalist Brand Card */
    .sidebar-brand-card {
        display: flex;
        align-items: center;
        gap: 10px;
        padding: 12px 14px;
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 12px;
        margin-bottom: 14px;
    }
    .sidebar-brand-icon {
        font-size: 1.35rem;
    }
    .sidebar-brand-title {
        font-size: 0.96rem;
        font-weight: 800;
        letter-spacing: -0.02em;
        color: #0F172A;
        line-height: 1.2;
    }
    .sidebar-brand-subtitle {
        font-size: 0.68rem;
        color: #64748B;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.04em;
    }

    /* Clean Card Surfaces */
    .studio-card {
        background: #FFFFFF !important;
        border: 1px solid #E2E8F0 !important;
        border-radius: 12px !important;
        padding: 18px 20px !important;
        margin-bottom: 16px !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.02) !important;
    }

    /* Section Headings */
    .section-title {
        font-size: 1.05rem;
        font-weight: 700;
        color: #0F172A;
        margin-bottom: 10px;
        display: flex;
        align-items: center;
        gap: 8px;
    }
    .section-badge {
        font-size: 0.7rem;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 999px;
        background: #EFF6FF;
        color: #2563EB;
        border: 1px solid #DBEAFE;
    }

    /* Modern VideoCraft Studio Buttons */
    div.stButton > button[kind="primary"] {
        background: linear-gradient(135deg, #4F46E5 0%, #7C3AED 100%) !important;
        color: #FFFFFF !important;
        border: none !important;
        border-radius: 12px !important;
        font-weight: 700 !important;
        font-size: 1.02rem !important;
        letter-spacing: 0.01em !important;
        padding: 0.72rem 1.8rem !important;
        box-shadow: 0 4px 14px rgba(79, 70, 229, 0.35) !important;
        transition: all 0.2s cubic-bezier(0.16, 1, 0.3, 1) !important;
    }
    div.stButton > button[kind="primary"]:hover {
        opacity: 0.96 !important;
        transform: translateY(-2px) !important;
        box-shadow: 0 6px 20px rgba(79, 70, 229, 0.45) !important;
    }
    div.stButton > button[kind="secondary"] {
        background: #FFFFFF !important;
        color: #334155 !important;
        border: 1px solid #CBD5E1 !important;
        border-radius: 12px !important;
        font-weight: 700 !important;
        font-size: 0.95rem !important;
        padding: 0.72rem 1.4rem !important;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04) !important;
        transition: all 0.15s ease !important;
    }
    div.stButton > button[kind="secondary"]:hover {
        background: #F8FAFC !important;
        border-color: #94A3B8 !important;
        color: #0F172A !important;
    }

    /* Studio Form Inputs & Textarea */
    div[data-baseweb="input"], div[data-baseweb="textarea"], div[data-baseweb="select"] {
        background-color: #FFFFFF !important;
        border-radius: 10px !important;
        border: 1px solid #E2E8F0 !important;
        color: #0F172A !important;
        font-size: 0.92rem !important;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.02) !important;
        transition: all 0.15s ease !important;
    }
    div[data-baseweb="input"]:focus-within, div[data-baseweb="textarea"]:focus-within {
        border-color: #6366F1 !important;
        box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.12) !important;
    }

    /* Studio Main Card Surrounding Script Form */
    div[class*="st-key-main_studio_card"], .videocraft-studio-card {
        background: #FFFFFF !important;
        border: 1px solid #E2E8F0 !important;
        border-radius: 16px !important;
        padding: 24px 26px !important;
        box-shadow: 0 4px 20px -2px rgba(0, 0, 0, 0.04) !important;
        margin-top: 10px !important;
        margin-bottom: 24px !important;
    }

    /* Popover text links */
    div[data-testid="stPopover"] > button {
        background: transparent !important;
        border: none !important;
        color: #4F46E5 !important;
        font-size: 0.82rem !important;
        font-weight: 700 !important;
        padding: 2px 6px !important;
        box-shadow: none !important;
    }
    div[data-testid="stPopover"] > button:hover {
        background: #EEF2FF !important;
        color: #4338CA !important;
        border-radius: 6px !important;
    }

    /* Feature Pills */
    .feat-pill {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 6px 14px;
        background: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 8px;
        font-size: 0.8rem;
        font-weight: 600;
        color: #475569;
    }
    .feat-tag-hd {
        background: #4F46E5;
        color: #FFFFFF;
        font-size: 0.62rem;
        font-weight: 800;
        padding: 1px 5px;
        border-radius: 4px;
        letter-spacing: 0.04em;
    }

    /* Minimalist Expanders */
    div[data-testid="stExpander"] {
        background: #FFFFFF !important;
        border: 1px solid #E2E8F0 !important;
        border-radius: 10px !important;
        margin-bottom: 10px !important;
        box-shadow: none !important;
    }
    div[data-testid="stExpander"] summary {
        font-weight: 600 !important;
        font-size: 0.88rem !important;
        color: #1E293B !important;
    }

    /* Streamlit Underline Tabs */
    .stTabs [data-baseweb="tab-list"] {
        background: transparent !important;
        border-bottom: 1.5px solid #E2E8F0 !important;
        padding: 0 !important;
        gap: 24px !important;
        margin-bottom: 14px !important;
    }
    .stTabs [data-baseweb="tab"] {
        background: transparent !important;
        border: none !important;
        border-bottom: 2.5px solid transparent !important;
        padding: 10px 4px !important;
        font-weight: 600 !important;
        font-size: 0.95rem !important;
        color: #64748B !important;
        transition: all 0.15s ease !important;
    }
    .stTabs [aria-selected="true"] {
        color: #4F46E5 !important;
        border-bottom: 2.5px solid #4F46E5 !important;
        font-weight: 700 !important;
    }

    /* Progress Bar */
    div[data-testid="stProgress"] > div > div > div > div {
        background: linear-gradient(90deg, #4F46E5, #10B981) !important;
        border-radius: 6px !important;
    }

    /* Video Frame */
    div[data-testid="stVideo"] {
        border-radius: 12px;
        overflow: hidden;
        border: 1px solid #E2E8F0;
        box-shadow: 0 2px 10px rgba(0, 0, 0, 0.04);
    }

    /* Chips */
    .chip {
        display: inline-block;
        padding: 2px 8px;
        border-radius: 5px;
        font-size: 0.72rem;
        font-weight: 700;
        margin-right: 4px;
        margin-bottom: 4px;
    }
    .chip-match {
        background: #ECFDF5;
        color: #047857;
        border: 1px solid #A7F3D0;
    }
    .chip-conflict {
        background: #FFFBEB;
        color: #B45309;
        border: 1px solid #FCD34D;
    }

    /* Timeline & Storyboard (Clean & Uncluttered) */
    .timeline-container {
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 10px;
        padding: 14px;
        margin-bottom: 16px;
    }
    .timeline-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        margin-bottom: 10px;
    }
    .timeline-title {
        font-size: 0.82rem;
        font-weight: 700;
        color: #1E293B;
    }
    .timeline-track-title {
        font-size: 0.7rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: #64748B;
        margin-bottom: 6px;
    }
    .timeline-track {
        display: flex;
        gap: 6px;
        overflow-x: auto;
        padding-bottom: 4px;
    }
    .timeline-clip {
        flex: 1;
        min-width: 140px;
        background: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 6px;
        padding: 6px 8px;
        display: flex;
        flex-direction: column;
        gap: 3px;
    }
    .timeline-clip-top {
        display: flex;
        align-items: center;
        justify-content: space-between;
    }
    .timeline-clip-label {
        font-size: 0.72rem;
        font-weight: 700;
        color: #0F172A;
    }
    .timeline-clip-dur {
        font-size: 0.68rem;
        font-weight: 700;
        color: #2563EB;
        background: #EFF6FF;
        padding: 1px 5px;
        border-radius: 4px;
    }
    .timeline-clip-text {
        font-size: 0.7rem;
        color: #64748B;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }

    .asset-card-wrapper {
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 8px;
        padding: 8px;
        margin-bottom: 10px;
    }
    .asset-card-selected {
        border: 1.5px solid #2563EB !important;
        background: #F8FAFC !important;
    }

    /* Stepper */
    .stepper-container {
        display: flex;
        align-items: center;
        gap: 6px;
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 10px;
        padding: 8px 14px;
        margin-bottom: 18px;
        overflow-x: auto;
    }
    .step-item {
        display: flex;
        align-items: center;
        gap: 6px;
        font-size: 0.78rem;
        font-weight: 600;
        color: #64748B;
        padding: 4px 10px;
        border-radius: 6px;
        white-space: nowrap;
    }
    .step-num {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 20px;
        height: 20px;
        border-radius: 50%;
        background: #F1F5F9;
        color: #64748B;
        font-size: 0.72rem;
        font-weight: 700;
    }
    .step-item.active {
        color: #2563EB;
        background: #EFF6FF;
    }
    .step-item.active .step-num {
        background: #2563EB;
        color: #FFFFFF;
    }
    .step-item.completed {
        color: #059669;
        background: #ECFDF5;
    }
    .step-item.completed .step-num {
        background: #10B981;
        color: #FFFFFF;
    }
    .step-arrow {
        color: #CBD5E1;
        font-size: 0.72rem;
    }

    /* Responsive Mobile Adjustments */
    @media (max-width: 768px) {
        .block-container {
            padding-top: 1rem !important;
            padding-bottom: 2rem !important;
            padding-left: 0.75rem !important;
            padding-right: 0.75rem !important;
        }
        div.stButton > button {
            min-height: 42px !important;
        }
    }
</style>
""", unsafe_allow_html=True)

# Helper functions
def slugify(text: str) -> str:
    return (re.sub(r'[^A-Za-z0-9]+', '_', str(text)).strip('_') or 'asset')[:50]

def _streamlit_supports_callable_download() -> bool:
    """Checks if installed Streamlit supports deferred callable `data` in st.download_button (>= 1.52.0)."""
    try:
        parts = [int(p) for p in re.findall(r"\d+", str(getattr(st, "__version__", "0.0")))[:2]]
        return tuple(parts) >= (1, 52)
    except Exception:
        return False

def render_file_download_button(
    file_path: Path,
    label: str,
    file_name: str,
    mime: str,
    key: str,
    button_type: str = "secondary",
    use_container_width: bool = True,
):
    """
    Safely renders st.download_button across Streamlit versions:
    - Uses deferred callable streaming on Streamlit >= 1.52.0 (zero RAM on render).
    - Falls back to buffered file context manager on Streamlit < 1.52.0 (prevents Invalid binary data format crash).
    """
    if not file_path or not file_path.exists():
        return
    if _streamlit_supports_callable_download():
        def _stream_file(p: Path = file_path):
            return open(p, "rb")

        st.download_button(
            label=label,
            data=_stream_file,
            file_name=file_name,
            mime=mime,
            type=button_type,
            key=key,
            use_container_width=use_container_width,
        )
    else:
        with open(file_path, "rb") as _f:
            st.download_button(
                label=label,
                data=_f,
                file_name=file_name,
                mime=mime,
                type=button_type,
                key=key,
                use_container_width=use_container_width,
            )

def safe_search_assets(
    query: str,
    key: str = DEFAULT_PIXABAY_KEY,
    media_type: str = "both",
    orientation: str = "horizontal",
    per_page: int = 15,
    sentence: str = "",
    openai_key: str = DEFAULT_OPENAI_KEY,
    dalle_prompt: str = "",
    main_topic: str = "",
    is_first_3_mins: bool = False,
    pexels_key: str = "",
    search_queries: Optional[list] = None,
    scene_spec: Optional[Dict[str, Any]] = None,
    enable_nasa: bool = True,
    enable_archive: bool = True,
    **kwargs
):
    try:
        return search_assets(
            query=query,
            key=key,
            media_type=media_type,
            orientation=orientation,
            per_page=per_page,
            sentence=sentence,
            openai_key=openai_key,
            dalle_prompt=dalle_prompt,
            main_topic=main_topic,
            is_first_3_mins=is_first_3_mins,
            pexels_key=pexels_key,
            search_queries=search_queries,
            scene_spec=scene_spec,
            enable_nasa=enable_nasa,
            enable_archive=enable_archive,
            **kwargs
        )
    except TypeError:
        return search_assets(query=query, key=key, media_type=media_type, orientation=orientation, per_page=per_page)

def render_pipeline_stepper(current_stage: int):
    """Renders clean light responsive 5-step workflow tracker."""
    steps = [
        ("1", "📝 Script & Storyboard", 1),
        ("2", "🎬 Timeline & Durations", 2),
        ("3", "🔍 Asset Selector", 3),
        ("4", "⚡ Render Engine", 4),
        ("5", "📥 Final Export", 5)
    ]
    html_parts = ['<div class="stepper-container">']
    for idx, (num, label, step_val) in enumerate(steps):
        if step_val < current_stage:
            cls = "step-item completed"
            icon = "✓"
        elif step_val == current_stage:
            cls = "step-item active"
            icon = num
        else:
            cls = "step-item"
            icon = num
        html_parts.append(f'<div class="{cls}"><span class="step-num">{icon}</span><span>{label}</span></div>')
        if idx < len(steps) - 1:
            html_parts.append('<span class="step-arrow">➔</span>')
    html_parts.append('</div>')
    st.markdown("".join(html_parts), unsafe_allow_html=True)

# -------------------------------------------------------------
# 🔒 STUDIO SECURITY & PIN ACCESS CONTROL
# -------------------------------------------------------------
STUDIO_ACCESS_PIN = os.environ.get("STUDIO_PIN", "Harshad")

if "studio_authenticated" not in st.session_state:
    st.session_state.studio_authenticated = False

def render_pin_lock_screen():
    st.write("")
    st.write("")
    col_l1, col_l2, col_l3 = st.columns([1, 1.2, 1])
    with col_l2:
        st.markdown("""
        <div style="background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 16px; padding: 28px 24px 20px 24px; text-align: center; margin-bottom: 12px; box-shadow: 0 1px 3px rgba(0,0,0,0.02);">
            <div style="font-size: 2rem; margin-bottom: 8px;">🔒</div>
            <div style="font-size: 1.25rem; font-weight: 800; color: #0F172A; letter-spacing: -0.02em;">VideoCraft Studio</div>
            <div style="font-size: 0.78rem; color: #64748B; margin-top: 2px;">Enter 4-digit PIN to access the studio</div>
        </div>
        """, unsafe_allow_html=True)

        with st.form("studio_pin_form", clear_on_submit=False):
            pin_val = st.text_input(
                "Security PIN",
                type="password",
                placeholder="Enter PIN (e.g. 0808)...",
                max_chars=12,
                key="studio_pin_box",
                label_visibility="collapsed"
            )
            unlock_clicked = st.form_submit_button("🔓 Unlock Studio", type="primary", use_container_width=True)
            if unlock_clicked:
                if pin_val.strip() == STUDIO_ACCESS_PIN:
                    st.session_state.studio_authenticated = True
                    st.session_state.pin_error = False
                    st.rerun()
                else:
                    st.session_state.pin_error = True

        if st.session_state.get("pin_error"):
            st.error("❌ Incorrect PIN. Access Denied.")

if not st.session_state.studio_authenticated:
    render_pin_lock_screen()
    st.stop()

# Video Ratio / Orientation Global Initialization
cur_ratio = st.session_state.get("select_video_ratio", "16:9 Landscape (YouTube)")
if "9:16" in cur_ratio:
    target_w, target_h = 1080, 1920
    orientation = "vertical"
elif "1:1" in cur_ratio:
    target_w, target_h = 1080, 1080
    orientation = "all"
else:
    target_w, target_h = 1920, 1080
    orientation = "horizontal"

# --- MINIMALIST SIDEBAR ---
with st.sidebar:
    st.markdown("""
    <div style="display: flex; align-items: center; justify-content: space-between; padding: 12px 14px; background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px; margin-bottom: 14px; box-shadow: 0 1px 3px rgba(0,0,0,0.02);">
        <div style="display: flex; align-items: center; gap: 10px;">
            <div style="background: #1E1B4B; color: #FFFFFF; width: 34px; height: 34px; border-radius: 8px; display: flex; align-items: center; justify-content: center; font-size: 1.15rem; box-shadow: 0 2px 6px rgba(30,27,75,0.18);">🎬</div>
            <div>
                <div style="font-size: 1.02rem; font-weight: 800; color: #0F172A; line-height: 1.2; letter-spacing: -0.02em;">VideoCraft</div>
                <div style="font-size: 0.65rem; color: #6366F1; font-weight: 700; letter-spacing: 0.05em;">STUDIO PRO</div>
            </div>
        </div>
        <span style="font-size: 0.68rem; color: #059669; background: #ECFDF5; border: 1px solid #A7F3D0; padding: 2px 8px; border-radius: 999px; font-weight: 700;">● Active</span>
    </div>
    """, unsafe_allow_html=True)

    best_enc, _, gpu_label = get_best_video_encoder()
    st.markdown(f"""
    <div style="background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 10px; padding: 8px 12px; margin-bottom: 12px; display: flex; align-items: center; justify-content: space-between;">
        <span style="font-size: 0.73rem; color: #475569; font-weight: 700;">Rendering Engine</span>
        <span style="font-size: 0.70rem; color: #4F46E5; background: #EEF2FF; border: 1px solid #C7D2FE; padding: 2px 8px; border-radius: 999px; font-weight: 700;">{gpu_label}</span>
    </div>
    <div style="font-size: 0.72rem; font-weight: 800; color: #94A3B8; letter-spacing: 0.08em; text-transform: uppercase; margin: 4px 0 8px 0;">AUDIO & ATMOSPHERE</div>
    """, unsafe_allow_html=True)

    # Background Music
    bgm_options = list(BGM_CATALOG.keys()) + ["custom_upload"]
    selected_bgm_key = st.selectbox(
        "🎵 Background Music",
        options=bgm_options,
        format_func=lambda k: "📁 Upload Custom (.mp3)" if k == "custom_upload" else BGM_CATALOG.get(k, {}).get("name", k),
        index=0
    )
    custom_bgm_file = None
    if selected_bgm_key == "custom_upload":
        custom_bgm_file = st.file_uploader("Upload MP3 Track", type=["mp3", "wav"])

    bgm_volume = st.slider(
        "Music Volume",
        min_value=0.02,
        max_value=0.40,
        value=BGM_CATALOG.get(selected_bgm_key, {}).get("default_volume", 0.12),
        step=0.01,
        format="%.2f",
        disabled=(selected_bgm_key == "none")
    )

    ambient_options = list(AMBIENT_CATALOG.keys())
    selected_ambient_key = st.selectbox(
        "🌌 Atmospheric Ambience Layer",
        options=ambient_options,
        format_func=lambda k: AMBIENT_CATALOG.get(k, {}).get("name", k),
        index=0,
        help="Subtle background sound layer (Rain, Cosmic Hum, Clock Ticking) that gives documentary videos high sensory retention."
    )

    sfx_volume = st.slider(
        "🔊 Transition SFX Volume (Whoosh & Boom)",
        min_value=0.0,
        max_value=0.80,
        value=0.35,
        step=0.05,
        format="%.2f",
        help="Volume of cinematic whoosh transitions and Scene 1 hero boom."
    )

    # Advanced Settings in Clean Collapsed Expanders
    with st.expander("⚡ Pacing & Speech Speed", expanded=False):
        speed_mode = st.selectbox(
            "Speech Pace",
            options=[
                "1.00x Natural Human Storyteller (Recommended)",
                "1.15x Energetic YouTube Pace",
                "1.25x Fast & Punchy (Viral)",
                "0.90x Deep & Dramatic Documentary"
            ],
            index=0
        )
        if "1.15x" in speed_mode:
            speed_multiplier = 1.15
            tts_rate_str = "+15%"
        elif "1.25x" in speed_mode:
            speed_multiplier = 1.25
            tts_rate_str = "+25%"
        elif "0.90x" in speed_mode:
            speed_multiplier = 0.90
            tts_rate_str = "-10%"
        else:
            speed_multiplier = 1.0
            tts_rate_str = "+0%"

        pause_buffer = st.slider(
            "Pause Buffer (s)",
            min_value=0.10,
            max_value=0.60,
            value=0.20,
            step=0.05
        )
        pacing_mode = "audio_driven"
        default_duration = 3.5
        enable_voiceover = True

    with st.expander("🎨 Scene Badges", expanded=False):
        burn_badge = st.checkbox("Burn Scene Number Badge", value=True)
        badge_style = st.selectbox("Badge Style", ["Pill (#01)", "Scene Name (Scene 01)", "Minimal (01)"])
        badge_position = st.selectbox("Badge Position", ["Top Left", "Top Right", "Bottom Left", "Bottom Right"])

    # Internal motion & framing engine managed automatically (no manual zoom/pan clutter)
    ken_burns_style = "Dynamic Auto (Rotate Zoom & Pan)"
    fit_mode = "cover"

    with st.expander("🎞️ Documentary Pro Studio (Color & Transitions)", expanded=False):
        grade_keys = list(COLOR_GRADE_CATALOG.keys())
        color_grade_preset = st.selectbox(
            "Documentary Color Grade",
            options=grade_keys,
            format_func=lambda k: COLOR_GRADE_CATALOG[k]["name"],
            index=0,
        )
        transition_mode = st.selectbox(
            "Scene Transitions",
            options=["smooth_cuts", "none", "fade_dissolve"],
            format_func=lambda x: (
                "🎞️ Smooth Cinema Cuts (Fast & 20-min Cloud-Safe)"
                if x == "smooth_cuts"
                else ("⚡ Instant Hard Cut (Fastest)" if x == "none" else "🎬 Smooth Dissolve Crossfade (Chunked xfade)")
            ),
            index=0,
        )
        show_epistemic_badges = st.checkbox("Show Timeline / Theory Badges", value=True, help="Adds subtle era & disputed-theory badges on documentary scenes.")
        pronunciation_glossary_raw = st.text_area(
            "Pronunciation Guide (Optional)",
            value="",
            height=68,
            placeholder="One per line: Name=Pronunciation\nRaigad=Ray-gadh",
            help="Optional phonetic hints for historical or regional names.",
        )

    # Managed internally for optimal audio/visual balance & Cloud safety
    ducking_ratio = 8.0
    enable_documentary_graphics = True
    enable_nasa = True
    enable_archive = True

    with st.expander("🔑 API Credentials & Media Sources", expanded=False):
        pixabay_key = st.text_input(
            "Pixabay API Key",
            value=DEFAULT_PIXABAY_KEY,
            type="password"
        )
        pexels_key = st.text_input(
            "Pexels API Key (Free 4K Cinema B-Roll)",
            value=DEFAULT_PEXELS_KEY,
            type="password",
            help="Free API key from pexels.com/api - unlocks cinematic 4K B-Roll footage"
        )
        openai_key = st.text_input(
            "OpenAI API Key (DALL-E Visuals & Studio HD Voice)",
            value=DEFAULT_OPENAI_KEY,
            type="password",
            help="Unlocks OpenAI DALL-E image generation and ultra-realistic Onyx/Echo HD voices"
        )
        elevenlabs_key = st.text_input(
            "ElevenLabs API Key (Optional Pro Voice)",
            value=os.environ.get("ELEVENLABS_API_KEY", ""),
            type="password",
            help="Unlocks 100% human studio narration with natural breathing and emotion"
        )
        st.markdown("""
        <div style="font-size: 0.73rem; color: #475569; background: #F1F5F9; padding: 8px 10px; border-radius: 6px; margin-top: 6px;">
            <b>🏛️ 100% Free Stock Engines Active:</b><br/>
            • <b>Pixabay:</b> 1080p Royalty-Free Videos & Photos<br/>
            • <b>Wikimedia Commons:</b> Real Public-Domain History, Monuments & Art (No Key Required)<br/>
            • <b>FLUX 8K AI:</b> Photorealistic Midjourney-grade scenes (100% Free & Unlimited)<br/>
            <i>⚠️ Note: Shutterstock free API is not used because it places giant watermarks across videos and images.</i>
        </div>
        """, unsafe_allow_html=True)

    st.markdown("""
    <div style="display: flex; align-items: center; justify-content: space-between; padding: 10px 12px; background: #FFFBEB; border: 1px solid #FDE68A; border-radius: 10px; margin-top: 14px; margin-bottom: 12px;">
        <div style="display: flex; align-items: center; gap: 8px;">
            <span style="font-size: 1.15rem;">👑</span>
            <div>
                <div style="font-size: 0.84rem; font-weight: 800; color: #92400E;">Studio Pro</div>
                <div style="font-size: 0.68rem; color: #B45309; font-weight: 600;">All features unlocked</div>
            </div>
        </div>
        <span style="color: #92400E; font-size: 0.9rem; font-weight: 700;">›</span>
    </div>
    """, unsafe_allow_html=True)

    col_sb1, col_sb2 = st.columns(2)
    with col_sb1:
        if st.button("🔒 Lock", help="Lock studio session", use_container_width=True, key="btn_sidebar_lock"):
            st.session_state.studio_authenticated = False
            st.rerun()
    with col_sb2:
        if st.button("🔄 Reset", help="Clear all studio state", use_container_width=True, key="btn_sidebar_reset"):
            for k in list(st.session_state.keys()):
                if k != "studio_authenticated":
                    st.session_state.pop(k, None)
            st.rerun()


# Voice Model Selection Modal Dialog
if hasattr(st, "dialog"):
    @st.dialog("🎙️ Choose Script Speech Model & Voice Narrator")
    def open_voice_selection_dialog():
        st.markdown("""
        <div style="font-size:0.86rem; color:#475569; margin-bottom:14px; line-height:1.4;">
            Select an AI voice narrator model for your script. Listen to a live sample before confirming!
        </div>
        """, unsafe_allow_html=True)

        lang_tab1, lang_tab2, lang_tab3 = st.tabs(["🇮🇳 Hindi & Hinglish", "🚩 Marathi (मराठी)", "🇺🇸 English Voices"])

        with lang_tab1:
            hindi_voices = {k: v for k, v in VOICE_CATALOG.items() if "hi-IN" in k or "en-IN" in k}
            curr_v = st.session_state.get("selected_voice", DEFAULT_VOICE)
            h_idx = list(hindi_voices.keys()).index(curr_v) if curr_v in hindi_voices else 0
            h_choice = st.radio(
                "Select Hindi / Hinglish Voice Model:",
                options=list(hindi_voices.keys()),
                format_func=lambda k: hindi_voices[k],
                index=h_idx,
                key="dialog_hindi_voice"
            )
            col_dh1, col_dh2 = st.columns(2)
            with col_dh1:
                if st.button("🎧 Listen Sample", key="dialog_btn_h_sample", use_container_width=True):
                    sample_p = DOWNLOADS_DIR / f"sample_{h_choice}.mp3"
                    with st.spinner("Synthesizing Hindi sample..."):
                        dur = generate_human_voiceover("Namaste dosto. Yeh human voiceover aapke YouTube video ke liye ready hai.", sample_p, voice=h_choice)
                        if sample_p.exists():
                            st.audio(str(sample_p), format="audio/mp3")
            with col_dh2:
                if st.button("✅ Apply Voice", type="primary", key="btn_apply_hindi", use_container_width=True):
                    st.session_state.selected_voice = h_choice
                    st.success(f"Selected: {VOICE_CATALOG.get(h_choice, h_choice)}!")
                    st.rerun()

        with lang_tab2:
            marathi_voices = {k: v for k, v in VOICE_CATALOG.items() if "mr-IN" in k}
            curr_v = st.session_state.get("selected_voice", DEFAULT_VOICE)
            m_idx = list(marathi_voices.keys()).index(curr_v) if curr_v in marathi_voices else 0
            m_choice = st.radio(
                "Select Marathi Voice Model (मराठी आवाज):",
                options=list(marathi_voices.keys()),
                format_func=lambda k: marathi_voices[k],
                index=m_idx,
                key="dialog_marathi_voice"
            )
            col_dm1, col_dm2 = st.columns(2)
            with col_dm1:
                if st.button("🎧 Listen Marathi Sample", key="dialog_btn_m_sample", use_container_width=True):
                    sample_p = DOWNLOADS_DIR / f"sample_{m_choice}.mp3"
                    with st.spinner("Synthesizing Marathi sample..."):
                        dur = generate_human_voiceover("नमस्कार मित्रांनो. हे व्हॉईसओव्हर तुमच्या युट्यूब व्हिडिओसाठी तयार आहे.", sample_p, voice=m_choice)
                        if sample_p.exists():
                            st.audio(str(sample_p), format="audio/mp3")
            with col_dm2:
                if st.button("✅ Apply Marathi Voice", type="primary", key="btn_apply_marathi", use_container_width=True):
                    st.session_state.selected_voice = m_choice
                    st.success(f"Selected: {VOICE_CATALOG.get(m_choice, m_choice)}!")
                    st.rerun()

        with lang_tab3:
            eng_voices = {k: v for k, v in VOICE_CATALOG.items() if "en-US" in k or "en-GB" in k}
            curr_v = st.session_state.get("selected_voice", DEFAULT_VOICE)
            e_idx = list(eng_voices.keys()).index(curr_v) if curr_v in eng_voices else 0
            e_choice = st.radio(
                "Select English Voice Model:",
                options=list(eng_voices.keys()),
                format_func=lambda k: eng_voices[k],
                index=e_idx,
                key="dialog_eng_voice"
            )
            col_de1, col_de2 = st.columns(2)
            with col_de1:
                if st.button("🎧 Listen English Sample", key="dialog_btn_e_sample", use_container_width=True):
                    sample_p = DOWNLOADS_DIR / f"sample_{e_choice}.mp3"
                    with st.spinner("Synthesizing English sample..."):
                        dur = generate_human_voiceover("Hello creator. This realistic human voiceover is ready for your YouTube video.", sample_p, voice=e_choice)
                        if sample_p.exists():
                            st.audio(str(sample_p), format="audio/mp3")
            with col_de2:
                if st.button("✅ Apply English Voice", type="primary", key="btn_apply_eng", use_container_width=True):
                    st.session_state.selected_voice = e_choice
                    st.success(f"Selected: {VOICE_CATALOG.get(e_choice, e_choice)}!")
                    st.rerun()
def render_preview_scene_1(params: Dict[str, Any]) -> Optional[Path]:
    """
    Renders an ultra-fast 3-second preview of Scene 1:
    - Verifies voiceover, typography, subtitle outlines, and dynamic motion
    - Completes in ~3-4 seconds with hardware GPU acceleration
    """
    try:
        script_text = params.get("script_text", "").strip()
        if not script_text:
            return None

        scenes = parse_script_to_scenes(
            script_text,
            default_duration=3.5,
            default_media=params.get("media_pref", "both"),
            speed=params.get("speed_mult", 1.0),
            main_topic=params.get("main_topic", "")
        )
        if not scenes:
            return None

        sc = scenes[0]
        preview_dest = DOWNLOADS_DIR / "preview_scene_1.mp4"
        job_dir = DOWNLOADS_DIR / f"preview_job_{int(time.time()*1000)}"
        job_dir.mkdir(parents=True, exist_ok=True)

        tw = params.get("tw", 1920)
        th = params.get("th", 1080)
        topic = params.get("main_topic") or sc.get("keyword", "scene")

        # 1. Voice
        voice_f = job_dir / "preview_voice.mp3"
        voice_dur = generate_human_voiceover(
            sc["text"],
            voice_f,
            voice=params.get("voice_name", DEFAULT_VOICE),
            rate=params.get("tts_rate", "+0%"),
            openai_key=params.get("ai_key", ""),
            elevenlabs_key=params.get("eleven_key", "")
        )
        scene_dur = round(max(2.5, (voice_dur + 0.3) if voice_dur else 3.5), 2)
        audio_track = voice_f if (voice_dur and voice_f.exists() and voice_f.stat().st_size > 500) else None

        # 2. Visual
        cand_list = safe_search_assets(
            query=sc.get("keyword", topic),
            key=params.get("pb_key", DEFAULT_PIXABAY_KEY),
            media_type=params.get("media_pref", "both"),
            orientation=params.get("orient", "horizontal"),
            per_page=5,
            sentence=sc.get("text", ""),
            openai_key=params.get("ai_key", ""),
            main_topic=topic,
            pexels_key=params.get("pexels_key", "")
        )
        raw_media = None
        is_img = False
        if cand_list:
            chosen = cand_list[0]
            ext = ".jpg" if chosen.get("type") == "image" else ".mp4"
            try_media = job_dir / f"preview_media{ext}"
            if download_file(chosen.get("download", ""), try_media) and try_media.exists() and try_media.stat().st_size > 1000:
                raw_media = try_media
                is_img = (chosen.get("type") == "image")

        if not raw_media or not raw_media.exists():
            slide_p = job_dir / "preview_slide.jpg"
            create_fallback_slide(
                slide_p,
                width=tw,
                height=th,
                title=f"Scene 01: {sc.get('keyword', topic).title()}",
                text=sc.get('text', '')
            )
            raw_media = slide_p
            is_img = True

        # 3. Subtitle overlay
        ov_p = job_dir / "preview_overlay.png"
        create_overlay_image(
            width=tw,
            height=th,
            scene_no="01",
            output_png=ov_p,
            scene_text=sc.get("text", "") if params.get("b_subs", True) else None,
            show_badge=params.get("b_badge", True),
            badge_style=params.get("b_style", "Pill (#01)"),
            badge_position=params.get("b_pos", "Top Left"),
            show_subtitle=params.get("b_subs", True),
            subtitle_style=params.get("sub_style", "🔥 Hormozi Viral Pop (Bold Impact + Neon Yellow/Cyan)"),
            subtitle_position=params.get("sub_pos", "Bottom"),
            subtitle_scale=params.get("sub_scale", 1.0),
        )

        # 4. Render Clip
        ok = safe_process_scene_clip(
            media_path=raw_media,
            output_path=preview_dest,
            target_w=tw,
            target_h=th,
            duration=scene_dur,
            is_image=is_img,
            overlay_path=ov_p,
            audio_path=audio_track,
            fit_mode=params.get("fit_m", "cover"),
            ken_burns_style=params.get("kb_style", "auto"),
            scene_index=0,
            color_grade_preset=params.get("color_grade_preset", "cinematic_standard"),
            sfx_vol=params.get("sfx_vol", 0.35)
        )
        try:
            shutil.rmtree(job_dir, ignore_errors=True)
        except Exception:
            pass

        if ok and preview_dest.exists() and preview_dest.stat().st_size > 0:
            return preview_dest
    except Exception as e:
        print(f"Preview render caught exception: {e}")
    return None

def run_full_auto_video_pipeline(
    script_text: str,
    main_topic: str,
    media_pref: str,
    speed_mult: float,
    tts_rate: str,
    voice_name: str,
    do_voice: bool,
    pb_key: str,
    ai_key: str,
    tw: int,
    th: int,
    orient: str,
    fit_m: str,
    kb_style: str,
    b_badge: bool,
    b_style: str,
    b_pos: str,
    b_subs: bool,
    sub_style: str,
    p_buffer: float,
    bgm_k: str,
    custom_bgm,
    bgm_vol: float,
    niche_k: str,
    sfx_vol: float = 0.35,
    sub_pos: str = "Bottom",
    sub_scale: float = 1.0,
    status_container=None,
    render_bar=None,
    existing_scenes=None,
    existing_scene_assets=None,
    existing_selected_assets=None,
    progress_callback=None,
    cancel_event=None,
    eleven_key: str = "",
    pexels_key: str = "",
    ambient_k: str = "none",
    color_grade_preset: str = "cinematic_standard",
    transition_mode: str = "none",
    ducking_ratio: float = 8.0,
    enable_documentary_graphics: bool = True,
    show_epistemic_badges: bool = False,
    pronunciation_glossary: Optional[Dict[str, str]] = None,
    enable_nasa: bool = True,
    enable_archive: bool = True,
    auto_viral_hook: bool = True,
    enable_expert_agents: bool = True,
    custom_voice_path: Optional[str] = None,
    job_id: Optional[str] = None,
    **kwargs
):
    """
    Automates complete end-to-end documentary video production in background:
    1. Contextual full-script analysis into scenes & shots
    2. Parallel discovery across Pixabay, Pexels, Wikimedia, NASA, Internet Archive & FLUX AI
    3. Deduplication (SHA-256 + dHash), narration synthesis, pronunciation & overlays
    4. Resource-bounded 1080p encoding with consistent color grading
    5. Merge (with optional dissolve), ducked BGM mix, and Automated QC Gate
    6. Numbered assets ZIP, SQLite records & Dynamic YouTube SEO Kit
    """
    def notify(pct, msg, state="info", stage=None):
        if progress_callback:
            try:
                progress_callback(pct, msg, state, stage)
            except TypeError:
                try:
                    progress_callback(pct, msg, state)
                except Exception:
                    pass
            except Exception:
                pass
        if status_container:
            try:
                if state == "error":
                    status_container.error(msg)
                elif state == "success":
                    status_container.success(msg)
                else:
                    status_container.info(msg)
            except Exception:
                pass
        if render_bar and pct is not None:
            try:
                render_bar.progress(min(1.0, max(0.0, float(pct))))
            except Exception:
                pass

    if cancel_event and cancel_event.is_set():
        notify(None, "⚠️ Video generation cancelled by user.", state="error")
        return None

    cleanup_storage_cache()
    active_job_id = job_id or time.strftime('%Y%m%d_%H%M%S')
    job_timestamp = active_job_id
    job_dir = DOWNLOADS_DIR / f"job_{job_timestamp}"
    job_dir.mkdir(parents=True, exist_ok=True)

    from agent_pipeline import (
        QualitySelfRepairAgent,
        ScriptDirectorAgent,
        ViralHookAgent,
        VisualCuratorAgent,
    )

    hook_report: Dict[str, Any] = {"enabled": auto_viral_hook, "hook_added": False}
    effective_script_text = script_text

    # 0. STEP 0 AGENT: VIRAL HOOK STRATEGIST (Cold-Open Hook Discovery & Upgrade)
    if not existing_scenes and auto_viral_hook:
        notify(0.03, "⚡ [0/4] Viral Hook Agent scanning script for high-retention cold open...")
        effective_script_text, hook_report = ViralHookAgent.upgrade_script_with_hook(
            script_text=script_text,
            main_topic=main_topic,
            language=voice_name,
            enabled=True,
            use_ai=True,
        )
        if hook_report.get("hook_added"):
            notify(0.04, f"🔥 Viral Hook added at start: \"{hook_report.get('hook_line', '')}\"")

    # 1. SCENES (+ Script Director Expert Agent)
    if existing_scenes:
        scenes = existing_scenes
    else:
        notify(0.06, "📝 [1/4] Analyzing script into story scenes...")
        scenes = parse_script_to_scenes(
            effective_script_text,
            default_duration=3.5,
            default_media=media_pref,
            speed=speed_mult,
            main_topic=main_topic
        )
    if not scenes:
        notify(None, "❌ Failed to parse script into scenes.", state="error")
        return None

    director_summary: Dict[str, Any] = {}
    if enable_expert_agents and not existing_scenes:
        scenes, director_summary = ScriptDirectorAgent.review_and_refine_scenes(
            scenes,
            main_topic=main_topic,
            media_pref=media_pref,
        )

    try:
        db.save_scenes_for_job(active_job_id, scenes)
    except Exception:
        pass
    notify(0.10, f"🧠 [1/4] Script Director Agent prepared {len(scenes)} balanced scenes.", stage="script_analyzed")

    # 🧠 Studio Brain: Optimize Scene 1 Opening Hook for maximum retention
    if scenes:
        try:
            enhanced_hook_kw, hook_tip = StudioBrain.optimize_hook_scene(
                scene_text=scenes[0].get('text', ''),
                current_keyword=scenes[0].get('keyword', main_topic)
            )
            scenes[0]['keyword'] = enhanced_hook_kw
            scenes[0]['media_pref'] = 'video'  # Opening hook is always high-motion video
            if hook_tip:
                notify(None, hook_tip, state="info")
        except Exception as brain_err:
            print(f"Hook optimization notice: {brain_err}")

    if cancel_event and cancel_event.is_set():
        notify(None, "⚠️ Video generation cancelled by user.", state="error")
        return None

    # 2. ASSET SEARCH & SELECTION (100% in Background)
    if existing_scene_assets and existing_selected_assets:
        scene_assets_dict = existing_scene_assets
        selected_assets_dict = existing_selected_assets
    else:
        notify(0.15, f"🔍 [2/4] Finding unique 1080p clips & AI visuals for {len(scenes)} scenes in parallel...")

        def _search_worker(item):
            idx, sc_item = item
            m_type_to_search = sc_item.get('media_pref', 'both')
            topic_to_use = sc_item.get('main_topic') or sc_item.get('hook_topic') or main_topic

            # 🎨 100% Custom AI Visuals Mode: Try FLUX AI first, seamlessly fall back to real stock/archive images if rate-limited
            if m_type_to_search == "ai_flux":
                prompt_text = sc_item.get('dalle_prompt') or (f"Cinematic photorealistic 8k view of {topic_to_use}: {sc_item['text']}" if topic_to_use else sc_item['text'])
                ai_asset = generate_ai_image(
                    prompt=prompt_text,
                    openai_key=ai_key,
                    width=tw,
                    height=th
                )
                if ai_asset:
                    return idx, sc_item, [ai_asset]
                m_type_to_search = "image"

            if enable_expert_agents:
                res, _retried = VisualCuratorAgent.curate_scene_assets(
                    search_fn=safe_search_assets,
                    sc_item=sc_item,
                    pb_key=pb_key,
                    pexels_key=pexels_key,
                    ai_key=ai_key,
                    main_topic=topic_to_use,
                    orient=orient,
                    enable_nasa=enable_nasa,
                    enable_archive=enable_archive,
                )
            else:
                res = safe_search_assets(
                    query=sc_item.get('contextual_query') or sc_item['keyword'],
                    key=pb_key,
                    media_type=m_type_to_search,
                    orientation=orient,
                    per_page=15,
                    sentence=sc_item['text'],
                    openai_key=ai_key,
                    dalle_prompt=sc_item.get('dalle_prompt', ''),
                    main_topic=topic_to_use,
                    is_first_3_mins=sc_item.get('is_first_3_mins', False),
                    pexels_key=pexels_key,
                    # pyrefly: ignore[unexpected-keyword]
                    search_queries=sc_item.get('search_queries'),
                    # pyrefly: ignore[unexpected-keyword]
                    scene_spec=sc_item,
                    # pyrefly: ignore[unexpected-keyword]
                    enable_nasa=enable_nasa,
                    # pyrefly: ignore[unexpected-keyword]
                    enable_archive=enable_archive,
                )
            if not res and m_type_to_search not in ["both", "video"]:
                res = safe_search_assets(
                    query=sc_item['keyword'],
                    key=pb_key,
                    media_type="both",
                    orientation=orient,
                    per_page=15,
                    sentence=sc_item['text'],
                    openai_key=ai_key,
                    dalle_prompt=sc_item.get('dalle_prompt', ''),
                    main_topic=topic_to_use,
                    is_first_3_mins=sc_item.get('is_first_3_mins', False),
                    pexels_key=pexels_key,
                    # pyrefly: ignore[unexpected-keyword]
                    search_queries=sc_item.get('search_queries'),
                    # pyrefly: ignore[unexpected-keyword]
                    scene_spec=sc_item,
                    # pyrefly: ignore[unexpected-keyword]
                    enable_nasa=enable_nasa,
                    # pyrefly: ignore[unexpected-keyword]
                    enable_archive=enable_archive,
                )
            if not res:
                prompt_text = sc_item.get('dalle_prompt') or (f"Cinematic photorealistic 8k view of {topic_to_use}: {sc_item['text']}" if topic_to_use else sc_item['text'])
                ai_asset = generate_ai_image(
                    prompt=prompt_text,
                    openai_key=ai_key,
                    width=tw,
                    height=th
                )
                if ai_asset:
                    res = [ai_asset]
            return idx, sc_item, (res or [])

        search_items = list(enumerate(scenes))
        total_s = len(search_items)
        completed_results = []
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = {executor.submit(_search_worker, item): item[0] for item in search_items}
            done_count = 0
            for fut in as_completed(futures):
                if cancel_event and cancel_event.is_set():
                    notify(None, "⚠️ Video generation cancelled by user.", state="error")
                    return None
                try:
                    completed_results.append(fut.result())
                except Exception as search_err:
                    orig_idx = futures[fut]
                    print(f"Search worker error for scene {orig_idx + 1}: {search_err}")
                    fallback_sc = scenes[orig_idx]
                    fallback_res = []
                    try:
                        fallback_res = search_assets(
                            query=fallback_sc.get('keyword') or main_topic or 'documentary',
                            key=pb_key,
                            media_type=fallback_sc.get('media_pref', 'both'),
                            orientation=orient,
                            per_page=10,
                            main_topic=main_topic,
                            pexels_key=pexels_key,
                        )
                    except Exception:
                        pass
                    completed_results.append((orig_idx, fallback_sc, fallback_res))
                done_count += 1
                notify(0.15 + (done_count / total_s) * 0.15, f"🔍 Finding visual assets ({done_count}/{total_s})...")

        completed_results.sort(key=lambda x: x[0])
        scene_assets_dict = {}
        selected_assets_dict = {}
        used_asset_ids = set()
        for idx, sc, results in completed_results:
            scene_assets_dict[sc['no']] = results
            pick_idx, chosen_asset = pick_unique_candidate(results, used_asset_ids)
            if chosen_asset:
                used_asset_ids.add(chosen_asset.get('id'))
                sc['duration'] = round(float(sc.get('duration', estimate_speech_duration(sc['text'], speed=speed_mult))), 1)
            selected_assets_dict[sc['no']] = max(0, pick_idx)

        # Override with any custom Director Re-rolled visuals
        if existing_selected_assets and isinstance(existing_selected_assets, dict):
            for sc_k, custom_cand in existing_selected_assets.items():
                if custom_cand and isinstance(custom_cand, dict):
                    scene_assets_dict[sc_k] = [custom_cand] + scene_assets_dict.get(sc_k, [])
                    selected_assets_dict[sc_k] = 0


    total_scenes = len(scenes)
    notify(0.32, "🔍 Visual assets scored & deduplicated.", stage="assets_discovered")

    # 3. PHASE 1: PRE-FETCH (Media + Story-Flow Voiceover + Overlays + Hashing)
    notify(0.35, "🎙️ [3/4] Synthesizing natural storytelling voice & visuals...")

    has_custom_voice_file = bool(custom_voice_path and Path(custom_voice_path).exists() and Path(custom_voice_path).stat().st_size > 1000)
    if has_custom_voice_file:
        # Proportionally map scene durations to user's own real recorded voiceover
        cust_total_dur = max(float(total_scenes * 2.0), get_audio_duration(Path(custom_voice_path)))
        word_counts = [max(3, len((s.get("text") or "").split())) for s in scenes]
        total_wc = max(1, sum(word_counts))
        for sc_u, wc in zip(scenes, word_counts):
            sc_u["duration"] = round(max(1.8, cust_total_dur * (wc / total_wc)), 2)

    pre_synthesized_voices: Dict[str, Any] = {}
    if do_voice and not has_custom_voice_file:
        try:
            pre_synthesized_voices = synthesize_paragraph_story_voices(
                scenes=scenes,
                output_dir=job_dir,
                voice=voice_name,
                rate=tts_rate,
                elevenlabs_key=eleven_key,
                openai_key=ai_key,
                pronunciation_glossary=pronunciation_glossary,
                group_size=3,
            )
        except Exception as para_err:
            print(f"Paragraph TTS notice (using per-scene fallback): {para_err}")

    from visual_matcher import compute_dhash, compute_sha256
    from documentary_graphics import create_document_highlight_card, create_timeline_card

    def _prep_single_scene(idx_scene):
        i, sc = idx_scene
        sc_no = sc['no']
        assets = scene_assets_dict.get(sc_no, [])
        candidate_queue = []
        sel_idx = selected_assets_dict.get(sc_no, 0)
        if assets:
            primary_asset = assets[min(sel_idx, len(assets) - 1)]
            candidate_queue.append(primary_asset)
            for a_idx, a in enumerate(assets):
                if a_idx != min(sel_idx, len(assets) - 1):
                    candidate_queue.append(a)

        raw_path = None
        chosen_asset = None
        for c_idx, cand in enumerate(candidate_queue):
            ext = ".jpg" if cand.get('type') == 'image' else ".mp4"
            safe_slug = slugify(sc.get('keyword', 'asset'))
            try_filename = f"raw_{sc_no}_{c_idx}_{safe_slug}{ext}"
            try_path = job_dir / try_filename
            dl_url = cand.get('download', '')
            if dl_url and download_file(dl_url, try_path) and try_path.exists() and try_path.stat().st_size > 1000:
                raw_path = try_path
                chosen_asset = cand
                break
            # Fallback CDN link for Open Web images if primary origin blocks hotlinking
            fb_url = cand.get('fallback_download', '')
            if fb_url and download_file(fb_url, try_path) and try_path.exists() and try_path.stat().st_size > 1000:
                raw_path = try_path
                chosen_asset = cand
                break

        # Fallback Tier 1: Broad Real Media Recovery (prevents fallback text slides when stock/archive media exists)
        if not raw_path or not raw_path.exists():
            broad_queries = []
            if sc.get("subject"):
                broad_queries.append(str(sc.get("subject")).strip())
            if main_topic and main_topic.lower() not in ("cinematic documentary", "youtube_video", "untitled"):
                broad_queries.append(main_topic.strip())
            if sc.get("keyword"):
                broad_queries.append(str(sc.get("keyword")).strip())

            for bq in broad_queries[:2]:
                if not bq:
                    continue
                try:
                    broad_cands = safe_search_assets(
                        query=bq,
                        key=pb_key,
                        media_type="both",
                        orientation=orient,
                        per_page=8,
                        sentence=sc.get("text", ""),
                        openai_key=ai_key,
                        main_topic=main_topic,
                        pexels_key=pexels_key,
                        allow_ai_fallback=False,
                        min_match_score=0.05,
                    )
                    for b_idx, b_cand in enumerate(broad_cands[:4]):
                        b_ext = ".jpg" if b_cand.get("type") == "image" else ".mp4"
                        b_path = job_dir / f"raw_{sc_no}_broad_{b_idx}{b_ext}"
                        for url_key in ("download", "fallback_download"):
                            u = b_cand.get(url_key, "")
                            if u and download_file(u, b_path) and b_path.exists() and b_path.stat().st_size > 1000:
                                raw_path = b_path
                                chosen_asset = b_cand
                                break
                        if raw_path and raw_path.exists():
                            break
                except Exception:
                    pass
                if raw_path and raw_path.exists():
                    break

        # Fallback Tier 2: AI visual
        if not raw_path or not raw_path.exists():
            ai_path = job_dir / f"raw_{sc_no}_ai_fallback.jpg"
            prompt = sc.get('dalle_prompt') or f"{sc.get('keyword', '')} {sc.get('scenario', '')} {sc.get('text', '')}".strip()
            ai_res = generate_ai_image(prompt=prompt, openai_key=ai_key, dest_path=ai_path, width=tw, height=th)
            if ai_path.exists() and ai_path.stat().st_size > 500:
                raw_path = ai_path
                chosen_asset = ai_res or {
                    "type": "image",
                    "source": "AI Image Engine",
                    "download": str(ai_path),
                    "id": f"ai_gen_{sc_no}"
                }

        # Fallback Tier 2: Documentary Timeline / Archival Card or Studio Slide
        if not raw_path or not raw_path.exists():
            card_path = job_dir / f"raw_{sc_no}_card.jpg"
            if enable_documentary_graphics and sc.get("timeline_label"):
                create_timeline_card(
                    output_path=card_path,
                    width=tw,
                    height=th,
                    timeline_label=sc.get("timeline_label", "TIMELINE"),
                    title=sc.get("subject", sc.get("keyword", "")).title(),
                    subtitle_text=sc.get("text", ""),
                    location_label=sc.get("environment", ""),
                )
            elif enable_documentary_graphics and sc.get("shot_type") == "archival_document":
                create_document_highlight_card(
                    output_path=card_path,
                    width=tw,
                    height=th,
                    header="ARCHIVAL RECORD",
                    excerpt=sc.get("text", ""),
                )
            else:
                create_fallback_slide(
                    output_path=card_path,
                    width=tw,
                    height=th,
                    title=f"Scene {sc_no}: {sc.get('keyword', '').title()}",
                    text=sc.get('text', '')
                )
            raw_path = card_path
            chosen_asset = {
                "type": "image",
                "source": "Studio Graphic Slide",
                "download": str(card_path),
                "id": f"slide_{sc_no}"
            }

        is_img = (chosen_asset.get('type') == 'image')
        asset_sha = None
        asset_dhash = None
        try:
            asset_sha = compute_sha256(raw_path)
            asset_dhash = compute_dhash(raw_path, is_image=is_img, temp_dir=job_dir)
            chosen_asset["sha256"] = asset_sha
            chosen_asset["dhash"] = asset_dhash
            db.save_asset_record(active_job_id, sc_no, chosen_asset)
        except Exception:
            pass

        # Synthesize natural human speech voiceover audio (paragraph context first, beat-aware fallback)
        audio_path = None
        if do_voice and not has_custom_voice_file and sc.get('text', '').strip():
            if sc_no in pre_synthesized_voices:
                p_vfile, p_vdur = pre_synthesized_voices[sc_no]
                if p_vfile and Path(p_vfile).exists() and Path(p_vfile).stat().st_size > 500:
                    audio_path = Path(p_vfile)
                    scene_dur = round(max(1.8, float(p_vdur) + p_buffer), 2)

            if audio_path is None:
                voice_file = job_dir / f"voice_{sc_no}.mp3"
                voice_dur = generate_human_voiceover(
                    sc['text'],
                    voice_file,
                    voice=voice_name,
                    rate=tts_rate,
                    elevenlabs_key=eleven_key,
                    openai_key=ai_key,
                    pronunciation_glossary=pronunciation_glossary,
                    retention_beat=sc.get("retention_beat", ""),
                    epistemic_tag=sc.get("epistemic_tag", ""),
                )
                if not (voice_dur and voice_file.exists() and voice_file.stat().st_size > 500):
                    has_devanagari = any('\u0900' <= ch <= '\u097f' for ch in sc['text'])
                    if "mr-IN" in voice_name or (has_devanagari and "mr-IN" in DEFAULT_VOICE):
                        backup_voice = "mr-IN-ManoharNeural"
                    elif "hi-IN" in voice_name or has_devanagari:
                        backup_voice = "hi-IN-MadhurNeural"
                    else:
                        backup_voice = "en-US-SteffanNeural"
                    voice_dur = generate_human_voiceover(
                        sc['text'],
                        voice_file,
                        voice=backup_voice,
                        rate=tts_rate,
                        elevenlabs_key=eleven_key,
                        openai_key=ai_key,
                        pronunciation_glossary=pronunciation_glossary,
                        retention_beat=sc.get("retention_beat", ""),
                        epistemic_tag=sc.get("epistemic_tag", ""),
                    )

                if voice_dur and voice_file.exists() and voice_file.stat().st_size > 500:
                    audio_path = voice_file
                    scene_dur = round(max(1.8, voice_dur + p_buffer), 2)
                else:
                    scene_dur = round(float(sc.get('duration', estimate_speech_duration(sc['text'], speed=speed_mult))), 2)
        else:
            scene_dur = round(float(sc.get('duration', estimate_speech_duration(sc['text'], speed=speed_mult))), 2)

        # Generate visual overlay image (timed 4-6 word phrase chunks for long sentences, single clean card for short ones)
        overlay_path = None
        timed_overlays = []
        if b_badge or b_subs or show_epistemic_badges:
            if b_subs:
                base_ov, timed_list = create_timed_subtitle_overlays(
                    width=tw,
                    height=th,
                    scene_no=sc_no,
                    output_dir=job_dir,
                    scene_text=sc['text'],
                    duration=scene_dur,
                    show_badge=b_badge,
                    badge_style=b_style,
                    badge_position=b_pos,
                    subtitle_style=sub_style,
                    epistemic_tag=sc.get("epistemic_tag", "") if show_epistemic_badges else "",
                    timeline_label=sc.get("timeline_label", "") if show_epistemic_badges else "",
                    subtitle_position=sub_pos,
                    subtitle_scale=sub_scale,
                )
                if timed_list:
                    overlay_path = base_ov
                    timed_overlays = timed_list

            if not timed_overlays:
                overlay_path = job_dir / f"overlay_{sc_no}.png"
                create_overlay_image(
                    width=tw,
                    height=th,
                    scene_no=sc_no,
                    output_png=overlay_path,
                    scene_text=sc['text'] if b_subs else None,
                    show_badge=b_badge,
                    badge_style=b_style,
                    badge_position=b_pos,
                    show_subtitle=b_subs,
                    subtitle_style=sub_style,
                    epistemic_tag=sc.get("epistemic_tag", "") if show_epistemic_badges else "",
                    timeline_label=sc.get("timeline_label", "") if show_epistemic_badges else "",
                    subtitle_position=sub_pos,
                    subtitle_scale=sub_scale,
                )

        return {
            "index": i,
            "sc": sc,
            "sc_no": sc_no,
            "raw_path": raw_path,
            "is_img": is_img,
            "audio_path": audio_path,
            "scene_dur": scene_dur,
            "overlay_path": overlay_path,
            "timed_overlays": timed_overlays,
            "chosen_asset": chosen_asset,
            "dhash": asset_dhash,
        }

    prep_results = []
    rec_prep_w, rec_enc_w = BackgroundRenderManager.get_recommended_workers()
    with ThreadPoolExecutor(max_workers=rec_prep_w) as executor:
        futures_prep = {executor.submit(_prep_single_scene, (i, sc)): i for i, sc in enumerate(scenes)}
        done_prep = 0
        for fut in as_completed(futures_prep):
            if cancel_event and cancel_event.is_set():
                notify(None, "⚠️ Video generation cancelled by user.", state="error")
                return None
            try:
                res_p = fut.result()
                prep_results.append(res_p)
            except Exception as prep_err:
                print(f"Pre-fetch error for scene: {prep_err}")
            done_prep += 1
            notify(0.35 + (done_prep / total_scenes) * 0.25, f"🎙️ Synthesizing voice & visuals ({done_prep}/{total_scenes})...")

    prep_results.sort(key=lambda x: x["index"])

    repair_summary: Dict[str, Any] = {"repaired_duplicates": 0, "repaired_fallbacks": 0}
    if enable_expert_agents:
        prep_results, repair_summary = QualitySelfRepairAgent.repair_before_encode(
            prep_results=prep_results,
            scene_assets_dict=scene_assets_dict,
            download_fn=download_file,
            sha_fn=compute_sha256,
            dhash_fn=compute_dhash,
            job_dir=job_dir,
        )
        if repair_summary.get("repaired_duplicates") or repair_summary.get("repaired_fallbacks"):
            notify(
                0.60,
                f"🛡️ Quality Self-Repair Agent fixed {repair_summary['repaired_duplicates']} duplicates & {repair_summary['repaired_fallbacks']} fallbacks before encode."
            )

    numbered_assets_for_zip = []
    for pr in prep_results:
        # Collect voiceover narration audio, subtitle overlays, and AI visual cards
        # DO NOT bundle 40MB+ raw unedited stock videos into the ZIP (processed clips are already in the ZIP)
        if pr.get("audio_path"):
            numbered_assets_for_zip.append(pr["audio_path"])
        if pr.get("overlay_path"):
            numbered_assets_for_zip.append(pr["overlay_path"])
        if pr.get("raw_path") and (pr.get("is_img") or "fallback" in str(pr.get("raw_path")) or "card" in str(pr.get("raw_path"))):
            numbered_assets_for_zip.append(pr["raw_path"])

    # 4. PHASE 2: VIDEO ENCODING
    est_total_dur = sum(float(pr.get("scene_dur", 4.0)) for pr in prep_results)
    is_long_video = (est_total_dur >= 900.0) or (total_scenes >= 80)
    notify(0.60, "🎬 [4/4] Rendering 1080p scenes & merging final documentary...", stage="tts_ready")

    def _encode_single_scene(prep_data):
        i = prep_data["index"]
        sc = prep_data["sc"]
        sc_no = prep_data["sc_no"]
        raw_path = prep_data["raw_path"]
        is_img = prep_data["is_img"]
        audio_path = prep_data["audio_path"]
        scene_dur = prep_data["scene_dur"]
        overlay_path = prep_data["overlay_path"]
        timed_overlays = prep_data.get("timed_overlays") or []
        clip_path = job_dir / f"{sc_no}_scene.mp4"

        ok = safe_process_scene_clip(
            media_path=raw_path,
            output_path=clip_path,
            target_w=tw,
            target_h=th,
            duration=scene_dur,
            is_image=is_img,
            overlay_path=overlay_path,
            audio_path=audio_path,
            fit_mode=fit_m,
            ken_burns_style=kb_style,
            scene_index=i,
            color_grade_preset=color_grade_preset,
            sfx_vol=sfx_vol,
            long_video_mode=is_long_video,
            timed_overlays=timed_overlays,
            shot_type=sc.get("shot_type", ""),
            smooth_cuts=(transition_mode == "smooth_cuts"),
        )

        if not ok or not clip_path.exists() or clip_path.stat().st_size == 0:
            fb_slide = job_dir / f"raw_{sc_no}_enc_fallback.jpg"
            create_fallback_slide(
                output_path=fb_slide,
                width=tw,
                height=th,
                title=f"Scene {sc_no}: {sc.get('keyword', '').title()}",
                text=sc.get('text', '')
            )
            ok = safe_process_scene_clip(
                media_path=fb_slide,
                output_path=clip_path,
                target_w=tw,
                target_h=th,
                duration=scene_dur,
                is_image=True,
                overlay_path=overlay_path,
                audio_path=audio_path,
                fit_mode=fit_m,
                ken_burns_style=kb_style,
                scene_index=i,
                color_grade_preset=color_grade_preset,
                sfx_vol=sfx_vol,
                long_video_mode=is_long_video,
                timed_overlays=timed_overlays,
                shot_type=sc.get("shot_type", ""),
                smooth_cuts=(transition_mode == "smooth_cuts"),
            )

        # Free raw/intermediate files immediately after scene clip is encoded (crucial for 50-min Cloud renders)
        if ok and clip_path.exists() and clip_path.stat().st_size > 0:
            timed_paths = [tp for tp, _, _ in timed_overlays]
            for tmp_p in (raw_path, overlay_path, audio_path, *timed_paths):
                try:
                    if tmp_p and Path(tmp_p).exists() and job_dir.resolve() in Path(tmp_p).resolve().parents:
                        Path(tmp_p).unlink(missing_ok=True)
                except Exception:
                    pass

        return i, clip_path, ok

    encoded_clips = []
    with ThreadPoolExecutor(max_workers=rec_enc_w) as executor:
        futures_enc = {executor.submit(_encode_single_scene, pd): pd["index"] for pd in prep_results}
        done_enc = 0
        for fut in as_completed(futures_enc):
            if cancel_event and cancel_event.is_set():
                notify(None, "⚠️ Video generation cancelled by user.", state="error")
                return None
            try:
                i_res, cp_res, ok_res = fut.result()
                encoded_clips.append((i_res, cp_res, ok_res))
            except Exception as enc_err:
                print(f"Encoding error: {enc_err}")
            done_enc += 1
            notify(0.60 + (done_enc / total_scenes) * 0.30, f"🎬 Rendering scenes ({done_enc}/{total_scenes})...")

    encoded_clips.sort(key=lambda x: x[0])
    processed_clips = [cp for i_idx, cp, ok_val in encoded_clips if ok_val and cp.exists() and cp.stat().st_size > 0]
    if not processed_clips:
        notify(None, "❌ Error: None of the scene clips could be encoded.", state="error")
        return None

    if cancel_event and cancel_event.is_set():
        notify(None, "⚠️ Video generation cancelled by user.", state="error")
        return None

    # Merge
    notify(0.92, "🎬 Merging scene clips with seamless transitions...", stage="clips_encoded")
    raw_merged_file = job_dir / f"scenes_merged_{job_timestamp}.mp4"
    merge_ok = merge_clips_to_final_video(processed_clips, raw_merged_file, transition_mode=transition_mode)

    if not merge_ok or not raw_merged_file.exists() or raw_merged_file.stat().st_size == 0:
        notify(None, "❌ Error: Failed to merge scene clips into final video.", state="error")
        return None

    # If user uploaded their own recorded real human voiceover, mux it cleanly onto raw_merged_file
    if has_custom_voice_file:
        try:
            muxed_voice_video = job_dir / f"scenes_custom_voice_{job_timestamp}.mp4"
            ff_bin = get_ffmpeg_path()
            cmd_cv = [
                ff_bin, "-y",
                "-i", str(raw_merged_file),
                "-i", str(custom_voice_path),
                "-filter_complex", "[1:a]highpass=f=80,alimiter=limit=0.92,aformat=channel_layouts=stereo:sample_rates=44100[cv_a]",
                "-map", "0:v",
                "-map", "[cv_a]",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k",
                "-shortest",
                "-movflags", "+faststart",
                str(muxed_voice_video),
            ]
            r_cv = subprocess.run(cmd_cv, capture_output=True, text=True, timeout=300)
            if r_cv.returncode == 0 and muxed_voice_video.exists() and muxed_voice_video.stat().st_size > 0:
                muxed_voice_video.replace(raw_merged_file)
        except Exception as cv_err:
            print(f"Custom voice mux notice: {cv_err}")
        finally:
            try:
                Path(custom_voice_path).unlink(missing_ok=True)
            except Exception:
                pass

    # Calculate total clips size; for long 30-50 min videos, free scene clips before BGM mix to prevent 2x-3x disk spike
    total_clips_mb = sum(p.stat().st_size for p in processed_clips if p.exists()) / (1024 * 1024)
    skip_heavy_zip = is_long_video or total_clips_mb > 90.0
    if skip_heavy_zip:
        for cp in processed_clips:
            try:
                cp.unlink(missing_ok=True)
            except Exception:
                pass

    final_merged_file = DOWNLOADS_DIR / f"merged_video_{job_timestamp}.mp4"

    active_bgm_path = None
    if bgm_k == "custom_upload" and custom_bgm:
        if isinstance(custom_bgm, (str, Path)):
            cand_p = Path(custom_bgm)
            if cand_p.exists():
                active_bgm_path = cand_p
        elif hasattr(custom_bgm, "name") and hasattr(custom_bgm, "getbuffer"):
            custom_p = job_dir / f"custom_bgm_{custom_bgm.name}"
            with open(custom_p, "wb") as bf:
                bf.write(custom_bgm.getbuffer())
            active_bgm_path = custom_p
    elif bgm_k != "none" and bgm_k in BGM_CATALOG:
        cand_bgm = BGM_DIR / BGM_CATALOG[bgm_k]["filename"]
        if cand_bgm.exists():
            active_bgm_path = cand_bgm

    has_ambient_track = bool(ambient_k and ambient_k != "none" and ambient_k in AMBIENT_CATALOG)
    if (active_bgm_path and active_bgm_path.exists()) or has_ambient_track:
        audio_label = BGM_CATALOG.get(bgm_k, {}).get("name", "Music") if active_bgm_path else AMBIENT_CATALOG.get(ambient_k, {}).get("name", "Atmosphere")
        notify(0.94, f"🎵 Mixing music & atmosphere ({audio_label}) under narration...")
        try:
            bgm_ok = add_background_music_to_video(
                video_path=raw_merged_file,
                bgm_path=active_bgm_path,
                output_path=final_merged_file,
                bgm_volume=bgm_vol,
                fade_out_duration=2.0,
                ambient_key=ambient_k,
                ducking_ratio=ducking_ratio,
            )
            if not bgm_ok or not final_merged_file.exists() or final_merged_file.stat().st_size == 0:
                shutil.move(str(raw_merged_file), str(final_merged_file))
        except Exception as bgm_err:
            print(f"BGM mixing caught exception: {bgm_err}")
            shutil.move(str(raw_merged_file), str(final_merged_file))
    else:
        shutil.move(str(raw_merged_file), str(final_merged_file))

    # Delete raw_merged_file immediately if still present so disk stays minimal
    try:
        raw_merged_file.unlink(missing_ok=True)
    except Exception:
        pass

    try:
        os.utime(final_merged_file, None)
    except Exception:
        pass

    if not final_merged_file.exists() or final_merged_file.stat().st_size == 0:
        notify(None, "❌ Error: Final video file could not be verified.", state="error")
        return None

    # Automated Quality Control Gate
    notify(0.95, "🛡️ Running automated documentary quality checks...", stage="merged")
    qc_report = None
    try:
        from qc_engine import run_automated_qc
        qc_report = run_automated_qc(
            video_path=final_merged_file,
            scenes=scenes,
            prep_records=prep_results,
            expected_w=tw,
            expected_h=th,
        )
        db.save_qc_report(active_job_id, qc_report)
    except Exception as qc_err:
        print(f"QC notice: {qc_err}")

    # ZIP (only create full clip ZIP when total clip size fits comfortably inside Cloud limits)
    zip_file = DOWNLOADS_DIR / f"assets_{job_timestamp}.zip"
    zip_created = False
    if not skip_heavy_zip:
        notify(0.96, "📦 Packaging assets into numbered ZIP archive...", stage="qc_checked")
        zip_created = make_numbered_zip(processed_clips + numbered_assets_for_zip, zip_file)
    else:
        notify(0.96, "📦 Skipping heavy clip ZIP to preserve 500 MB Cloud storage for long video...", stage="qc_checked")

    # Clean up intermediate raw job folder immediately
    try:
        shutil.rmtree(job_dir, ignore_errors=True)
    except Exception:
        pass

    # SEO Kit
    notify(0.98, "🚀 Generating Dynamic YouTube Upload Kit & SEO...")
    active_top = main_topic or (scenes[0].get('keyword') if scenes else "YouTube Video")
    seo_kit = generate_youtube_seo_kit(
        topic=active_top,
        script_text=effective_script_text,
        scenes=scenes,
        niche_key=niche_k
    )

    # 🧠 Studio Brain: Record completed video and learn from actual selected asset dicts
    try:
        resolved_assets_for_brain = {
            pr["sc_no"]: pr["chosen_asset"]
            for pr in prep_results
            if pr.get("sc_no") and isinstance(pr.get("chosen_asset"), dict)
        }
        StudioBrain.record_video_completed(
            video_path=str(final_merged_file),
            scenes=scenes,
            selected_assets=resolved_assets_for_brain
        )
    except Exception as learn_err:
        print(f"StudioBrain learning record notice: {learn_err}")

    # Stamp final completion mtime ONLY right when video + ZIP are 100% finished
    # so the 30-minute auto-delete timer starts strictly AFTER completion!
    for done_f in (final_merged_file, zip_file if zip_created else None):
        if done_f and Path(done_f).exists():
            try:
                os.utime(done_f, None)
            except Exception:
                pass

    notify(1.0, "🎉 Video generation complete!", state="success", stage="completed")

    return {
        "merged_video": str(final_merged_file),
        "assets_zip": str(zip_file) if zip_created else None,
        "youtube_seo_kit": seo_kit,
        "parsed_scenes": scenes,
        "scene_assets": scene_assets_dict,
        "selected_assets": selected_assets_dict,
        "qc_report": qc_report,
        "hook_report": hook_report,
        "agent_summary": {
            "director": director_summary,
            "repair": repair_summary,
        },
        "job_id": active_job_id,
    }

# --- STUDIO HEADER ---
brain_stats = StudioBrain.get_stats()
st.markdown(f"""
<div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 18px; padding-bottom: 4px;">
    <div style="display: flex; align-items: center; gap: 12px;">
        <div style="background: #1E1B4B; color: #FFFFFF; width: 44px; height: 44px; border-radius: 12px; display: flex; align-items: center; justify-content: center; font-size: 1.45rem; box-shadow: 0 4px 12px rgba(30, 27, 75, 0.2);">🎬</div>
        <div>
            <div style="font-size: 1.85rem; font-weight: 800; color: #0F172A; letter-spacing: -0.03em; line-height: 1.15;">
                VideoCraft <span style="color: #4F46E5;">Studio</span>
            </div>
            <div style="font-size: 0.88rem; color: #64748B; font-weight: 600; margin-top: 2px;">
                AI Script-to-Video Engine
            </div>
        </div>
    </div>
    <div style="text-align: right;">
        <span style="font-size: 0.75rem; font-weight: 700; background: #EEF2FF; color: #4338CA; padding: 4px 12px; border-radius: 999px; border: 1px solid #C7D2FE; display: inline-flex; align-items: center; gap: 6px;">
            🧠 <span>Self-Learning: <b>Level {brain_stats['level']}</b></span>
        </span>
        <div style="font-size: 0.76rem; color: #94A3B8; font-weight: 500; margin-top: 3px;">
            {brain_stats['total_learned_clips']} Memory Patterns Learned
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

# Main Studio Tabs
tab1, tab2 = st.tabs(["▶️ Script to Video", "📊 CSV Batch"])

with tab1:
    # -------------------------------------------------------------
    # 🔄 BACKGROUND RENDER JOB DISPATCHER & REAL-TIME PROGRESS
    # -------------------------------------------------------------
    bg_job = BackgroundRenderManager.get_job()
    if bg_job:
        bg_status = bg_job.get("status")
        if bg_status == "completed":
            res = bg_job.get("result")
            if res and isinstance(res, dict):
                st.session_state.merged_video = res.get("merged_video")
                st.session_state.assets_zip = res.get("assets_zip")
                st.session_state.youtube_seo_kit = res.get("youtube_seo_kit")
                st.session_state.parsed_scenes = res.get("parsed_scenes")
                st.session_state.scene_assets = res.get("scene_assets")
                st.session_state.selected_assets = res.get("selected_assets")
                st.session_state.qc_report = res.get("qc_report")
                st.session_state.hook_report = res.get("hook_report")
                st.session_state.agent_summary = res.get("agent_summary")
                st.session_state.last_job_id = res.get("job_id") or bg_job.get("job_id")
                if bg_job.get("topic"):
                    st.session_state.custom_main_topic = bg_job.get("topic")
            BackgroundRenderManager.clear_job()
            st.toast("🎉 Video rendered successfully in the background!", icon="🎬")
            st.rerun()

        elif bg_status in ("error", "failed"):
            err_msg = bg_job.get("error_message") or bg_job.get("error", "Unknown error occurred.")
            st.error(f"❌ Background Video Generation Error: {err_msg}")
            col_err1, _ = st.columns([2, 8])
            with col_err1:
                if st.button("🗑️ Dismiss Error", key="btn_dismiss_bg_error", use_container_width=True):
                    BackgroundRenderManager.clear_job()
                    st.rerun()

        elif bg_status == "cancelled":
            st.warning("⚠️ Background video generation was cancelled.")
            col_can1, _ = st.columns([2, 8])
            with col_can1:
                if st.button("🗑️ Dismiss", key="btn_dismiss_bg_cancel", use_container_width=True):
                    BackgroundRenderManager.clear_job()
                    st.rerun()

        elif bg_status == "running":
            if not BackgroundRenderManager.is_running():
                st.warning("⚠️ The previous background process seems to have stopped unexpectedly.")
                if st.button("🔄 Reset Status", key="btn_reset_stale_job"):
                    BackgroundRenderManager.clear_job()
                    st.rerun()
            else:
                import html as _html_esc

                def _draw_live_bg_panel():
                    cur_job = BackgroundRenderManager.get_job()
                    if not cur_job or cur_job.get("status") != "running" or not BackgroundRenderManager.is_running():
                        st.rerun()
                        return

                    pct = float(cur_job.get("progress", 0.05))
                    status_txt = _html_esc.escape(str(cur_job.get("status_text", "Processing video in background...")))
                    elapsed_sec = int(time.time() - cur_job.get("started_at", time.time()))
                    e_mins, e_secs = divmod(max(0, elapsed_sec), 60)
                    job_topic = _html_esc.escape(str(cur_job.get("topic", "YouTube Video")))

                    st.markdown(f"""
                    <div style="background: linear-gradient(135deg, #0F172A 0%, #1E1B4B 100%); border: 2px solid #6366F1; border-radius: 16px; padding: 22px 24px; margin-bottom: 16px; box-shadow: 0 10px 25px -5px rgba(99, 102, 241, 0.25);">
                        <div style="display:flex; align-items:center; justify-content:space-between; margin-bottom: 12px; flex-wrap:wrap; gap:10px;">
                            <div style="display:flex; align-items:center; gap:12px;">
                                <span style="font-size: 1.6rem;">⚡</span>
                                <div>
                                    <div style="font-weight: 800; color: #FFFFFF; font-size: 1.12rem; letter-spacing: -0.01em;">
                                        Background Rendering Active: <span style="color:#A5B4FC;">{job_topic}</span>
                                    </div>
                                    <div style="font-size: 0.82rem; color: #94A3B8; margin-top:2px;">
                                        🛡️ <b>Phone Screen Off / Minimize Safe:</b> Running on background OS thread with sleep prevention.
                                    </div>
                                </div>
                            </div>
                            <div>
                                <span style="background: rgba(99, 102, 241, 0.25); border: 1px solid #818CF8; color: #C7D2FE; font-weight: 700; font-size: 0.85rem; padding: 4px 14px; border-radius: 999px;">
                                    ⏱️ {e_mins:02d}:{e_secs:02d} elapsed
                                </span>
                            </div>
                        </div>
                        <div style="background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; padding: 12px 16px; color: #E0E7FF; font-size: 0.92rem; font-weight: 600; margin: 14px 0 6px 0;">
                            {status_txt}
                        </div>
                    </div>
                    """, unsafe_allow_html=True)

                    st.progress(min(1.0, max(0.0, pct)))

                    col_b_msg, col_b_btn = st.columns([3.5, 1.5])
                    with col_b_msg:
                        st.caption("📱 Tip: Keep this browser tab open on Streamlit Cloud. Progress updates smoothly every 2 seconds without freezing the page.")
                    with col_b_btn:
                        if st.button("⏹️ Cancel Render", key="btn_bg_cancel_render", type="secondary", use_container_width=True):
                            BackgroundRenderManager.cancel_job()
                            st.toast("Cancellation requested...", icon="⏹️")
                            st.rerun()

                if hasattr(st, "fragment"):
                    st.fragment(run_every=2)(_draw_live_bg_panel)()
                else:
                    _draw_live_bg_panel()
                    if st.button("🔄 Refresh Render Progress", key="btn_manual_refresh_prog"):
                        st.rerun()

    # Mobile Connection Auto-Recovery: Restore most recently generated video only within 30-min retention window
    if st.session_state.get("merged_video"):
        _cur_mv = Path(st.session_state.merged_video)
        if not _cur_mv.exists() or (time.time() - _cur_mv.stat().st_mtime) > (RETENTION_MINUTES * 60.0):
            try:
                _cur_mv.unlink(missing_ok=True)
            except Exception:
                pass
            for _k_exp in ("merged_video", "assets_zip", "qc_report"):
                st.session_state.pop(_k_exp, None)

    if not st.session_state.get("user_cleared_video") and not st.session_state.get("merged_video"):
        recent_vids = sorted(DOWNLOADS_DIR.glob("merged_video_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        if recent_vids and (time.time() - recent_vids[0].stat().st_mtime) < (RETENTION_MINUTES * 60.0):
            st.session_state.merged_video = str(recent_vids[0])
            recent_zips = sorted(DOWNLOADS_DIR.glob("assets_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
            if recent_zips and (time.time() - recent_zips[0].stat().st_mtime) < (RETENTION_MINUTES * 60.0):
                st.session_state.assets_zip = str(recent_zips[0])

    has_merged = bool(st.session_state.get("merged_video"))

    # =====================================================================
    # 🎬 FINAL VIDEO EXPORT (CLEAN, PROMINENT AT TOP)
    # =====================================================================
    if has_merged:
        merged_path = Path(st.session_state.merged_video)
        if merged_path.exists():
            active_topic_raw = st.session_state.get("custom_main_topic") or ""
            if not active_topic_raw and st.session_state.get("youtube_seo_kit"):
                titles_list = st.session_state["youtube_seo_kit"].get("titles", [])
                if titles_list:
                    active_topic_raw = titles_list[0]
            if not active_topic_raw:
                cur_scenes = st.session_state.get("parsed_scenes") or []
                active_topic_raw = st.session_state.get("current_topic") or (cur_scenes[0].get('keyword') if cur_scenes else "YouTube_Video")

            topic_slug = slugify(active_topic_raw)
            file_mb = round(merged_path.stat().st_size / (1024 * 1024), 2)
            scenes_count = len(st.session_state.get("parsed_scenes") or [])
            actual_dur = get_audio_duration(merged_path)

            mins_dur = actual_dur / 60.0
            age_sec = max(0.0, time.time() - merged_path.stat().st_mtime)
            rem_sec = max(0, int((RETENTION_MINUTES * 60.0) - age_sec))
            rem_m, rem_s = divmod(rem_sec, 60)
            st.markdown(f"""
            <div style="display:flex; align-items:center; justify-content:space-between; margin-bottom:12px; padding:12px 18px; background:#FFFFFF; border:1px solid #E2E8F0; border-radius:12px;">
                <div style="display:flex; align-items:center; gap:8px;">
                    <span style="font-size:1.1rem; font-weight:800; color:#0F172A;">🎬 Final Video Preview</span>
                    <span style="background:#ECFDF5; color:#059669; font-size:0.72rem; font-weight:700; padding:2px 8px; border-radius:999px; border:1px solid #A7F3D0;">● Ready</span>
                </div>
                <div style="font-size:0.8rem; color:#64748B; font-weight:600;">
                    {scenes_count} Scenes · {actual_dur:.1f}s ({mins_dur:.1f} min) · {target_w}x{target_h} · {file_mb} MB
                </div>
            </div>
            <div style="background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px; padding:8px 14px; margin-bottom:12px; font-size:0.82rem; color:#475569; display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:6px;">
                <div>📁 <b>Saved File:</b> <code style="color:#2563EB;">{merged_path.name}</code> ({file_mb} MB)</div>
                <div style="font-size:0.75rem; color:#B45309; font-weight:700;">⏳ Auto-removes in {rem_m}m {rem_s:02d}s (30-min storage limit) · Click "✨ New Video" to remove now</div>
            </div>
            """, unsafe_allow_html=True)

            # Embedded Video Player
            st.video(str(merged_path))

            with st.expander("🔊 Audio Track & Voiceover Check (Optional)", expanded=False):
                st.caption("💡 Note: Video player above already plays full voiceover and music. Load this only if you want to test audio separately.")
                if st.checkbox("Load separate audio player widget", key="chk_load_audio_player"):
                    st.audio(str(merged_path), format="audio/mp4")

            # Action Buttons Row (Version-safe streaming: 0 MB loaded on Streamlit >= 1.52)
            st.write("")
            dl_col1, dl_col2, dl_col3, dl_col4 = st.columns([2.5, 2, 1.8, 1.2])
            with dl_col1:
                render_file_download_button(
                    file_path=merged_path,
                    label=f"⬇️ Download Video ({topic_slug}_Video.mp4)",
                    file_name=f"{topic_slug}_Video.mp4",
                    mime="video/mp4",
                    key="btn_top_dl_vid",
                    button_type="primary",
                    use_container_width=True,
                )
            with dl_col2:
                if st.session_state.get("assets_zip"):
                    zip_p = Path(st.session_state.assets_zip)
                    if zip_p.exists():
                        render_file_download_button(
                            file_path=zip_p,
                            label="📦 Download Archive ZIP",
                            file_name=f"{topic_slug}_Assets.zip",
                            mime="application/zip",
                            key="btn_top_dl_zip",
                            use_container_width=True,
                        )
            with dl_col3:
                if st.button("📂 Open in Explorer", key="btn_top_open_loc", use_container_width=True, help="Directly opens and highlights the video file in Windows File Explorer"):
                    try:
                        subprocess.Popen(f'explorer.exe /select,"{str(merged_path.resolve())}"')
                    except Exception as exp_err:
                        st.info(f"File path: {str(merged_path.resolve())}")
            with dl_col4:
                if st.button("✨ New Video", use_container_width=True, help="Purani video aur temporary files ko disk se direct remove karke fresh video start karein"):
                    remove_old_video_files(delete_current=True)
                    for k in ["merged_video", "assets_zip", "parsed_scenes", "scene_assets", "selected_assets", "youtube_seo_kit", "custom_main_topic", "current_topic", "active_script_content", "csv_merged", "csv_zip", "director_custom_assets"]:
                        st.session_state.pop(k, None)
                    st.session_state.pending_video_title = ""
                    st.session_state["user_cleared_video"] = True
                    st.toast("🗑️ Purani video aur temporary files remove kar di gayi!", icon="✨")
                    st.rerun()


            # 🧠 Self-Learning Feedback Loop & Quality Training Bar
            cur_brain = StudioBrain.get_stats()
            st.markdown(f"""
            <div style="background: linear-gradient(135deg, #1E1B4B 0%, #0F172A 100%); border: 1.5px solid #6366F1; border-radius: 12px; padding: 14px 18px; margin: 16px 0 12px 0;">
                <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px;">
                    <div style="display:flex; align-items:center; gap:10px;">
                        <span style="font-size:1.35rem;">🧠</span>
                        <div>
                            <span style="font-weight:800; color:#FFFFFF; font-size:0.92rem;">Self-Learning Video Engine</span>
                            <span style="background:rgba(99,102,241,0.25); border:1px solid #818CF8; color:#C7D2FE; font-size:0.75rem; font-weight:700; padding:2px 8px; border-radius:999px; margin-left:6px;">{cur_brain['level_title']}</span>
                            <div style="font-size:0.75rem; color:#94A3B8; margin-top:2px;">
                                📈 <b>{cur_brain['total_learned_clips']}</b> visual memory patterns · <b>{cur_brain['total_videos']}</b> videos analyzed · Quality auto-tuner active
                            </div>
                        </div>
                    </div>
                    <div style="font-size:0.78rem; font-weight:700; color:#A5B4FC;">
                        Rate this video to train future video quality ➔
                    </div>
                </div>
            </div>
            """, unsafe_allow_html=True)

            def _resolve_selected_asset_dicts():
                sc_assets = st.session_state.get("scene_assets") or {}
                sel_map = st.session_state.get("selected_assets") or {}
                resolved = []
                for sc_no, sel_val in sel_map.items():
                    if isinstance(sel_val, dict):
                        resolved.append(sel_val)
                    elif isinstance(sel_val, int):
                        cands = sc_assets.get(sc_no) or []
                        if cands and 0 <= sel_val < len(cands):
                            resolved.append(cands[sel_val])
                return resolved

            fb_col1, fb_col2, fb_col3 = st.columns(3)
            with fb_col1:
                if st.button("🔥 Viral Quality! (Boost Clips +5)", key="btn_fb_viral", use_container_width=True, help="Teaches AI to strongly prefer these styles & keywords in future videos"):
                    StudioBrain.apply_feedback("viral", _resolve_selected_asset_dicts())
                    st.toast("🧠 Brain upgraded! High-retention clips reinforced.", icon="🔥")
                    st.rerun()
            with fb_col2:
                if st.button("👍 Good Visuals (+2 Score)", key="btn_fb_good", use_container_width=True):
                    StudioBrain.apply_feedback("good", _resolve_selected_asset_dicts())
                    st.toast("🧠 Brain feedback saved (+2 quality points).", icon="👍")
                    st.rerun()
            with fb_col3:
                if st.button("👎 Poor Clips (Blacklist / -4)", key="btn_fb_bad", use_container_width=True, help="Down-ranks or blacklists clips so they never reappear"):
                    StudioBrain.apply_feedback("bad", _resolve_selected_asset_dicts())
                    st.toast("🧠 Bad clips down-ranked and pruned from future videos.", icon="🛡️")
                    st.rerun()

            # Automated QC Report & Source Attribution Ledger
            qc_rep = st.session_state.get("qc_report")
            if not qc_rep and st.session_state.get("last_job_id"):
                try:
                    qc_rep = db.get_qc_report(st.session_state["last_job_id"])
                except Exception:
                    qc_rep = None

            with st.expander("🛡️ Automated Quality Control (QC) & Source Attribution Report", expanded=False):
                if qc_rep:
                    q_score = qc_rep.get("quality_score", 100)
                    q_pass = qc_rep.get("passed", True)
                    q_sum = qc_rep.get("summary", {})
                    st.markdown(
                        f"**Status:** {'✅ Passed' if q_pass else '⚠️ Review Recommended'} · "
                        f"**Quality Score:** `{q_score}/100` · "
                        f"**Stream:** `{q_sum.get('resolution', '?')} @ {q_sum.get('fps', '?')}fps` · "
                        f"**Audio Peak:** `{q_sum.get('audio_max_db', '?')} dB`"
                    )
                    if qc_rep.get("issues"):
                        for iss in qc_rep["issues"]:
                            st.warning(f"⚠️ {iss}")
                    flagged = qc_rep.get("flagged_scenes", [])
                    if flagged:
                        st.markdown("**Flagged Scenes for Optional Manual Review:**")
                        for fs in flagged[:10]:
                            st.caption(f"• Scene **#{fs.get('scene_no')}** — `{', '.join(fs.get('flags', []))}` — {fs.get('text', '')}")
                    else:
                        st.success("All scenes passed black-frame, audio, repetition, and sync checks.")
                else:
                    st.caption("QC report will appear automatically after rendering completes.")

                # Source & License Attribution Table
                sc_assets_map = st.session_state.get("scene_assets") or {}
                sel_idx_map = st.session_state.get("selected_assets") or {}
                if sc_assets_map and sel_idx_map:
                    st.markdown("**📜 Visual Sources, Match Scores & Licenses:**")
                    for sc_no_k in sorted(sel_idx_map.keys())[:25]:
                        cands_l = sc_assets_map.get(sc_no_k) or []
                        s_i = sel_idx_map.get(sc_no_k, 0)
                        if isinstance(s_i, int) and cands_l and 0 <= s_i < len(cands_l):
                            a_obj = cands_l[s_i]
                            ms = a_obj.get("match_score")
                            ms_txt = f" · Match `{ms:.2f}`" if isinstance(ms, (int, float)) else ""
                            st.caption(
                                f"#{sc_no_k}: **{a_obj.get('source', 'Stock')}**{ms_txt} · "
                                f"License: `{a_obj.get('license', 'Verify')}` · "
                                f"By: {a_obj.get('attribution') or a_obj.get('author', 'Unknown')}"
                            )

            with st.expander("🗄️ Job History & Cloud Storage Monitor (500 MB Safe)", expanded=False):
                st_stats = db.get_storage_stats(DOWNLOADS_DIR)
                pct_used = min(1.0, st_stats["total_mb"] / 500.0)
                st.progress(pct_used, text=f"Disk Used: {st_stats['total_mb']} MB / 500 MB Cloud Safe ({st_stats['file_count']} files)")
                recent_jobs = BackgroundRenderManager.list_jobs(limit=5)
                if recent_jobs:
                    for jb in recent_jobs:
                        st.caption(
                            f"Job `{jb['job_id']}` · **{jb['status'].upper()}** ({jb.get('checkpoint_stage', '')}) · "
                            f"{jb.get('topic', '')[:32]} · Retries: {jb.get('retry_count', 0)}"
                        )

            # YouTube SEO Kit in an unobtrusive expander
            active_niche_k = st.session_state.get("selected_niche", "history")
            active_top = st.session_state.get("custom_main_topic") or (st.session_state.get("parsed_scenes", [{}])[0].get('keyword') if st.session_state.get("parsed_scenes") else "Ancient Mysteries")
            if not st.session_state.get("youtube_seo_kit"):
                st.session_state.youtube_seo_kit = generate_youtube_seo_kit(
                    topic=active_top,
                    script_text=st.session_state.get("active_script_content", ""),
                    scenes=st.session_state.get("parsed_scenes") or [],
                    niche_key=active_niche_k
                )
            seo_kit = st.session_state.get("youtube_seo_kit", {})

            with st.expander("🚀 YouTube SEO Kit (Titles, Tags & Description with Chapters)", expanded=False):
                col_titles_box, col_tags_box = st.columns(2)
                with col_titles_box:
                    st.markdown("##### 🎯 3 Clickbait Titles:")
                    for t_idx, t_str in enumerate(seo_kit.get("titles", []), start=1):
                        st.markdown(f"**#{t_idx}** {t_str}")
                with col_tags_box:
                    st.markdown("##### 🏷️ 28-30 Viral Tags:")
                    st.code(seo_kit.get("tags", ""), language="text")

                st.markdown("##### 📝 Full Description (Auto Timestamps & Chapters):")
                st.code(seo_kit.get("description", ""), language="markdown")

                seo_txt_content = f"""======================================================================
YOUTUBE STUDIO UPLOAD KIT: {active_topic_raw}
======================================================================

🎯 CLICKBAIT TITLES:
1. {seo_kit.get('titles', [''])[0] if seo_kit.get('titles') else ''}
2. {seo_kit.get('titles', ['', ''])[1] if len(seo_kit.get('titles', [])) > 1 else ''}
3. {seo_kit.get('titles', ['', '', ''])[2] if len(seo_kit.get('titles', [])) > 2 else ''}

======================================================================
📝 FULL DESCRIPTION:
======================================================================
{seo_kit.get('description', '')}

======================================================================
🏷️ VIRAL TAGS:
======================================================================
{seo_kit.get('tags', '')}

======================================================================
💬 PINNED COMMENT:
======================================================================
{seo_kit.get('pinned_comment', '')}
======================================================================
"""
                st.download_button(
                    label=f"📄 Download Complete YouTube SEO Kit ({topic_slug}_YouTube_SEO.txt)",
                    data=seo_txt_content,
                    file_name=f"{topic_slug}_YouTube_SEO.txt",
                    mime="text/plain",
                    use_container_width=True
                )

            st.markdown("<hr style='margin: 22px 0 18px 0; border: none; border-top: 1px solid #E2E8F0;'/>", unsafe_allow_html=True)

    # =====================================================================
    # 📝 VIDEOCRAFT STUDIO SCRIPT COMPOSER CARD
    # =====================================================================
    active_niche_k = st.session_state.get("selected_niche", "history")

    # Main Studio Form Card
    with st.container(border=True, key="main_studio_card"):
        # 1. Video Title / Main Topic (Prominent Anchor directly above Script)
        if "pending_video_title" in st.session_state:
            st.session_state["input_main_video_topic"] = st.session_state.pop("pending_video_title")

        raw_custom_topic = st.session_state.get("custom_main_topic", "")
        if str(raw_custom_topic).strip().lower() in {"cinematic documentary", "youtube_video", "youtube video", "untitled", "video", "asset", "project"}:
            raw_custom_topic = ""
        initial_title = st.session_state.get("input_main_video_topic") or raw_custom_topic


        col_title_l, col_title_r = st.columns([4, 1])
        with col_title_l:
            st.markdown("""
            <div style="margin-top: 2px; margin-bottom: 4px;">
                <span style="font-size: 0.95rem; font-weight: 700; color: #0F172A;">🏷️ Video Title / Main Topic <span style="font-size: 0.8rem; font-weight: 500; color: #64748B;">(Visual Anchor — all scenes anchor to this topic)</span></span>
            </div>
            """, unsafe_allow_html=True)
        with col_title_r:
            with st.popover("ℹ️ Topic Anchor"):
                st.markdown("""
                **Why Title / Main Topic is important:**
                - It serves as the visual anchor for every single scene.
                - Prevents random unrelated clips (e.g. if topic is Ancient Pyramids, all clips stay on Pyramids).
                - Enter any topic: *Ancient Pyramids, Shivaji Maharaj, Black Holes, AI, Taj Mahal*, etc.
                """)

        user_title_val = st.text_input(
            "Video Title / Main Topic",
            value=initial_title,
            placeholder="Enter video title or topic (e.g. Ancient Pyramids, Shivaji Maharaj, Black Holes, AI, Taj Mahal...)",
            label_visibility="collapsed",
            key="input_main_video_topic"
        )

        # -------------------------------------------------------------
        # 🪄 OPTION 1: 1-CLICK AI SCRIPT WRITER (Duration: 1, 3, 5, 10, 15, 20 min)
        # -------------------------------------------------------------
        with st.expander("🪄 1-Click AI Script Generator & Dual-Channel Multiplier (100% Free - No Key Needed)", expanded=False):
            st.markdown("""
            <div style="font-size:0.86rem; color:#475569; margin-bottom:12px;">
                <b>Auto-generate complete, viral scripts matching your exact desired video duration!</b><br/>
                Powered by free neural AI models — automatically creates hook, story acts, and climax scene-by-scene.
            </div>
            """, unsafe_allow_html=True)

            ai_c1, ai_c2, ai_c3 = st.columns([2.5, 1.8, 1.7])
            with ai_c1:
                gen_topic = st.text_input(
                    "Script Topic / Mystery Idea",
                    value=user_title_val or "Ancient Pyramids Secret Chambers",
                    key="input_ai_gen_topic"
                )
            with ai_c2:
                duration_opt = st.selectbox(
                    "⏱️ Video Duration",
                    options=[
                        "1 min (Short / Reel · ~12 scenes)",
                        "3 min (Quick Story · ~35 scenes)",
                        "5 min (YouTube Explainer · ~60 scenes)",
                        "10 min (Documentary · ~120 scenes)",
                        "15 min (Deep Investigation · ~170 scenes)",
                        "20 min (Epic Feature Film · ~220 scenes)"
                    ],
                    index=0,
                    key="select_ai_script_duration"
                )
            with ai_c3:
                lang_opt = st.selectbox(
                    "🗣️ Language",
                    options=["Hindi", "English", "Hinglish", "Marathi"],
                    index=0,
                    key="select_ai_script_lang"
                )

            ai_t1, ai_t2 = st.columns([2.5, 1.5])
            with ai_t1:
                tone_opt = st.selectbox(
                    "🎭 Story Tone & Niche",
                    options=[
                        "Cinematic Mystery & Suspense (Chilling & Dramatic)",
                        "Ancient History & Lost Secrets (Epic Explorer)",
                        "Cosmic Space & Science Thriller (Universe Wonders)",
                        "Future Tech & AI Revolution (Mind-Blowing Facts)",
                        "Dark Psychology & Stoic Mindset (High Retention)"
                    ],
                    index=0,
                    key="select_ai_script_tone"
                )
            with ai_t2:
                st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
                btn_run_ai_script = st.button("✨ Write Script with AI", type="primary", use_container_width=True, key="btn_run_ai_script")

            # Dual Channel Multiplier Section
            st.markdown("<div style='margin-top:10px; padding-top:10px; border-top:1px dashed #CBD5E1;'></div>", unsafe_allow_html=True)
            dc_col1, dc_col2 = st.columns([3, 2])
            with dc_col1:
                st.markdown("""
                <span style="font-size:0.82rem; font-weight:700; color:#1E293B;">🌐 Dual-Channel Multiplier:</span>
                <span style="font-size:0.78rem; color:#64748B;">Run 1 Hindi channel + 1 English channel with zero extra effort!</span>
                """, unsafe_allow_html=True)
            with dc_col2:
                btn_translate_script = st.button("🔄 Translate Script (Hindi ⇋ English)", use_container_width=True, key="btn_translate_script_dc")

            if btn_run_ai_script:
                with st.spinner("🧠 Writing high-retention script with AI..."):
                    d_mins = 1
                    if "3 min" in duration_opt:
                        d_mins = 3
                    elif "5 min" in duration_opt:
                        d_mins = 5
                    elif "10 min" in duration_opt:
                        d_mins = 10
                    elif "15 min" in duration_opt:
                        d_mins = 15
                    elif "20 min" in duration_opt:
                        d_mins = 20

                    new_script = generate_ai_script(
                        topic=gen_topic,
                        duration_mins=d_mins,
                        language=lang_opt,
                        tone=tone_opt
                    )
                    if new_script:
                        st.session_state.active_script_content = new_script
                        st.session_state.custom_main_topic = gen_topic
                        st.session_state.pending_video_title = gen_topic
                        num_lines = len([l for l in new_script.splitlines() if l.strip()])
                        st.toast(f"🎉 Generated {num_lines}-scene script for {duration_opt.split('(')[0].strip()}!", icon="✨")
                        st.rerun()


            if btn_translate_script:
                curr_txt = st.session_state.get("active_script_content", "") or ""
                if not curr_txt.strip():
                    st.warning("Please enter or generate a script first to translate!")
                else:
                    with st.spinner("🌐 Translating script for second channel..."):
                        has_devanagari = any('\u0900' <= ch <= '\u097F' for ch in curr_txt)
                        target_lang = "English" if has_devanagari else "Hindi"
                        translated = translate_script_free(curr_txt, target_lang=target_lang)
                        if translated and translated.strip():
                            st.session_state.active_script_content = translated
                            st.toast(f"✅ Translated to {target_lang}! Ready for Dual Channel.", icon="🌐")
                            st.rerun()

        # 2. Script Input directly below Title
        initial_script = st.session_state.get("active_script_content", "")


        col_tip_l, col_tip_r = st.columns([3, 2])
        with col_tip_l:
            st.markdown("""
            <div style="margin-top: 10px; margin-bottom: 4px;">
                <span style="font-size: 0.95rem; font-weight: 700; color: #0F172A;">✏️ Your script <span style="font-size: 0.8rem; font-weight: 500; color: #64748B;">(One line = one scene)</span></span>
            </div>
            """, unsafe_allow_html=True)
        with col_tip_r:
            sub_c1, sub_c2 = st.columns(2)
            with sub_c1:
                with st.popover("🔥 Viral Hooks"):
                    topic_display = (user_title_val or "").strip() or "इस विषय"
                    st.markdown(f"**⚡ 30-Sec Viral Hooks for `{topic_display}`:**")

                    hk1 = f"अगर आपको लगता है कि आप {topic_display} की पूरी कहानी जानते हैं, तो रुकिए।\nक्योंकि हाल ही में वैज्ञानिकों ने एक ऐसा गुप्त दस्तावेज खोजा है, जो हमारे पूरे इतिहास को हिलाकर रख देगा।\nक्या सचमुच सदियों से हमसे एक बहुत बड़ा सच छुपाया गया था?"
                    hk2 = f"साल 1932 में, {topic_display} के सबसे प्रतिबंधित हिस्से में एक गुप्त टीम भेजी गई थी।\nलेकिन वहां उन्हें जो मिला, उसे देखकर अधिकारियों ने उस पूरी फाइल को हमेशा के लिए सील कर दिया।\nआज के इस वीडियो में, हम उस सीलबंद फाइल के 3 सबसे चौंकाने वाले खुलासे करेंगे।"
                    hk3 = f"What if everything you were taught about {topic_display} is a complete lie?\nModern experts admit that the official explanation is mathematically impossible.\nThe deeper you dig into this mystery, the more terrifying human history becomes."

                    st.markdown("**1. 🕵️ The Forbidden File Hook:**")
                    st.caption(hk2.splitlines()[0][:70] + "...")
                    if st.button("➕ Insert Hook 1", key="btn_ins_hk1", use_container_width=True):
                        st.session_state.active_script_content = (hk2 + "\n" + (initial_script or "")).strip()
                        st.rerun()

                    st.markdown("**2. ⚡ The Shocking Truth Hook:**")
                    st.caption(hk1.splitlines()[0][:70] + "...")
                    if st.button("➕ Insert Hook 2", key="btn_ins_hk2", use_container_width=True):
                        st.session_state.active_script_content = (hk1 + "\n" + (initial_script or "")).strip()
                        st.rerun()

                    st.markdown("**3. 🎬 English Documentary Hook:**")
                    st.caption(hk3.splitlines()[0][:70] + "...")
                    if st.button("➕ Insert Hook 3", key="btn_ins_hk3", use_container_width=True):
                        st.session_state.active_script_content = (hk3 + "\n" + (initial_script or "")).strip()
                        st.rerun()

            with sub_c2:
                with st.popover("💡 Tips"):
                    st.markdown("""
                    **Scriptwriting Tips:**
                    - **1 Line = 1 Scene** (~3–5 seconds of video each).
                    - Write engaging sentences describing clear visual action.
                    - Avoid punctuation clutter or emojis for smoothest voice synthesis.
                    """)

        script_input = st.text_area(
            "Your Script",
            value=initial_script,
            height=190,
            placeholder="Type or paste your script line by line...\nEach line automatically gets matched with 1080p footage, photo motion, and synced human voice narration.",
            label_visibility="collapsed"
        )

        curr_script_preview = script_input or ""
        line_count = len([line.strip() for line in curr_script_preview.split('\n') if line.strip()])
        char_count = len(curr_script_preview)

        # Determine effective main topic: User-entered title takes 100% precedence;
        # otherwise dynamically detect from the CURRENT script content.
        main_topic_input = (user_title_val or "").strip()
        generic_placeholders = {"youtube_video", "youtube video", "untitled", "video", "asset", "project", "cinematic documentary", "cinematic", ""}
        if main_topic_input.lower() in generic_placeholders:
            main_topic_input = ""
        if not main_topic_input and script_input.strip():
            try:
                from script_parser import detect_script_main_topic
                detected = detect_script_main_topic(script_input)
                if detected and detected.lower() not in generic_placeholders:
                    main_topic_input = detected
            except Exception:
                pass
        if not main_topic_input:
            stored_topic = (st.session_state.get("custom_main_topic", "") or "").strip()
            if stored_topic.lower() not in generic_placeholders:
                main_topic_input = stored_topic
        if not main_topic_input and script_input.strip():
            first_lines = [l.strip() for l in script_input.split('\n') if l.strip()]
            if first_lines:
                cand = re.sub(r'^[0-9\.\-\:\#\*\s]+', '', first_lines[0])[:60].strip()
                if cand and cand.lower() not in generic_placeholders:
                    main_topic_input = cand
        if not main_topic_input:
            main_topic_input = "Cinematic Documentary"

        st.session_state.custom_main_topic = main_topic_input
        st.session_state.current_topic = main_topic_input

        col_inf_l, col_inf_r = st.columns([3.5, 1.2])
        with col_inf_l:
            st.markdown(f"""
            <div style="margin-top: 4px; margin-bottom: 10px;">
                <span style="font-size: 0.78rem; font-weight: 600; color: #64748B;">{line_count} lines • Visual Anchor: <b style="color:#4F46E5;">{main_topic_input}</b> • <span style="background: #DCFCE7; color: #166534; padding: 2px 7px; border-radius: 4px; font-weight: 700;">🎯 0–3m Topic-Lock Active</span></span>
            </div>
            """, unsafe_allow_html=True)
        with col_inf_r:
            with st.popover("📄 Example scripts"):
                st.markdown("**Load Sample Niche Script:**")
                for ex_name, ex_script in list(SAMPLE_PRESETS.items())[:3]:
                    if st.button(f"Load: {ex_name}", key=f"btn_load_ex_{slugify(ex_name)}", use_container_width=True):
                        st.session_state.active_script_content = ex_script
                        st.session_state.custom_main_topic = ex_name
                        st.session_state.current_topic = ex_name
                        st.session_state.pending_video_title = ex_name
                        st.rerun()


        # Row 2: Voice narrator, Video ratio, Footage mix
        col_c1, col_c2, col_c3 = st.columns(3)
        with col_c1:
            voice_keys = list(VOICE_CATALOG.keys())
            curr_v = st.session_state.get("selected_voice", DEFAULT_VOICE)
            idx_v = voice_keys.index(curr_v) if curr_v in voice_keys else 0
            col_v_dd, col_v_btn = st.columns([4, 1])
            with col_v_dd:
                selected_voice = st.selectbox(
                    "🎙️ Voice narrator",
                    options=voice_keys,
                    format_func=lambda k: VOICE_CATALOG.get(k, k).split('(')[0].strip(),
                    index=idx_v
                )
                st.session_state.selected_voice = selected_voice
                if selected_voice.startswith("elevenlabs_") and not (elevenlabs_key or os.environ.get("ELEVENLABS_API_KEY", "")).strip():
                    st.caption("🔑 ElevenLabs key नाही — मोफत Neural Storyteller वापरला जाईल.")
                elif selected_voice.startswith("openai_") and not (openai_key or os.environ.get("OPENAI_API_KEY", "")).strip().startswith("sk-"):
                    st.caption("🔑 OpenAI key नाही — मोफत Neural Storyteller वापरला जाईल.")
            with col_v_btn:
                st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
                if st.button("▶️", help="Preview sample voice", key="btn_quick_voice_play"):
                    sample_file = DOWNLOADS_DIR / f"sample_{selected_voice}.mp3"
                    if not sample_file.exists():
                        if "mr-IN" in selected_voice:
                            p_txt = "नमस्कार मित्रांनो. हे व्हॉईसओव्हर तुमच्या युट्यूब व्हिडिओसाठी तयार आहे."
                        elif "hi-IN" in selected_voice:
                            p_txt = "नमस्ते दोस्तों. यह वॉइसओवर आपके यूट्यूब वीडियो के लिए तैयार है."
                        elif "en-IN" in selected_voice:
                            p_txt = "Hello creators. This Hinglish voiceover is ready for your YouTube video."
                        else:
                            p_txt = "From 1939 to 1945, one turning point changed human history forever."
                        generate_human_voiceover(p_txt, sample_file, voice=selected_voice, elevenlabs_key=elevenlabs_key, openai_key=openai_key, retention_beat="hook")
                    if sample_file.exists():
                        st.audio(str(sample_file), format="audio/mp3", autoplay=True)
            with st.expander("🎤 Own Real Voice Upload (Optional)", expanded=False):
                custom_voice_file = st.file_uploader(
                    "Upload recorded voiceover (.mp3 / .wav)",
                    type=["mp3", "wav", "m4a"],
                    key="uploader_custom_voice",
                    help="100% real human voice: upload your own recording and scenes will auto-sync proportionally across your audio."
                )

        with col_c2:
            idx_ratio = 0
            if "9:16" in cur_ratio:
                idx_ratio = 1
            elif "1:1" in cur_ratio:
                idx_ratio = 2
            format_choice = st.selectbox(
                "🖥️ Video ratio",
                options=[
                    "16:9 Landscape (YouTube)",
                    "9:16 Portrait (Shorts/Reels)",
                    "1:1 Square (Social)"
                ],
                index=idx_ratio,
                key="select_video_ratio"
            )
            if "16:9" in format_choice:
                target_w, target_h = 1920, 1080
                orientation = "horizontal"
            elif "9:16" in format_choice:
                target_w, target_h = 1080, 1920
                orientation = "vertical"
            else:
                target_w, target_h = 1080, 1080
                orientation = "all"

        with col_c3:
            global_media_pref = st.selectbox(
                "🎞️ Footage mix",
                ["ai_flux", "hybrid_ai", "invideo_mix", "both", "video", "image"],
                format_func=lambda x: {
                    "ai_flux": "🎨 100% Custom AI Visuals (FLUX 8K Exact Match - Free)",
                    "hybrid_ai": "⚡ Smart Hybrid (50% Stock Video + 50% FLUX AI)",
                    "invideo_mix": "🎯 Smart 60% Video / 40% Photo",
                    "both": "🎬 Best Available 1080p",
                    "video": "🎥 100% Videos Only",
                    "image": "📸 100% Photos Only"
                }.get(x, x),
                index=2,
                key="sel_footage_mix"
            )

        # Row 3: Subtitle Style, Position, Size & Live Normal-Screen Preview (Before Video Creation)
        st.markdown("""
        <div style="margin-top: 12px; margin-bottom: 6px;">
            <span style="font-size: 0.92rem; font-weight: 700; color: #0F172A;">💬 Subtitle Style & Live Screen Preview <span style="font-size: 0.78rem; font-weight: 500; color: #64748B;">(See exact look & position on screen before rendering)</span></span>
        </div>
        """, unsafe_allow_html=True)
        sub_opt_col, sub_prev_col = st.columns([1.15, 1.35])
        with sub_opt_col:
            burn_subtitles = st.checkbox("Show Subtitles on Video", value=True, key="chk_main_burn_subs")
            subtitle_style_choice = st.selectbox(
                "Subtitle Style",
                [
                    "🔥 Hormozi Viral Pop (Bold Impact + Neon Yellow/Cyan)",
                    "✨ MrBeast Dynamic (Impact + Emerald Green/Gold)",
                    "🚀 Creator Viral (Classic Yellow Accent)",
                    "📜 Documentary Clean (Translucent Gold)",
                    "🎬 Studio Box (Translucent Dark Banner)",
                    "🚫 Clean Floating (No Box + Bold Shadow)",
                    "✨ Minimal Clean (Drop Shadow)"
                ],
                index=0,
                disabled=not burn_subtitles,
                key="sel_main_sub_style",
            )
            sub_c_pos, sub_c_sz = st.columns(2)
            with sub_c_pos:
                subtitle_position = st.selectbox(
                    "Screen Position",
                    ["Bottom", "Center / Middle", "Top"],
                    index=0,
                    disabled=not burn_subtitles,
                    key="sel_main_sub_pos",
                )
            with sub_c_sz:
                sub_size_choice = st.selectbox(
                    "Text Size",
                    ["Compact (0.85x)", "Standard (1.0x)", "Large Viral (1.20x)"],
                    index=1,
                    disabled=not burn_subtitles,
                    key="sel_main_sub_size",
                )
            subtitle_scale = 0.85 if "0.85" in sub_size_choice else (1.20 if "1.20" in sub_size_choice else 1.0)

        with sub_prev_col:
            try:
                from PIL import Image, ImageDraw
                import tempfile

                if target_h > target_w:
                    pw, ph = 360, 640
                elif target_w == target_h:
                    pw, ph = 480, 480
                else:
                    pw, ph = 640, 360

                # Build sleek mock documentary scene frame in memory
                mock_bg = Image.new("RGBA", (pw, ph), (16, 24, 42, 255))
                bg_draw = ImageDraw.Draw(mock_bg)
                for yy in range(0, ph, 4):
                    rr = yy / max(1, ph)
                    bg_draw.line([(0, yy), (pw, yy)], fill=(int(15 + 22 * rr), int(22 + 28 * rr), int(40 + 44 * rr), 255), width=4)
                # Subtle horizon / architectural silhouette so screen looks like real documentary footage
                bg_draw.ellipse([int(pw * 0.15), int(ph * 0.12), int(pw * 0.85), int(ph * 0.72)], fill=(30, 45, 76, 110))
                bg_draw.polygon([(0, ph), (int(pw * 0.25), int(ph * 0.56)), (int(pw * 0.52), ph)], fill=(12, 18, 32, 200))
                bg_draw.polygon([(int(pw * 0.42), ph), (int(pw * 0.72), int(ph * 0.48)), (pw, ph)], fill=(10, 15, 28, 220))

                sample_lines = [l.strip() for l in (script_input or "").splitlines() if l.strip()]
                sample_line = sample_lines[0] if sample_lines else (
                    f"Wait, what if everything about {main_topic_input or 'this ancient mystery'} is a hidden truth?"
                )
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                    tmp_ov_path = Path(tf.name)
                try:
                    create_overlay_image(
                        width=pw,
                        height=ph,
                        scene_no="01",
                        output_png=tmp_ov_path,
                        scene_text=sample_line[:110] if burn_subtitles else None,
                        show_badge=burn_badge,
                        badge_style=badge_style,
                        badge_position=badge_position,
                        show_subtitle=burn_subtitles,
                        subtitle_style=subtitle_style_choice,
                        epistemic_tag="speculation" if show_epistemic_badges else "",
                        subtitle_position=subtitle_position,
                        subtitle_scale=subtitle_scale,
                    )
                    if tmp_ov_path.exists():
                        with Image.open(tmp_ov_path) as ov_img:
                            ov_rgba = ov_img.convert("RGBA")
                            composed = Image.alpha_composite(mock_bg, ov_rgba).convert("RGB")
                            buf = io.BytesIO()
                            composed.save(buf, format="JPEG", quality=88)
                            st.image(buf.getvalue(), caption=f"Live {target_w}x{target_h} Screen Preview ({subtitle_position})", use_container_width=True)
                finally:
                    tmp_ov_path.unlink(missing_ok=True)
            except Exception as prev_err:
                st.caption(f"Preview unavailable: {prev_err}")

        # -------------------------------------------------------------
        # 🎬 OPTION 2: DIRECTOR SCENE TIMELINE & RE-ROLL VISUALS
        # -------------------------------------------------------------
        with st.expander("🎬 Director Scene Timeline & Re-roll Visuals (Optional Preview & Customization)", expanded=False):
            st.markdown("""
            <div style="font-size:0.86rem; color:#475569; margin-bottom:12px;">
                <b>Director Mode:</b> Review scenes before rendering. You can re-roll individual scene visuals or customize keywords on the fly!
            </div>
            """, unsafe_allow_html=True)

            raw_script_for_preview = (script_input or "").strip()
            if not raw_script_for_preview:
                st.info("💡 Write or auto-generate a script above to preview the scene timeline here.")
            else:
                parsed_for_timeline = parse_script_to_scenes(
                    raw_script_for_preview,
                    main_topic=main_topic_input,
                    default_media=global_media_pref
                )

                if "director_custom_assets" not in st.session_state:
                    st.session_state.director_custom_assets = {}

                st.caption(f"Showing {len(parsed_for_timeline)} scenes parsed from script. Click '🎲 Re-roll Visual' on any scene to generate a fresh FLUX 8K visual.")

                preview_limit = min(15, len(parsed_for_timeline))
                for sc_idx, sc_item in enumerate(parsed_for_timeline[:preview_limit]):
                    sc_no = sc_item.get("no", str(sc_idx+1).zfill(2))
                    col_sc1, col_sc2, col_sc3 = st.columns([1, 4, 2])
                    with col_sc1:
                        st.markdown(f"<div style='font-weight:800; color:#4F46E5; font-size:1.05rem; padding-top:6px;'>#{sc_no}</div>", unsafe_allow_html=True)
                        st.caption(f"{sc_item.get('duration', 4.0)}s · {sc_item.get('type', 'hybrid')}")
                    with col_sc2:
                        st.markdown(f"**Line:** {sc_item.get('text', '')}")
                        ep_tag = sc_item.get("epistemic_tag", "unknown")
                        sh_type = sc_item.get("shot_type", "medium_context")
                        per_lbl = sc_item.get("historical_period", "")
                        st.caption(f"🔍 Anchor: `{sc_item.get('keyword', '')}` · 🎥 `{sh_type}` · 🏷️ `{ep_tag}`" + (f" · ⏳ `{per_lbl}`" if per_lbl else ""))
                        if sc_item.get("search_queries"):
                            st.caption(f"🌐 Contextual Queries: {', '.join(sc_item['search_queries'][:2])}")
                    with col_sc3:
                        custom_asset = st.session_state.director_custom_assets.get(sc_no)
                        if custom_asset and Path(custom_asset).exists():
                            st.image(str(custom_asset), caption=f"Re-rolled #{sc_no}", use_container_width=True)

                        btn_reroll = st.button(f"🎲 Re-roll #{sc_no}", key=f"btn_reroll_{sc_no}", use_container_width=True)
                        if btn_reroll:
                            with st.spinner(f"Rendering fresh 8K visual for Scene #{sc_no}..."):
                                reroll_dest = DOWNLOADS_DIR / f"director_reroll_{sc_no}_{int(time.time())}.jpg"
                                flux_prompt = sc_item.get("dalle_prompt") or f"{sc_item.get('keyword', main_topic_input)}, cinematic 8k masterpiece"
                                img_res = generate_ai_image(flux_prompt, dest_path=reroll_dest)
                                if img_res and reroll_dest.exists() and reroll_dest.stat().st_size > 0:
                                    st.session_state.director_custom_assets[sc_no] = str(reroll_dest)
                                    st.toast(f"🎨 Scene #{sc_no} visual re-rolled successfully!", icon="🎲")
                                    st.rerun()
                                else:
                                    st.warning(f"Could not generate visual for #{sc_no}")

                if len(parsed_for_timeline) > preview_limit:
                    st.caption(f"... and {len(parsed_for_timeline) - preview_limit} more scenes will be automatically rendered in full video.")

        # Row 4: Feature Badges & Audio Quick Controls
        col_fb1, col_fb2 = st.columns([3.5, 1.5])
        with col_fb1:
            st.markdown("""
            <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 18px 0 20px 0;">
                <div class="feat-pill"><span class="feat-tag-hd">HD</span> 1080p output</div>
                <div class="feat-pill"><span>🖼️</span> Auto scene matching</div>
                <div class="feat-pill"><span>〰️</span> Voice sync</div>
                <div class="feat-pill"><span>🛡️</span> Royalty-free media</div>
            </div>
            """, unsafe_allow_html=True)
        with col_fb2:
            with st.popover("🎚️ Audio Mix (BGM & SFX)"):
                st.markdown("**🔊 Studio Audio Controls:**")
                st.caption(f"🎵 BGM Volume: `{bgm_volume:.2f}`")
                st.caption(f"⚡ SFX Whoosh/Boom: `{sfx_volume:.2f}`")
                st.markdown("""
                *Adjust volume sliders in the left sidebar for fine-tuned decibel balance between voiceover, music, and cinematic transition whooshes.*
                """)


        # Row 4b: Autonomous Expert Agent Toggles (Step 0 Viral Hook + Per-Step Quality Agents)
        col_ag1, col_ag2 = st.columns(2)
        with col_ag1:
            auto_viral_hook = st.checkbox(
                "⚡ Step 0: Auto Viral Hook at Start",
                value=True,
                key="chk_auto_viral_hook",
                help="If your script opens with a weak greeting (e.g. 'Hello everyone'), automatically crafts & adds a script-grounded 3-5s cold-open Viral Hook at Scene 1."
            )
        with col_ag2:
            enable_expert_agents = st.checkbox(
                "🤖 Expert Self-Check Agents per Step",
                value=True,
                key="chk_expert_agents",
                help="Each stage reviews its own output and auto-retries weak search scores, duplicates, or fallback cards before encoding."
            )

        # Row 5: Action Buttons
        col_act1, col_act2, col_act3 = st.columns([2.5, 1.8, 1.2])
        with col_act1:
            trigger_1click = st.button(
                "🪄 Generate video ➔",
                type="primary",
                use_container_width=True,
                help="Automatically finds best 1080p clips, adds voiceover & music, and builds complete video."
            )
        with col_act2:
            trigger_preview = st.button(
                "⚡ Scene 1 Preview (3s)",
                type="secondary",
                use_container_width=True,
                help="Renders just Scene 1 in 3 seconds to preview voice, subtitles, and font before rendering full video."
            )
        with col_act3:
            btn_save_draft = st.button(
                "🔖 Save draft",
                type="secondary",
                use_container_width=True
            )
            if btn_save_draft:
                st.session_state.active_script_content = script_input
                st.session_state.custom_main_topic = main_topic_input
                st.toast("✅ Draft saved successfully!", icon="🔖")

        st.markdown("""
        <div style="text-align: center; font-size: 0.78rem; font-weight: 600; color: #94A3B8; margin-top: 10px;">
            Turn your ideas into stunning videos with the power of AI
        </div>
        """, unsafe_allow_html=True)

    if trigger_preview:
        if not script_input.strip():
            st.warning("Please enter or select a script first.")
        else:
            with st.spinner("⚡ Rendering 3-second Scene 1 Preview with GPU acceleration..."):
                preview_params = {
                    "script_text": script_input,
                    "main_topic": main_topic_input,
                    "media_pref": global_media_pref,
                    "speed_mult": speed_multiplier,
                    "tts_rate": tts_rate_str,
                    "voice_name": selected_voice,
                    "pb_key": pixabay_key,
                    "pexels_key": pexels_key,
                    "ai_key": openai_key,
                    "eleven_key": elevenlabs_key,
                    "tw": target_w,
                    "th": target_h,
                    "orient": orientation,
                    "fit_m": fit_mode,
                    "kb_style": ken_burns_style,
                    "b_badge": burn_badge,
                    "b_style": badge_style,
                    "b_pos": badge_position,
                    "b_subs": burn_subtitles,
                    "sub_style": subtitle_style_choice,
                    "sub_pos": subtitle_position,
                    "sub_scale": subtitle_scale,
                    "color_grade_preset": color_grade_preset,
                    "sfx_vol": sfx_volume
                }
                res_prev = render_preview_scene_1(preview_params)
                if res_prev and res_prev.exists():
                    st.session_state.preview_video = str(res_prev)
                    st.toast("⚡ Scene 1 Preview Ready!", icon="🎬")
                    st.rerun()
                else:
                    st.error("❌ Could not render scene preview.")

    if trigger_1click:
        if not script_input.strip():
            st.warning("Please enter or select a script first.")
        elif not pixabay_key:
            st.error("Please ensure the Pixabay API key is set in the sidebar.")
        elif BackgroundRenderManager.is_running():
            st.warning("⚠️ A video generation job is already running in the background. Please wait or cancel it first.")
        else:
            st.session_state["user_cleared_video"] = False
            # Clean up old video files and job directories from disk before starting new video
            remove_old_video_files(delete_current=True)
            for k in ["merged_video", "assets_zip", "parsed_scenes", "scene_assets", "selected_assets", "youtube_seo_kit"]:
                st.session_state.pop(k, None)

            # Prevent mobile phone screen from sleeping if browser kept active
            st.components.v1.html(
                """<script>
                if ('wakeLock' in navigator) {
                    navigator.wakeLock.request('screen').catch(function(){});
                }
                </script>""",
                height=0
            )
            # If custom BGM was uploaded, write to downloads folder for detached background thread
            custom_bgm_path = None
            if custom_bgm_file is not None:
                try:
                    c_bgm_dest = DOWNLOADS_DIR / f"upload_bgm_{int(time.time())}.mp3"
                    with open(c_bgm_dest, "wb") as f_bgm:
                        f_bgm.write(custom_bgm_file.getvalue())
                    custom_bgm_path = str(c_bgm_dest)
                except Exception as bgm_e:
                    print(f"Error saving custom BGM: {bgm_e}")

            custom_voice_saved_path = None
            if custom_voice_file is not None:
                try:
                    v_ext = Path(custom_voice_file.name).suffix or ".mp3"
                    c_v_dest = DOWNLOADS_DIR / f"upload_voice_{int(time.time())}{v_ext}"
                    with open(c_v_dest, "wb") as f_cv:
                        f_cv.write(custom_voice_file.getvalue())
                    custom_voice_saved_path = str(c_v_dest)
                except Exception as cv_up_e:
                    print(f"Error saving custom voiceover: {cv_up_e}")

            # Pass any custom director re-rolled visual assets
            existing_custom_assets = {}
            if st.session_state.get("director_custom_assets"):
                for sc_no_k, a_path in st.session_state["director_custom_assets"].items():
                    if a_path and Path(a_path).exists():
                        existing_custom_assets[sc_no_k] = {
                            "type": "image",
                            "download": a_path,
                            "preview": a_path,
                            "user": "Director_AI_FLUX",
                            "id": f"director_custom_{sc_no_k}"
                        }

            job_params = {
                "script_text": script_input,
                "main_topic": main_topic_input,
                "media_pref": global_media_pref,
                "speed_mult": speed_multiplier,
                "tts_rate": tts_rate_str,
                "voice_name": selected_voice,
                "do_voice": enable_voiceover,
                "pb_key": pixabay_key,
                "pexels_key": pexels_key,
                "ai_key": openai_key,
                "eleven_key": elevenlabs_key,
                "tw": target_w,
                "th": target_h,
                "orient": orientation,
                "fit_m": fit_mode,
                "kb_style": ken_burns_style,
                "b_badge": burn_badge,
                "b_style": badge_style,
                "b_pos": badge_position,
                "b_subs": burn_subtitles,
                "sub_style": subtitle_style_choice,
                "sub_pos": subtitle_position,
                "sub_scale": subtitle_scale,
                "p_buffer": pause_buffer,
                "bgm_k": selected_bgm_key,
                "custom_bgm": custom_bgm_path,
                "bgm_vol": bgm_volume,
                "ambient_k": selected_ambient_key,
                "sfx_vol": sfx_volume,
                "niche_k": active_niche_k,
                "color_grade_preset": color_grade_preset,
                "transition_mode": transition_mode,
                "ducking_ratio": ducking_ratio,
                "enable_documentary_graphics": enable_documentary_graphics,
                "show_epistemic_badges": show_epistemic_badges,
                "pronunciation_glossary": audio_qc.parse_pronunciation_glossary(pronunciation_glossary_raw) if "audio_qc" in globals() else __import__("audio_qc").parse_pronunciation_glossary(pronunciation_glossary_raw),
                "enable_nasa": enable_nasa,
                "enable_archive": enable_archive,
                "auto_viral_hook": auto_viral_hook,
                "enable_expert_agents": enable_expert_agents,
                "custom_voice_path": custom_voice_saved_path,
                "existing_selected_assets": existing_custom_assets if existing_custom_assets else None,
            }
            st.session_state.active_script_content = script_input
            st.session_state.custom_main_topic = main_topic_input
            ok, j_id = BackgroundRenderManager.start_job(job_params, run_full_auto_video_pipeline)

            if ok:
                st.toast("🚀 Video render started in background!", icon="⚡")
                st.rerun()
            else:
                st.error(f"❌ Could not start background render: {j_id}")

    # ⚡ Scene 1 Quick Preview Player
    if st.session_state.get("preview_video"):
        prev_p = Path(st.session_state.preview_video)
        if prev_p.exists():
            st.markdown("""
            <div style="background:#F0FDF4; border:1px solid #86EFAC; border-radius:12px; padding:12px 16px; margin: 14px 0 10px 0;">
                <div style="display:flex; align-items:center; justify-content:space-between;">
                    <span style="font-weight:800; color:#15803D; font-size:0.95rem;">⚡ Scene 1 Quick Preview Ready</span>
                    <span style="font-size:0.75rem; font-weight:700; color:#15803D; background:#DCFCE7; padding:2px 8px; border-radius:999px;">● GPU Accelerated</span>
                </div>
                <div style="font-size:0.8rem; color:#4B5563; margin-top:4px;">
                    Review your voiceover, subtitle typography, and visuals in this 3-second sample clip before rendering the full video.
                </div>
            </div>
            """, unsafe_allow_html=True)
            col_prev_v, col_prev_act = st.columns([2.5, 1])
            with col_prev_v:
                st.video(str(prev_p))
            with col_prev_act:
                with open(prev_p, "rb") as _f_prev:
                    st.download_button(
                        label="⬇️ Download Preview",
                        data=_f_prev.read(),
                        file_name="scene_1_preview.mp4",
                        mime="video/mp4",
                        key="btn_dl_scene_prev",
                        use_container_width=True
                    )
                if st.button("❌ Close Preview", key="btn_close_scene_prev", use_container_width=True):
                    st.session_state.pop("preview_video", None)
                    st.rerun()

    # Quick Download & Location Banner (Right under generate button so users never miss it)
    if st.session_state.get("merged_video"):
        bot_video_path = Path(st.session_state.merged_video)
        if bot_video_path.exists():
            active_topic_name = st.session_state.get("custom_main_topic") or "YouTube_Video"
            b_slug = slugify(active_topic_name)
            bot_mb = round(bot_video_path.stat().st_size / (1024 * 1024), 2)
            st.markdown(f"""
            <div style="background:#F0FDF4; border:1px solid #86EFAC; border-radius:12px; padding:12px 16px; margin: 14px 0 10px 0;">
                <div style="display:flex; align-items:center; justify-content:space-between;">
                    <span style="font-weight:800; color:#166534; font-size:0.95rem;">🎬 Video Ready ({bot_mb} MB)!</span>
                    <span style="font-size:0.75rem; font-weight:700; color:#15803D; background:#DCFCE7; padding:2px 8px; border-radius:999px;">● Ready</span>
                </div>
                <div style="font-size:0.8rem; color:#4B5563; margin-top:4px;">
                    Saved at: <code>downloads/{bot_video_path.name}</code>. Download or open below.
                </div>
            </div>
            """, unsafe_allow_html=True)
            col_bot_dl1, col_bot_dl2, col_bot_dl3, col_bot_dl4 = st.columns([2, 1.5, 1.2, 1.3])
            with col_bot_dl1:
                render_file_download_button(
                    file_path=bot_video_path,
                    label=f"⬇️ Download Video ({b_slug}_Video.mp4)",
                    file_name=f"{b_slug}_Video.mp4",
                    mime="video/mp4",
                    key="btn_bottom_quick_dl_vid",
                    button_type="primary",
                    use_container_width=True,
                )
            with col_bot_dl2:
                if st.session_state.get("assets_zip") and Path(st.session_state.assets_zip).exists():
                    bot_zip_path = Path(st.session_state.assets_zip)
                    render_file_download_button(
                        file_path=bot_zip_path,
                        label="📦 Download ZIP",
                        file_name=f"{b_slug}_Assets.zip",
                        mime="application/zip",
                        key="btn_bottom_quick_dl_zip",
                        use_container_width=True,
                    )
            with col_bot_dl3:
                if st.button("📂 Open Folder", key="btn_bot_open_folder", use_container_width=True, help="Opens the folder containing your video in Windows File Explorer"):
                    try:
                        subprocess.Popen(f'explorer.exe /select,"{str(bot_video_path.resolve())}"')
                    except Exception as b_err:
                        st.info(f"File path: {str(bot_video_path.resolve())}")
            with col_bot_dl4:
                if st.button("✨ New Video", key="btn_bottom_new_video", use_container_width=True, help="Purani video aur files ko disk se remove karke fresh video start karein"):
                    remove_old_video_files(delete_current=True)
                    for k in ["merged_video", "assets_zip", "parsed_scenes", "scene_assets", "selected_assets", "youtube_seo_kit", "custom_main_topic", "current_topic", "active_script_content", "csv_merged", "csv_zip", "director_custom_assets"]:
                        st.session_state.pop(k, None)
                    st.session_state.pending_video_title = ""
                    st.session_state["user_cleared_video"] = True
                    st.toast("🗑️ Purani video aur temporary files remove kar di gayi!", icon="✨")
                    st.rerun()


# =====================================================================
# TAB 2: CSV BATCH ASSET FINDER
# =====================================================================
with tab2:
    st.markdown("""
    <div class="section-title">
        <span>Batch Search from CSV</span>
        <span class="section-badge">Batch Pipeline</span>
    </div>
    <div style="color:#64748B; font-size:0.92rem; margin-bottom:16px;">
        Upload a structured CSV with columns: <code style="color:#2563EB; font-family:'JetBrains Mono';">No, Description, Type, Duration, Orientation</code>
    </div>
    """, unsafe_allow_html=True)

    sample_csv = "No,Description,Type,Duration,Orientation\n01,Ancient pyramid exterior,video,5,landscape\n02,Workers building pyramid,video,5,landscape\n03,Egyptian hieroglyphs,image,4,landscape\n04,Inside pharaoh tomb,video,5,landscape\n"
    
    col_csv_dl, col_csv_info = st.columns([2, 3])
    with col_csv_dl:
        st.download_button("⬇️ Download Sample CSV Template", sample_csv, "sample_assets.csv", "text/csv", use_container_width=True)

    uploaded_csv = st.file_uploader("Upload CSV File", type=["csv"], key="csv_uploader")
    if uploaded_csv:
        csv_rows = list(csv.DictReader(io.StringIO(uploaded_csv.getvalue().decode('utf-8-sig'))))
        st.dataframe(csv_rows, use_container_width=True)

        st.write("")
        if st.button("🔎 Search Assets for CSV Rows", type="primary", key="btn_csv_search", use_container_width=True):
            st.session_state.csv_results = {}
            bar = st.progress(0.0)
            for i, r in enumerate(csv_rows):
                no = str(r.get('No') or i + 1).zfill(2)
                q = r.get('Description', '')
                media_t = 'image' if str(r.get('Type') or '').lower().strip() in ['image', 'photo', 'picture'] else 'video'
                orient = (r.get('Orientation') or 'landscape').lower()
                o_val = 'horizontal' if orient == 'landscape' else ('vertical' if orient == 'portrait' else 'all')
                
                res = safe_search_assets(q, key=pixabay_key, media_type=media_t, orientation=o_val, per_page=10, openai_key=openai_key)
                st.session_state.csv_results[no] = {'row': r, 'results': res}
                bar.progress((i + 1) / len(csv_rows))
            bar.empty()
            st.success("✅ CSV Asset Search Complete!")
            st.rerun()

    if st.session_state.get("csv_results"):
        st.markdown("""
        <div style="margin-top: 24px;"></div>
        <div class="section-title">
            <span>Select CSV Assets & Download / Merge</span>
            <span class="section-badge">Batch Selection</span>
        </div>
        """, unsafe_allow_html=True)
        
        csv_res = st.session_state.csv_results
        csv_picks = {}

        for no, item in csv_res.items():
            r = item['row']
            res_list = item['results']
            
            st.markdown(f"""
            <div class="scene-header-bar">
                <div style="display:flex; align-items:center; gap:12px;">
                    <span class="scene-badge-num">#{no}</span>
                    <span class="scene-quote">{r.get('Description', '')}</span>
                </div>
            </div>
            """, unsafe_allow_html=True)
            
            if not res_list:
                st.warning("No asset found. Try refining the description in your CSV.")
                continue

            labels = [f"Option {i+1}: {x['source']} · {x.get('author','')} ({x['type'].upper()})" for i, x in enumerate(res_list[:5])]
            sel = st.radio(f"Select asset for #{no}", range(len(labels)), format_func=lambda i: labels[i], key=f"csv_pick_{no}")
            csv_picks[no] = res_list[sel]
            if res_list[sel].get('preview'):
                st.image(res_list[sel]['preview'], width=280)

        st.write("")
        c_dl, c_merge = st.columns(2)
        with c_dl:
            if csv_picks and st.button("📦 Download Selected Assets as ZIP", type="primary", use_container_width=True):
                job_ts = time.strftime('%Y%m%d_%H%M%S')
                c_dir = DOWNLOADS_DIR / f"csv_job_{job_ts}"
                c_dir.mkdir(parents=True, exist_ok=True)
                downloaded_paths = []
                for no, asset in csv_picks.items():
                    ext = ".jpg" if asset['type'] == 'image' else ".mp4"
                    dest = c_dir / f"{no}_{slugify(csv_res[no]['row'].get('Description', 'asset'))}{ext}"
                    if download_file(asset['download'], dest):
                        downloaded_paths.append(dest)
                z_dest = DOWNLOADS_DIR / f"csv_assets_{job_ts}.zip"
                make_numbered_zip(downloaded_paths, z_dest)
                st.session_state.csv_zip = str(z_dest)
                st.success("🎉 ZIP Archive Ready!")
                st.rerun()

        with c_merge:
            if csv_picks and st.button("🎬 Merge CSV Assets into Video", type="secondary", use_container_width=True):
                job_ts = time.strftime('%Y%m%d_%H%M%S')
                c_dir = DOWNLOADS_DIR / f"csv_job_{job_ts}"
                c_dir.mkdir(parents=True, exist_ok=True)
                clips = []
                for idx, (no, asset) in enumerate(csv_picks.items()):
                    ext = ".jpg" if asset['type'] == 'image' else ".mp4"
                    dest = c_dir / f"raw_{no}{ext}"
                    is_image = (asset['type'] == 'image')
                    if not (download_file(asset['download'], dest) and dest.exists() and dest.stat().st_size > 1000):
                        dest = c_dir / f"raw_{no}_fallback.jpg"
                        create_fallback_slide(dest, target_w, target_h, title=f"Scene {no}", text=csv_res[no]['row'].get('Description', ''))
                        is_image = True

                    overlay_p = c_dir / f"overlay_{no}.png"
                    create_overlay_image(target_w, target_h, no, overlay_p, scene_text=csv_res[no]['row'].get('Description'), show_badge=burn_badge, show_subtitle=burn_subtitles)
                    clip_p = c_dir / f"{no}_clip.mp4"
                    if safe_process_scene_clip(media_path=dest, output_path=clip_p, target_w=target_w, target_h=target_h, duration=default_duration, is_image=is_image, overlay_path=overlay_p, scene_index=idx):
                        clips.append(clip_p)
                if clips:
                    m_dest = DOWNLOADS_DIR / f"csv_merged_{job_ts}.mp4"
                    if merge_clips_to_final_video(clips, m_dest):
                        st.session_state.csv_merged = str(m_dest)
                        st.success("🎉 CSV Video Merged!")
                        st.rerun()
                    else:
                        st.error("❌ Failed to merge CSV clips into final video.")

        if st.session_state.get("csv_zip"):
            zp = Path(st.session_state.csv_zip)
            if zp.exists():
                with open(zp, "rb") as f:
                    st.download_button("⬇️ Download CSV Assets ZIP", f.read(), zp.name, "application/zip", use_container_width=True)

        if st.session_state.get("csv_merged"):
            mp = Path(st.session_state.csv_merged)
            if mp.exists():
                st.video(str(mp))
                with open(mp, "rb") as f:
                    st.download_button("⬇️ Download CSV Merged Video (.mp4)", f.read(), mp.name, "video/mp4", use_container_width=True)
