import shutil
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

class JobDatabase:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate_legacy_db()
        self._init_db()

    def _migrate_legacy_db(self):
        legacy_path = self.db_path.parent / "autotransform.sqlite3"
        if not self.db_path.exists() and legacy_path.exists():
            shutil.copy2(legacy_path, self.db_path)

    def connect(self):
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        return con

    def _init_db(self):
        with self.connect() as con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_path TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    content_hash TEXT UNIQUE,
                    status TEXT NOT NULL DEFAULT 'queued',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    final_path TEXT,
                    youtube_video_id TEXT,
                    youtube_url TEXT,
                    upload_verified INTEGER NOT NULL DEFAULT 0,
                    raw_deleted INTEGER NOT NULL DEFAULT 0,
                    final_deleted INTEGER NOT NULL DEFAULT 0,
                    notes TEXT
                )
            """)
            con.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)")
            existing_cols = {
                row["name"] for row in con.execute("PRAGMA table_info(jobs)").fetchall()
            }
            migrations = {
                "video_duration": "REAL",
                "resolution": "TEXT",
                "frame_rate": "REAL",
                "extracted_frame_count": "INTEGER",
                "selected_ai_model": "TEXT",
                "analysis_json": "TEXT",
                "analysis_status": "TEXT NOT NULL DEFAULT 'PENDING'",
                "analysis_error": "TEXT",
                "analysis_raw_response": "TEXT",
                "analysis_updated_at": "TEXT",
                "editing_plan_json": "TEXT",
                "editing_plan_status": "TEXT NOT NULL DEFAULT 'PENDING'",
                "selected_decision_model": "TEXT",
                "editing_plan_raw_response": "TEXT",
                "editing_plan_error": "TEXT",
                "editing_plan_created_at": "TEXT",
                "editing_plan_updated_at": "TEXT",
                "render_status": "TEXT NOT NULL DEFAULT 'NOT_RENDERED'",
                "render_output_path": "TEXT",
                "render_error": "TEXT",
                "render_report_json": "TEXT",
                "render_started_at": "TEXT",
                "render_completed_at": "TEXT",
                "file_size": "INTEGER",
                "thumbnail_path": "TEXT",
                "processing_status": "TEXT NOT NULL DEFAULT 'NEW'",
                "upload_status": "TEXT NOT NULL DEFAULT 'NOT_UPLOADED'",
                "scheduled_publish_time": "TEXT",
                "upload_completed_at": "TEXT",
                "cleanup_status": "TEXT NOT NULL DEFAULT 'NOT_CLEANED'",
                "title": "TEXT",
                "description": "TEXT",
                "hashtags": "TEXT",
                "visibility": "TEXT",
                "tags": "TEXT",
                "category_id": "TEXT",
                "pinned_comment": "TEXT",
                "user_topic": "TEXT",
                "metadata_json": "TEXT",
            }
            for col_name, col_def in migrations.items():
                if col_name not in existing_cols:
                    con.execute(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_def}")

    def add_video(self, path: Path, content_hash: str):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            cur = con.execute("""
                INSERT OR IGNORE INTO jobs
                (source_path, filename, content_hash, status, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', ?, ?)
            """, (str(path.resolve()), path.name, content_hash, now, now))
            return cur.rowcount > 0

    def list_jobs(self):
        with self.connect() as con:
            return con.execute("SELECT * FROM jobs ORDER BY id DESC").fetchall()

    def count_by_status(self):
        with self.connect() as con:
            rows = con.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}

    def update_status(self, job_id, status, notes=None):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs SET status=?, updated_at=?, notes=COALESCE(?, notes) WHERE id=?
            """, (status, now, notes, job_id))

    def record_verified_upload(self, job_id, video_id, url, final_path=None):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs SET status='published', upload_verified=1,
                youtube_video_id=?, youtube_url=?, final_path=COALESCE(?, final_path),
                updated_at=? WHERE id=?
            """, (video_id, url, final_path, now, job_id))

    def get_job(self, job_id):
        with self.connect() as con:
            return con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()

    def reset_analysis_for_retry(self, job_id, selected_ai_model=None):
        """Reset transient analysis fields before a new attempt while preserving video metadata."""
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET analysis_status='INSPECTING',
                    selected_ai_model=COALESCE(?, selected_ai_model),
                    analysis_error=NULL,
                    analysis_raw_response=NULL,
                    analysis_json=NULL,
                    analysis_updated_at=?,
                    updated_at=?
                WHERE id=?
            """, (selected_ai_model, now, now, job_id))

    def update_analysis_state(
        self,
        job_id,
        analysis_status,
        selected_ai_model=None,
        analysis_error=None,
        analysis_raw_response=None,
    ):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET analysis_status=?,
                    selected_ai_model=COALESCE(?, selected_ai_model),
                    analysis_error=?,
                    analysis_raw_response=COALESCE(?, analysis_raw_response),
                    analysis_updated_at=?,
                    updated_at=?
                WHERE id=?
            """, (
                analysis_status,
                selected_ai_model,
                analysis_error,
                analysis_raw_response,
                now,
                now,
                job_id,
            ))

    def update_video_metadata(self, job_id, duration, resolution, fps, frame_count):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET video_duration=?, resolution=?, frame_rate=?, extracted_frame_count=?, updated_at=?
                WHERE id=?
            """, (duration, resolution, fps, frame_count, now, job_id))

    def save_analysis_result(self, job_id, analysis_json, selected_ai_model):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET analysis_status='ANALYSIS_COMPLETED',
                    analysis_json=?,
                    selected_ai_model=?,
                    analysis_error=NULL,
                    analysis_updated_at=?,
                    updated_at=?
                WHERE id=?
            """, (analysis_json, selected_ai_model, now, now, job_id))

    def list_pending_analysis_jobs(self):
        with self.connect() as con:
            return con.execute(
                "SELECT * FROM jobs WHERE COALESCE(analysis_status, 'PENDING') = 'PENDING' ORDER BY id ASC"
            ).fetchall()

    def list_failed_analysis_jobs(self):
        with self.connect() as con:
            return con.execute(
                "SELECT * FROM jobs WHERE analysis_status = 'ANALYSIS_FAILED' ORDER BY id ASC"
            ).fetchall()

    def reset_editing_plan_for_retry(self, job_id, decision_model=None):
        """Reset editing-plan fields for a new attempt without touching Phase 2 analysis."""
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET editing_plan_status='PLANNING',
                    selected_decision_model=COALESCE(?, selected_decision_model),
                    editing_plan_error=NULL,
                    editing_plan_raw_response=NULL,
                    editing_plan_json=NULL,
                    editing_plan_updated_at=?,
                    updated_at=?
                WHERE id=?
            """, (decision_model, now, now, job_id))

    def update_editing_plan_state(
        self,
        job_id,
        editing_plan_status,
        decision_model=None,
        editing_plan_error=None,
        editing_plan_raw_response=None,
    ):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET editing_plan_status=?,
                    selected_decision_model=COALESCE(?, selected_decision_model),
                    editing_plan_error=?,
                    editing_plan_raw_response=COALESCE(?, editing_plan_raw_response),
                    editing_plan_updated_at=?,
                    updated_at=?
                WHERE id=?
            """, (
                editing_plan_status,
                decision_model,
                editing_plan_error,
                editing_plan_raw_response,
                now,
                now,
                job_id,
            ))

    def save_editing_plan(self, job_id, editing_plan_json, decision_model):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET editing_plan_status='PLAN_READY',
                    editing_plan_json=?,
                    selected_decision_model=?,
                    editing_plan_error=NULL,
                    editing_plan_created_at=COALESCE(editing_plan_created_at, ?),
                    editing_plan_updated_at=?,
                    updated_at=?
                WHERE id=?
            """, (editing_plan_json, decision_model, now, now, now, job_id))

    def get_editing_plan(self, job_id):
        job = self.get_job(job_id)
        if not job or not job["editing_plan_json"]:
            return None
        return job["editing_plan_json"]

    def list_editing_eligible_jobs(self):
        with self.connect() as con:
            return con.execute(
                "SELECT * FROM jobs WHERE analysis_status = 'ANALYSIS_COMPLETED' ORDER BY id DESC"
            ).fetchall()

    def list_pending_editing_jobs(self):
        with self.connect() as con:
            return con.execute(
                "SELECT * FROM jobs WHERE analysis_status = 'ANALYSIS_COMPLETED' "
                "AND COALESCE(editing_plan_status, 'PENDING') = 'PENDING' ORDER BY id ASC"
            ).fetchall()

    def list_failed_editing_jobs(self):
        with self.connect() as con:
            return con.execute(
                "SELECT * FROM jobs WHERE analysis_status = 'ANALYSIS_COMPLETED' "
                "AND editing_plan_status = 'PLAN_FAILED' ORDER BY id ASC"
            ).fetchall()

    def approve_editing_plan(self, job_id):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET editing_plan_status='APPROVED',
                    editing_plan_updated_at=?,
                    updated_at=?
                WHERE id=? AND editing_plan_json IS NOT NULL
            """, (now, now, job_id))

    def update_render_state(self, job_id, render_status, render_error=None):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            if render_status == "RENDERING":
                con.execute("""
                    UPDATE jobs
                    SET render_status=?,
                        render_error=NULL,
                        render_started_at=?,
                        updated_at=?
                    WHERE id=?
                """, (render_status, now, now, job_id))
            else:
                con.execute("""
                    UPDATE jobs
                    SET render_status=?,
                        render_error=?,
                        render_completed_at=?,
                        updated_at=?
                    WHERE id=?
                """, (render_status, render_error, now, now, job_id))

    def save_render_result(self, job_id, render_output_path, render_report_json):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET render_status='RENDERED',
                    render_output_path=?,
                    render_report_json=?,
                    render_error=NULL,
                    render_completed_at=?,
                    updated_at=?
                WHERE id=?
            """, (render_output_path, render_report_json, now, now, job_id))

    def add_scanned_video(self, path: Path, content_hash: str, duration: float, resolution: str, file_size: int, thumbnail_path: str = None):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            cur = con.execute("""
                INSERT OR IGNORE INTO jobs
                (source_path, filename, content_hash, status, video_duration, resolution, file_size, thumbnail_path, processing_status, upload_status, cleanup_status, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, 'NEW', 'NOT_UPLOADED', 'NOT_CLEANED', ?, ?)
            """, (str(path.resolve()), path.name, content_hash, duration, resolution, file_size, thumbnail_path, now, now))
            return cur.rowcount > 0

    def update_watermark_result(self, job_id, processed_path: str, processing_status: str = "PROCESSED", notes: str = None):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET final_path=?, processing_status=?, notes=COALESCE(?, notes), updated_at=?
                WHERE id=?
            """, (processed_path, processing_status, notes, now, job_id))

    def update_upload_metadata(
        self,
        job_id,
        title: str,
        description: str,
        hashtags: str,
        visibility: str,
        tags: str = "",
        category_id: str = "22",
        pinned_comment: str = "",
        user_topic: str = "",
        metadata_json: str = None,
    ):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET title=?, description=?, hashtags=?, visibility=?,
                    tags=?, category_id=?, pinned_comment=?, user_topic=?,
                    metadata_json=COALESCE(?, metadata_json), updated_at=?
                WHERE id=?
            """, (
                title,
                description,
                hashtags,
                visibility,
                tags,
                category_id,
                pinned_comment,
                user_topic,
                metadata_json,
                now,
                job_id,
            ))

    def record_upload_result(self, job_id, upload_status: str, video_id: str = None, url: str = None, scheduled_publish_time: str = None, verified: bool = False):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET upload_status=?,
                    youtube_video_id=COALESCE(?, youtube_video_id),
                    youtube_url=COALESCE(?, youtube_url),
                    scheduled_publish_time=COALESCE(?, scheduled_publish_time),
                    upload_verified=?,
                    upload_completed_at=CASE WHEN ? = 1 THEN ? ELSE upload_completed_at END,
                    status=CASE WHEN ? = 1 THEN 'published' ELSE status END,
                    updated_at=?
                WHERE id=?
            """, (upload_status, video_id, url, scheduled_publish_time, 1 if verified else 0, 1 if verified else 0, now, 1 if verified else 0, now, job_id))

    def record_cleanup_result(self, job_id, cleanup_status: str, raw_deleted: bool = False, final_deleted: bool = False):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            con.execute("""
                UPDATE jobs
                SET cleanup_status=?, raw_deleted=?, final_deleted=?, updated_at=?
                WHERE id=?
            """, (cleanup_status, 1 if raw_deleted else 0, 1 if final_deleted else 0, now, job_id))

    def delete_job(self, job_id) -> bool:
        """Delete only the local SQLite record (never affects YouTube)."""
        with self.connect() as con:
            cur = con.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            return cur.rowcount > 0
