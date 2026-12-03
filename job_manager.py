import json
import os
import time
import threading
from pathlib import Path
from typing import Optional, Dict, Any, List

import db

APP_DIR = Path(__file__).parent.resolve()
DOWNLOADS_DIR = APP_DIR / "downloads"
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
JOB_LOGS_DIR = DOWNLOADS_DIR / "job_logs"
JOB_LOGS_DIR.mkdir(parents=True, exist_ok=True)
ACTIVE_JOB_FILE = DOWNLOADS_DIR / "active_render_job.json"


def prevent_windows_sleep():
    """Prevents Windows system from entering sleep mode while rendering video."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    except Exception as e:
        print(f"prevent_windows_sleep error: {e}")


def allow_windows_sleep():
    """Restores normal Windows power saving behavior after render completes."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
    except Exception as e:
        print(f"allow_windows_sleep error: {e}")


class BackgroundRenderManager:
    """
    Persistent Detached Background Job Manager:
    - Runs video generation in a background OS daemon thread decoupled from browser WebSocket.
    - Persists live progress, stage checkpoints, parameters, and logs in SQLite + active_render_job.json.
    - Limits concurrency cleanly on limited CPU / Streamlit Cloud containers.
    - Supports safe retry and job history inspection.
    """
    _lock = threading.RLock()
    _active_thread: Optional[threading.Thread] = None
    _cancel_event = threading.Event()
    _expiry_timers: Dict[str, threading.Timer] = {}
    RETENTION_SECONDS = 1800  # 30 minutes retention after video creation

    @classmethod
    def schedule_expiry_cleanup(
        cls,
        file_paths: List[Path],
        delay_seconds: int = RETENTION_SECONDS,
        job_id: Optional[str] = None,
    ):
        """Automatically deletes completed video & archive files after 30 minutes."""
        targets = [Path(p) for p in file_paths if p]
        if not targets:
            return

        def _expire():
            for p in targets:
                try:
                    if p.exists():
                        p.unlink(missing_ok=True)
                except Exception as ex:
                    print(f"[Auto-Expiry] Could not delete {p.name}: {ex}")
            if job_id:
                cls._append_log(job_id, f"Auto-deleted generated output after {delay_seconds}s retention.")
                cls._expiry_timers.pop(job_id, None)

        timer = threading.Timer(max(0.05, float(delay_seconds)), _expire)
        timer.daemon = True
        timer.start()
        if job_id:
            old = cls._expiry_timers.pop(job_id, None)
            if old:
                old.cancel()
            cls._expiry_timers[job_id] = timer

    @classmethod
    def get_recommended_workers(cls) -> tuple[int, int]:
        """Returns safe (prep_workers, encode_workers) tuned for Cloud/low-RAM stability."""
        cpus = os.cpu_count() or 2
        # On Linux containers (e.g. Streamlit Cloud 1GB RAM) keep encode workers conservative
        if os.name != "nt":
            return (min(4, max(2, cpus)), 1)
        return (min(6, max(2, cpus)), min(2, max(1, cpus // 2)))

    @classmethod
    def _append_log(cls, job_id: str, message: str):
        try:
            log_file = JOB_LOGS_DIR / f"{job_id}.log"
            ts = time.strftime("%H:%M:%S")
            with open(log_file, "a", encoding="utf-8") as lf:
                lf.write(f"[{ts}] {message}\n")
        except Exception:
            pass

    @classmethod
    def get_job_log(cls, job_id: str, tail_lines: int = 40) -> str:
        log_file = JOB_LOGS_DIR / f"{job_id}.log"
        if not log_file.exists():
            return ""
        try:
            lines = log_file.read_text(encoding="utf-8", errors="ignore").splitlines()
            return "\n".join(lines[-tail_lines:])
        except Exception:
            return ""

    @classmethod
    def get_job(cls) -> Optional[Dict[str, Any]]:
        """Reads active job state safely from disk (with SQLite fallback)."""
        with cls._lock:
            try:
                if ACTIVE_JOB_FILE.exists():
                    with open(ACTIVE_JOB_FILE, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict) and data.get("job_id"):
                            return data
            except Exception as e:
                print(f"Error reading active job file: {e}")
        return None

    @classmethod
    def list_jobs(cls, limit: int = 10) -> List[Dict[str, Any]]:
        try:
            return db.list_recent_jobs(limit=limit)
        except Exception:
            return []

    @classmethod
    def is_running(cls) -> bool:
        """Checks if a background job is actively running."""
        job = cls.get_job()
        if not job or job.get("status") != "running":
            return False
        if cls._active_thread is not None:
            return cls._active_thread.is_alive()
        if time.time() - job.get("updated_at", 0) > 600:
            return False
        return True

    @classmethod
    def update_job(
        cls,
        job_id: str,
        progress: Optional[float] = None,
        status_text: Optional[str] = None,
        status: Optional[str] = None,
        result: Optional[Dict[str, Any]] = None,
        error_message: Optional[str] = None,
        checkpoint_stage: Optional[str] = None,
        retry_count: Optional[int] = None,
    ):
        """Atomically updates job status on disk and in SQLite."""
        with cls._lock:
            job = cls.get_job() or {"job_id": job_id}
            job["job_id"] = job_id
            if progress is not None:
                job["progress"] = round(float(progress), 3)
            if status_text is not None:
                job["status_text"] = status_text
                cls._append_log(job_id, status_text)
            if status is not None:
                job["status"] = status
            if checkpoint_stage is not None:
                job["checkpoint_stage"] = checkpoint_stage
            if retry_count is not None:
                job["retry_count"] = int(retry_count)
            if result is not None:
                job["result"] = result
            if error_message is not None:
                job["error_message"] = error_message
                cls._append_log(job_id, f"ERROR: {error_message}")
            job["updated_at"] = time.time()
            job["log_path"] = str(JOB_LOGS_DIR / f"{job_id}.log")

            try:
                temp_f = ACTIVE_JOB_FILE.with_suffix(".tmp")
                with open(temp_f, "w", encoding="utf-8") as f:
                    json.dump(job, f, indent=2)
                for _ in range(5):
                    try:
                        temp_f.replace(ACTIVE_JOB_FILE)
                        break
                    except PermissionError:
                        time.sleep(0.05)
                else:
                    temp_f.replace(ACTIVE_JOB_FILE)
            except Exception as e:
                print(f"Error writing job status: {e}")

            try:
                db.upsert_job(job)
            except Exception as db_e:
                print(f"SQLite job sync notice: {db_e}")

    @classmethod
    def start_job(
        cls,
        params: Dict[str, Any],
        pipeline_fn,
        max_retries: int = 1,
    ) -> tuple[bool, str]:
        """Launches a detached background video generation job with automatic transient retry."""
        with cls._lock:
            if cls._active_thread and cls._active_thread.is_alive():
                curr = cls.get_job()
                if curr and curr.get("status") == "running":
                    return False, "A video is already generating in the background."

            job_id = time.strftime("%Y%m%d_%H%M%S")
            cls._cancel_event.clear()
            prevent_windows_sleep()

            log_path = str(JOB_LOGS_DIR / f"{job_id}.log")
            job_data = {
                "job_id": job_id,
                "status": "running",
                "checkpoint_stage": "queued",
                "progress": 0.05,
                "status_text": "Starting background video pipeline...",
                "started_at": time.time(),
                "updated_at": time.time(),
                "topic": params.get("main_topic") or "Video",
                "script_snippet": params.get("script_text", "")[:120],
                "params": {k: v for k, v in params.items() if k not in ("custom_bgm", "pb_key", "pexels_key", "ai_key", "eleven_key") or isinstance(v, (str, int, float, bool, type(None)))},
                "result": None,
                "error_message": None,
                "retry_count": 0,
                "log_path": log_path,
            }
            # Never store API secrets in SQLite/JSON params
            for secret_k in ("pb_key", "pexels_key", "ai_key", "eleven_key"):
                job_data["params"].pop(secret_k, None)

            try:
                with open(ACTIVE_JOB_FILE, "w", encoding="utf-8") as f:
                    json.dump(job_data, f, indent=2)
                db.upsert_job(job_data)
                cls._append_log(job_id, f"Job initialized for topic: {job_data['topic']}")
            except Exception as e:
                print(f"Error initializing job file: {e}")

            def _worker():
                def _callback(pct, text, state="info", stage=None):
                    cls.update_job(job_id, progress=pct, status_text=text, checkpoint_stage=stage)

                attempt = 0
                last_err = ""
                try:
                    while attempt <= max_retries:
                        if cls._cancel_event.is_set():
                            cls.update_job(
                                job_id,
                                status="cancelled",
                                status_text="⚠️ Video generation cancelled by user.",
                            )
                            return

                        try:
                            res = pipeline_fn(
                                script_text=params.get("script_text", ""),
                                main_topic=params.get("main_topic", ""),
                                media_pref=params.get("media_pref", "both"),
                                speed_mult=params.get("speed_mult", 1.25),
                                tts_rate=params.get("tts_rate", "+25%"),
                                voice_name=params.get("voice_name", "hi-IN-MadhurNeural"),
                                do_voice=params.get("do_voice", True),
                                pb_key=params.get("pb_key", ""),
                                ai_key=params.get("ai_key", ""),
                                tw=params.get("tw", 1920),
                                th=params.get("th", 1080),
                                orient=params.get("orient", "horizontal"),
                                fit_m=params.get("fit_m", "cover"),
                                kb_style=params.get("kb_style", "auto"),
                                b_badge=params.get("b_badge", True),
                                b_style=params.get("b_style", "Pill (#01)"),
                                b_pos=params.get("b_pos", "Top Left"),
                                b_subs=params.get("b_subs", True),
                                sub_style=params.get("sub_style", "Creator Viral"),
                                sub_pos=params.get("sub_pos", "Bottom"),
                                sub_scale=params.get("sub_scale", 1.0),
                                p_buffer=params.get("p_buffer", 0.0),
                                bgm_k=params.get("bgm_k", "suspense_stormfront"),
                                custom_bgm=params.get("custom_bgm"),
                                bgm_vol=params.get("bgm_vol", 0.12),
                                niche_k=params.get("niche_k", "history"),
                                sfx_vol=params.get("sfx_vol", 0.35),
                                status_container=None,
                                render_bar=None,
                                existing_scenes=params.get("existing_scenes"),
                                existing_scene_assets=params.get("existing_scene_assets"),
                                existing_selected_assets=params.get("existing_selected_assets"),
                                progress_callback=_callback,
                                cancel_event=cls._cancel_event,
                                eleven_key=params.get("eleven_key", ""),
                                pexels_key=params.get("pexels_key", ""),
                                ambient_k=params.get("ambient_k", "none"),
                                color_grade_preset=params.get("color_grade_preset", "cinematic_standard"),
                                transition_mode=params.get("transition_mode", "none"),
                                ducking_ratio=params.get("ducking_ratio", 8.0),
                                enable_documentary_graphics=params.get("enable_documentary_graphics", True),
                                show_epistemic_badges=params.get("show_epistemic_badges", False),
                                pronunciation_glossary=params.get("pronunciation_glossary"),
                                enable_nasa=params.get("enable_nasa", True),
                                enable_archive=params.get("enable_archive", True),
                                auto_viral_hook=params.get("auto_viral_hook", True),
                                enable_expert_agents=params.get("enable_expert_agents", True),
                                custom_voice_path=params.get("custom_voice_path"),
                                job_id=job_id,
                            )

                            if res and res.get("merged_video"):
                                completion_targets = [Path(res["merged_video"])]
                                if res.get("assets_zip"):
                                    completion_targets.append(Path(res["assets_zip"]))
                                for cp_t in completion_targets:
                                    try:
                                        if cp_t.exists():
                                            os.utime(cp_t, None)
                                    except Exception:
                                        pass
                                cls.update_job(
                                    job_id,
                                    progress=1.0,
                                    status_text="🎉 Video generation complete!",
                                    status="completed",
                                    checkpoint_stage="completed",
                                    result=res,
                                )
                                cls.schedule_expiry_cleanup(
                                    completion_targets,
                                    delay_seconds=cls.RETENTION_SECONDS,
                                    job_id=job_id,
                                )
                                return
                            if cls._cancel_event.is_set():
                                cls.update_job(
                                    job_id,
                                    status="cancelled",
                                    status_text="⚠️ Video generation cancelled by user.",
                                )
                                return

                            last_err = "Video generation pipeline failed to produce verified output video."
                        except Exception as ex:
                            last_err = str(ex)
                            print(f"Background worker exception (attempt {attempt + 1}): {ex}")

                        attempt += 1
                        if attempt <= max_retries and not cls._cancel_event.is_set():
                            cls.update_job(
                                job_id,
                                retry_count=attempt,
                                status_text=f"🔁 Retrying render pipeline (attempt {attempt + 1}/{max_retries + 1})...",
                            )
                            time.sleep(1.5)

                    cls.update_job(
                        job_id,
                        status="error",
                        error_message=last_err or "Video generation failed.",
                    )
                finally:
                    allow_windows_sleep()

            cls._active_thread = threading.Thread(
                target=_worker,
                daemon=True,
                name=f"VideoRenderThread_{job_id}",
            )
            cls._active_thread.start()
            return True, job_id

    @classmethod
    def cancel_job(cls):
        """Signals active background render to abort safely."""
        with cls._lock:
            cls._cancel_event.set()
            job = cls.get_job()
            if job:
                cls.update_job(
                    job["job_id"],
                    status="cancelled",
                    status_text="Aborting render...",
                )
            allow_windows_sleep()

    @classmethod
    def clear_job(cls):
        """Clears active job pointer file (SQLite history is preserved)."""
        with cls._lock:
            try:
                ACTIVE_JOB_FILE.unlink(missing_ok=True)
            except Exception:
                pass
            allow_windows_sleep()
