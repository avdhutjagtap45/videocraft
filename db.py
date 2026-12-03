"""
db.py - Lightweight SQLite Persistence & Backward-Compatible Migration Layer
Stores projects, jobs, checkpoints, scenes, asset attribution/hashes, clip learning, and QC reports.
Zero external dependencies (uses Python stdlib sqlite3). Safe for Streamlit Cloud & Windows.
"""

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

APP_DIR = Path(__file__).parent.resolve()
DOWNLOADS_DIR = APP_DIR / "downloads"
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_DB_PATH = DOWNLOADS_DIR / "videocraft.db"

_db_lock = threading.RLock()
_initialized_paths: set[str] = set()


def get_db_path() -> Path:
    return DEFAULT_DB_PATH


def _connect(db_path: Optional[Path] = None) -> sqlite3.Connection:
    p = Path(db_path) if db_path else get_db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
    except Exception:
        pass
    return conn


def init_db(db_path: Optional[Path] = None, migrate_legacy: bool = True) -> Path:
    """Initializes SQLite tables safely and runs idempotent migrations."""
    p = Path(db_path) if db_path else get_db_path()
    key = str(p.resolve())
    with _db_lock:
        conn = _connect(p)
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    k TEXT PRIMARY KEY,
                    v TEXT
                );

                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    title TEXT,
                    niche TEXT,
                    script_text TEXT,
                    plan_json TEXT,
                    created_at REAL,
                    updated_at REAL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    project_id TEXT,
                    status TEXT NOT NULL,
                    checkpoint_stage TEXT DEFAULT 'queued',
                    progress REAL DEFAULT 0.0,
                    status_text TEXT DEFAULT '',
                    topic TEXT DEFAULT '',
                    params_json TEXT,
                    result_json TEXT,
                    error_message TEXT,
                    retry_count INTEGER DEFAULT 0,
                    log_path TEXT,
                    started_at REAL,
                    updated_at REAL
                );

                CREATE TABLE IF NOT EXISTS scenes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    scene_no TEXT NOT NULL,
                    text TEXT,
                    keyword TEXT,
                    subject TEXT,
                    historical_period TEXT,
                    environment TEXT,
                    mood TEXT,
                    camera_angle TEXT,
                    shot_type TEXT,
                    epistemic_tag TEXT DEFAULT 'unknown',
                    duration REAL DEFAULT 4.0,
                    status TEXT DEFAULT 'pending',
                    qc_flags_json TEXT,
                    UNIQUE(job_id, scene_no)
                );

                CREATE TABLE IF NOT EXISTS assets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    scene_no TEXT NOT NULL,
                    asset_id TEXT NOT NULL,
                    source TEXT,
                    source_url TEXT,
                    download_url TEXT,
                    media_type TEXT,
                    attribution TEXT,
                    license TEXT,
                    sha256 TEXT,
                    dhash TEXT,
                    width INTEGER DEFAULT 0,
                    height INTEGER DEFAULT 0,
                    match_score REAL DEFAULT 0.0,
                    approved INTEGER DEFAULT 0,
                    rejected INTEGER DEFAULT 0,
                    metadata_json TEXT,
                    created_at REAL,
                    UNIQUE(job_id, scene_no, asset_id)
                );

                CREATE TABLE IF NOT EXISTS clip_learning (
                    asset_id TEXT PRIMARY KEY,
                    score INTEGER DEFAULT 0,
                    times_used INTEGER DEFAULT 0,
                    media_type TEXT DEFAULT 'video',
                    keyword TEXT DEFAULT '',
                    blacklisted INTEGER DEFAULT 0,
                    first_learned REAL,
                    updated_at REAL
                );

                CREATE TABLE IF NOT EXISTS qc_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT UNIQUE NOT NULL,
                    passed INTEGER DEFAULT 1,
                    summary_json TEXT,
                    flagged_scenes_json TEXT,
                    created_at REAL
                );

                CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_assets_sha256 ON assets(sha256);
                CREATE INDEX IF NOT EXISTS idx_assets_job_scene ON assets(job_id, scene_no);
                """
            )
            conn.commit()
        finally:
            conn.close()

        if migrate_legacy and key not in _initialized_paths:
            _migrate_legacy_json(p)
        _initialized_paths.add(key)
    return p


def _migrate_legacy_json(db_path: Path):
    """Non-destructive one-time import from legacy JSON files if present."""
    downloads_dir = db_path.parent
    brain_file = downloads_dir / "studio_brain.json"
    job_file = downloads_dir / "active_render_job.json"

    conn = _connect(db_path)
    try:
        migrated = conn.execute("SELECT v FROM meta WHERE k='legacy_json_migrated'").fetchone()
        if migrated and migrated["v"] == "1":
            return

        now = time.time()
        if brain_file.exists():
            try:
                data = json.loads(brain_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    blacklisted = set(data.get("blacklisted_ids", []))
                    learned = data.get("learned_clips", {})
                    for a_id, entry in learned.items():
                        if not isinstance(entry, dict):
                            continue
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO clip_learning
                            (asset_id, score, times_used, media_type, keyword, blacklisted, first_learned, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(a_id),
                                int(entry.get("score", 0)),
                                int(entry.get("times_used", 1)),
                                str(entry.get("type", "video")),
                                str(entry.get("keyword", "")),
                                1 if a_id in blacklisted else 0,
                                float(entry.get("first_learned", now)),
                                now,
                            ),
                        )
                    for b_id in blacklisted:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO clip_learning
                            (asset_id, score, times_used, media_type, keyword, blacklisted, first_learned, updated_at)
                            VALUES (?, -3, 1, 'unknown', '', 1, ?, ?)
                            """,
                            (str(b_id), now, now),
                        )
            except Exception as e:
                print(f"[DB Migration] studio_brain.json notice: {e}")

        if job_file.exists():
            try:
                jdata = json.loads(job_file.read_text(encoding="utf-8"))
                if isinstance(jdata, dict) and jdata.get("job_id"):
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO jobs
                        (job_id, status, checkpoint_stage, progress, status_text, topic, result_json, error_message, started_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(jdata["job_id"]),
                            str(jdata.get("status", "unknown")),
                            "legacy_import",
                            float(jdata.get("progress", 0.0) or 0.0),
                            str(jdata.get("status_text", "")),
                            str(jdata.get("topic", "")),
                            json.dumps(jdata.get("result")) if jdata.get("result") is not None else None,
                            jdata.get("error_message"),
                            float(jdata.get("started_at", now) or now),
                            float(jdata.get("updated_at", now) or now),
                        ),
                    )
            except Exception as e:
                print(f"[DB Migration] active_render_job.json notice: {e}")

        conn.execute(
            "INSERT OR REPLACE INTO meta (k, v) VALUES ('legacy_json_migrated', '1')"
        )
        conn.commit()
    finally:
        conn.close()


def upsert_job(job: Dict[str, Any], db_path: Optional[Path] = None):
    init_db(db_path)
    with _db_lock:
        conn = _connect(db_path)
        try:
            now = time.time()
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, project_id, status, checkpoint_stage, progress,
                    status_text, topic, params_json, result_json, error_message,
                    retry_count, log_path, started_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status=excluded.status,
                    checkpoint_stage=COALESCE(excluded.checkpoint_stage, jobs.checkpoint_stage),
                    progress=excluded.progress,
                    status_text=excluded.status_text,
                    topic=COALESCE(NULLIF(excluded.topic, ''), jobs.topic),
                    params_json=COALESCE(excluded.params_json, jobs.params_json),
                    result_json=COALESCE(excluded.result_json, jobs.result_json),
                    error_message=excluded.error_message,
                    retry_count=excluded.retry_count,
                    log_path=COALESCE(excluded.log_path, jobs.log_path),
                    updated_at=excluded.updated_at
                """,
                (
                    str(job["job_id"]),
                    job.get("project_id"),
                    str(job.get("status", "running")),
                    str(job.get("checkpoint_stage", "queued")),
                    float(job.get("progress", 0.0) or 0.0),
                    str(job.get("status_text", "")),
                    str(job.get("topic", "")),
                    json.dumps(job["params"]) if job.get("params") is not None else None,
                    json.dumps(job["result"]) if job.get("result") is not None else None,
                    job.get("error_message"),
                    int(job.get("retry_count", 0) or 0),
                    job.get("log_path"),
                    float(job.get("started_at", now) or now),
                    float(job.get("updated_at", now) or now),
                ),
            )
            conn.commit()
        finally:
            conn.close()


def get_job_record(job_id: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    init_db(db_path)
    with _db_lock:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (str(job_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["params"] = json.loads(d["params_json"]) if d.get("params_json") else None
            d["result"] = json.loads(d["result_json"]) if d.get("result_json") else None
            return d
        finally:
            conn.close()


def list_recent_jobs(limit: int = 10, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    init_db(db_path)
    with _db_lock:
        conn = _connect(db_path)
        try:
            rows = conn.execute(
                "SELECT job_id, status, checkpoint_stage, progress, status_text, topic, error_message, retry_count, started_at, updated_at FROM jobs ORDER BY updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def save_scenes_for_job(job_id: str, scenes: List[Dict[str, Any]], db_path: Optional[Path] = None):
    if not job_id or not scenes:
        return
    init_db(db_path)
    with _db_lock:
        conn = _connect(db_path)
        try:
            for sc in scenes:
                conn.execute(
                    """
                    INSERT INTO scenes (
                        job_id, scene_no, text, keyword, subject, historical_period,
                        environment, mood, camera_angle, shot_type, epistemic_tag,
                        duration, status, qc_flags_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(job_id, scene_no) DO UPDATE SET
                        text=excluded.text,
                        keyword=excluded.keyword,
                        subject=excluded.subject,
                        historical_period=excluded.historical_period,
                        environment=excluded.environment,
                        mood=excluded.mood,
                        camera_angle=excluded.camera_angle,
                        shot_type=excluded.shot_type,
                        epistemic_tag=excluded.epistemic_tag,
                        duration=excluded.duration,
                        status=excluded.status,
                        qc_flags_json=excluded.qc_flags_json
                    """,
                    (
                        str(job_id),
                        str(sc.get("no", "")),
                        str(sc.get("text", "")),
                        str(sc.get("keyword", "")),
                        str(sc.get("subject", "")),
                        str(sc.get("historical_period", "")),
                        str(sc.get("environment", "")),
                        str(sc.get("mood", "")),
                        str(sc.get("camera_angle", "")),
                        str(sc.get("shot_type", "")),
                        str(sc.get("epistemic_tag", "unknown")),
                        float(sc.get("duration", 4.0) or 4.0),
                        str(sc.get("status", "ready")),
                        json.dumps(sc.get("qc_flags", [])),
                    ),
                )
            conn.commit()
        finally:
            conn.close()


def save_asset_record(job_id: str, scene_no: str, asset: Dict[str, Any], db_path: Optional[Path] = None):
    if not job_id or not asset:
        return
    init_db(db_path)
    with _db_lock:
        conn = _connect(db_path)
        try:
            now = time.time()
            conn.execute(
                """
                INSERT INTO assets (
                    job_id, scene_no, asset_id, source, source_url, download_url,
                    media_type, attribution, license, sha256, dhash, width, height,
                    match_score, approved, rejected, metadata_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, scene_no, asset_id) DO UPDATE SET
                    sha256=COALESCE(excluded.sha256, assets.sha256),
                    dhash=COALESCE(excluded.dhash, assets.dhash),
                    match_score=excluded.match_score,
                    approved=excluded.approved,
                    rejected=excluded.rejected,
                    metadata_json=excluded.metadata_json
                """,
                (
                    str(job_id),
                    str(scene_no),
                    str(asset.get("id", f"asset_{scene_no}")),
                    str(asset.get("source", "")),
                    str(asset.get("page", "") or asset.get("source_url", "")),
                    str(asset.get("download", "")),
                    str(asset.get("type", "image")),
                    str(asset.get("attribution", "") or asset.get("author", "")),
                    str(asset.get("license", "")),
                    asset.get("sha256"),
                    asset.get("dhash"),
                    int(asset.get("width", 0) or 0),
                    int(asset.get("height", 0) or 0),
                    float(asset.get("match_score", 0.0) or 0.0),
                    int(bool(asset.get("approved", False))),
                    int(bool(asset.get("rejected", False))),
                    json.dumps(asset, default=str),
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()


def save_qc_report(job_id: str, report: Dict[str, Any], db_path: Optional[Path] = None):
    if not job_id:
        return
    init_db(db_path)
    with _db_lock:
        conn = _connect(db_path)
        try:
            conn.execute(
                """
                INSERT INTO qc_reports (job_id, passed, summary_json, flagged_scenes_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    passed=excluded.passed,
                    summary_json=excluded.summary_json,
                    flagged_scenes_json=excluded.flagged_scenes_json,
                    created_at=excluded.created_at
                """,
                (
                    str(job_id),
                    1 if report.get("passed", True) else 0,
                    json.dumps(report.get("summary", {})),
                    json.dumps(report.get("flagged_scenes", [])),
                    time.time(),
                ),
            )
            conn.commit()
        finally:
            conn.close()


def get_qc_report(job_id: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    init_db(db_path)
    with _db_lock:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT * FROM qc_reports WHERE job_id = ?", (str(job_id),)).fetchone()
            if not row:
                return None
            return {
                "job_id": row["job_id"],
                "passed": bool(row["passed"]),
                "summary": json.loads(row["summary_json"]) if row["summary_json"] else {},
                "flagged_scenes": json.loads(row["flagged_scenes_json"]) if row["flagged_scenes_json"] else [],
                "created_at": row["created_at"],
            }
        finally:
            conn.close()


def get_storage_stats(downloads_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Calculates disk usage in downloads directory for storage monitoring."""
    target = Path(downloads_dir) if downloads_dir else DOWNLOADS_DIR
    total_bytes = 0
    file_count = 0
    video_bytes = 0
    if target.exists():
        for p in target.rglob("*"):
            if p.is_file():
                try:
                    sz = p.stat().st_size
                    total_bytes += sz
                    file_count += 1
                    if p.suffix.lower() in {".mp4", ".mov", ".mkv", ".zip"}:
                        video_bytes += sz
                except Exception:
                    pass
    return {
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "media_mb": round(video_bytes / (1024 * 1024), 2),
        "file_count": file_count,
    }
