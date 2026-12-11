#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SQLite-хранилище для планировщика NetStorm.
Используется совместно веб-API (FastAPI) и фоновым воркером (pmi-scheduler).
Работает в WAL-режиме для безопасного конкурентного доступа без внешних брокеров.
"""

import os
import sys
import json
import uuid
import sqlite3
from datetime import datetime, timedelta
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

# Гарантируем доступность shared.py при запуске из любого места
_LIB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)

try:
    from shared import SharedConfig
    _BASE_DIR = SharedConfig.get('paths.base', '/opt/pmi')
except Exception:
    _BASE_DIR = os.path.dirname(_LIB_DIR)

DEFAULT_DB_PATH = os.path.join(_BASE_DIR, 'data', 'scheduler.db')


class SchedulerDB:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or DEFAULT_DB_PATH
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self.init_db()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=10000;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS scheduler_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    scheduled_date TEXT NOT NULL,
                    scheduled_time TEXT NOT NULL,
                    scheduled_at TEXT NOT NULL,
                    program TEXT NOT NULL,
                    dut_label TEXT DEFAULT '',
                    cooldown_sec INTEGER DEFAULT 60,
                    stop_on_fail INTEGER DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    estimated_min INTEGER DEFAULT 10,
                    error_msg TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    started_at TEXT DEFAULT NULL,
                    finished_at TEXT DEFAULT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_jobs_status_sched
                    ON jobs(status, scheduled_at);

                CREATE TABLE IF NOT EXISTS job_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    step_order INTEGER NOT NULL,
                    scen_id TEXT NOT NULL,
                    label TEXT DEFAULT '',
                    preset TEXT NOT NULL DEFAULT 'default',
                    preset_label TEXT DEFAULT 'Default',
                    inject_ips INTEGER DEFAULT 0,
                    est_min INTEGER DEFAULT 10,
                    custom_overrides TEXT DEFAULT NULL,
                    custom_args TEXT DEFAULT NULL,
                    custom_summary TEXT DEFAULT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    session_id TEXT DEFAULT '',
                    report_url TEXT DEFAULT '',
                    error_msg TEXT DEFAULT '',
                    started_at TEXT DEFAULT NULL,
                    finished_at TEXT DEFAULT NULL,
                    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_steps_job_order
                    ON job_steps(job_id, step_order);
            """)
            conn.execute(
                "INSERT OR IGNORE INTO scheduler_meta (key, value) VALUES ('engine_paused', '0')"
            )

    @staticmethod
    def _now_str() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _build_scheduled_at(date_str: str, time_str: str) -> str:
        t = time_str.strip()
        if len(t) == 5:
            t = f"{t}:00"
        return f"{date_str.strip()} {t}"

    @staticmethod
    def _calc_estimated_min(steps: List[Dict[str, Any]], cooldown_sec: int) -> int:
        if not steps:
            return 0
        tests_min = sum(max(1, int(s.get('est_min') or 10)) for s in steps)
        pauses_min = max(0, len(steps) - 1) * (max(0, int(cooldown_sec or 0)) / 60.0)
        return max(5, round(tests_min + pauses_min))

    @staticmethod
    def _row_to_step(row: sqlite3.Row) -> Dict[str, Any]:
        ov = None
        if row['custom_overrides']:
            try:
                ov = json.loads(row['custom_overrides'])
            except Exception:
                ov = None
        step = {
            'id': row['id'],
            'step_order': row['step_order'],
            'scen_id': row['scen_id'],
            'label': row['label'] or row['scen_id'],
            'preset': row['preset'],
            'preset_label': row['preset_label'] or row['preset'],
            'inject_ips': bool(row['inject_ips']),
            'est_min': row['est_min'],
            'status': row['status'],
            'session_id': row['session_id'] or '',
            'report_url': row['report_url'] or '',
            'error_msg': row['error_msg'] or '',
            'started_at': row['started_at'],
            'finished_at': row['finished_at'],
        }
        if ov is not None:
            step['custom_overrides'] = ov
        if row['custom_args']:
            step['custom_args'] = row['custom_args']
        if row['custom_summary']:
            step['custom_summary'] = row['custom_summary']
        return step

    def _hydrate_jobs(self, conn: sqlite3.Connection, job_rows: List[sqlite3.Row]) -> List[Dict[str, Any]]:
        if not job_rows:
            return []
        job_ids = [r['id'] for r in job_rows]
        placeholders = ",".join("?" for _ in job_ids)
        step_rows = conn.execute(
            f"SELECT * FROM job_steps WHERE job_id IN ({placeholders}) ORDER BY job_id, step_order ASC",
            job_ids,
        ).fetchall()

        steps_by_job: Dict[str, List[Dict[str, Any]]] = {jid: [] for jid in job_ids}
        for sr in step_rows:
            steps_by_job[sr['job_id']].append(self._row_to_step(sr))

        result = []
        for r in job_rows:
            result.append({
                'id': r['id'],
                'date': r['scheduled_date'],
                'time': r['scheduled_time'],
                'scheduled_at': r['scheduled_at'],
                'program': r['program'],
                'dut_label': r['dut_label'] or '',
                'cooldown_sec': r['cooldown_sec'],
                'stop_on_fail': bool(r['stop_on_fail']),
                'status': r['status'],
                'estimated_min': r['estimated_min'],
                'error_msg': r['error_msg'] or '',
                'created_at': r['created_at'],
                'started_at': r['started_at'],
                'finished_at': r['finished_at'],
                'steps': steps_by_job.get(r['id'], []),
            })
        return result

    # --- ENGINE STATE & HEARTBEAT ---

    def get_engine_state(self, heartbeat_ttl_sec: int = 20) -> Dict[str, Any]:
        with self._conn() as conn:
            rows = dict(conn.execute("SELECT key, value FROM scheduler_meta").fetchall())
        paused = rows.get('engine_paused', '0') == '1'
        hb_str = rows.get('worker_heartbeat')
        worker_alive = False
        if hb_str:
            try:
                hb_dt = datetime.strptime(hb_str, "%Y-%m-%d %H:%M:%S")
                worker_alive = (datetime.now() - hb_dt).total_seconds() <= heartbeat_ttl_sec
            except ValueError:
                worker_alive = False
        return {
            'paused': paused,
            'worker_alive': worker_alive,
            'worker_heartbeat': hb_str,
        }

    def set_engine_paused(self, paused: bool) -> Dict[str, Any]:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO scheduler_meta (key, value) VALUES ('engine_paused', ?)",
                ('1' if paused else '0',),
            )
        return self.get_engine_state()

    def update_heartbeat(self) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO scheduler_meta (key, value) VALUES ('worker_heartbeat', ?)",
                (self._now_str(),),
            )

    # --- CRUD ЗАДАЧ ---

    def list_jobs(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY scheduled_at ASC").fetchall()
            return self._hydrate_jobs(conn, rows)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return None
            return self._hydrate_jobs(conn, [row])[0]

    def _insert_steps(self, conn: sqlite3.Connection, job_id: str, steps: List[Dict[str, Any]]) -> None:
        for idx, s in enumerate(steps):
            ov_json = json.dumps(s['custom_overrides'], ensure_ascii=False) if s.get('custom_overrides') is not None else None
            conn.execute(
                """
                INSERT INTO job_steps (
                    job_id, step_order, scen_id, label, preset, preset_label,
                    inject_ips, est_min, custom_overrides, custom_args, custom_summary,
                    status, session_id, report_url, error_msg
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', '', '', '')
                """,
                (
                    job_id,
                    idx,
                    str(s['scen_id']),
                    str(s.get('label') or s['scen_id']),
                    str(s.get('preset') or 'default'),
                    str(s.get('preset_label') or s.get('preset') or 'Default'),
                    1 if s.get('inject_ips') else 0,
                    max(1, int(s.get('est_min') or 10)),
                    ov_json,
                    s.get('custom_args') or None,
                    s.get('custom_summary') or None,
                ),
            )

    def create_job(self, data: Dict[str, Any]) -> Dict[str, Any]:
        job_id = data.get('id') or f"job-{uuid.uuid4().hex[:10]}"
        date_str = str(data['date']).strip()
        time_str = str(data['time']).strip()
        scheduled_at = self._build_scheduled_at(date_str, time_str)
        cooldown_sec = max(0, int(data.get('cooldown_sec', 60)))
        steps = data.get('steps') or []
        est_min = int(data.get('estimated_min') or self._calc_estimated_min(steps, cooldown_sec))

        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, scheduled_date, scheduled_time, scheduled_at,
                    program, dut_label, cooldown_sec, stop_on_fail,
                    status, estimated_min, error_msg, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, '', ?)
                """,
                (
                    job_id,
                    date_str,
                    time_str,
                    scheduled_at,
                    str(data['program']).strip(),
                    str(data.get('dut_label') or '').strip(),
                    cooldown_sec,
                    1 if data.get('stop_on_fail', True) else 0,
                    est_min,
                    self._now_str(),
                ),
            )
            self._insert_steps(conn, job_id, steps)
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._hydrate_jobs(conn, [row])[0]

    def update_job(self, job_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            existing = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not existing:
                return None
            if existing['status'] == 'RUNNING':
                raise ValueError("Cannot edit a job that is currently RUNNING")

            date_str = str(data['date']).strip()
            time_str = str(data['time']).strip()
            scheduled_at = self._build_scheduled_at(date_str, time_str)
            cooldown_sec = max(0, int(data.get('cooldown_sec', 60)))
            steps = data.get('steps') or []
            est_min = int(data.get('estimated_min') or self._calc_estimated_min(steps, cooldown_sec))

            conn.execute(
                """
                UPDATE jobs SET
                    scheduled_date = ?, scheduled_time = ?, scheduled_at = ?,
                    program = ?, dut_label = ?, cooldown_sec = ?, stop_on_fail = ?,
                    status = 'PENDING', estimated_min = ?, error_msg = '',
                    started_at = NULL, finished_at = NULL
                WHERE id = ?
                """,
                (
                    date_str,
                    time_str,
                    scheduled_at,
                    str(data['program']).strip(),
                    str(data.get('dut_label') or '').strip(),
                    cooldown_sec,
                    1 if data.get('stop_on_fail', True) else 0,
                    est_min,
                    job_id,
                ),
            )
            conn.execute("DELETE FROM job_steps WHERE job_id = ?", (job_id,))
            self._insert_steps(conn, job_id, steps)
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._hydrate_jobs(conn, [row])[0]

    def delete_job(self, job_id: str) -> bool:
        with self._conn() as conn:
            existing = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not existing:
                return False
            if existing['status'] == 'RUNNING':
                raise ValueError("Cannot delete a job that is currently RUNNING")
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return True

    def duplicate_job(self, job_id: str, days_offset: int = 1) -> Optional[Dict[str, Any]]:
        orig = self.get_job(job_id)
        if not orig:
            return None
        new_date = (datetime.strptime(orig['date'], "%Y-%m-%d") + timedelta(days=days_offset)).strftime("%Y-%m-%d")
        payload = {
            'date': new_date,
            'time': orig['time'],
            'program': orig['program'],
            'dut_label': orig['dut_label'],
            'cooldown_sec': orig['cooldown_sec'],
            'stop_on_fail': orig['stop_on_fail'],
            'estimated_min': orig['estimated_min'],
            'steps': orig['steps'],
        }
        return self.create_job(payload)

    # --- МЕТОДЫ ДЛЯ ФОНОВОГО ВОРКЕРА ---

    def claim_next_due_job(self) -> Optional[Dict[str, Any]]:
        """
        Атомарно забирает ближайшую просроченную/текущую PENDING задачу и переводит её в RUNNING.
        Возвращает None, если очередь на паузе, уже есть RUNNING задача или время ещё не пришло.
        """
        now_str = self._now_str()
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            paused_row = conn.execute(
                "SELECT value FROM scheduler_meta WHERE key = 'engine_paused'"
            ).fetchone()
            if paused_row and paused_row['value'] == '1':
                return None

            running_row = conn.execute(
                "SELECT id FROM jobs WHERE status = 'RUNNING' LIMIT 1"
            ).fetchone()
            if running_row:
                return None

            due_row = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'PENDING' AND scheduled_at <= ?
                ORDER BY scheduled_at ASC
                LIMIT 1
                """,
                (now_str,),
            ).fetchone()
            if not due_row:
                return None

            conn.execute(
                "UPDATE jobs SET status = 'RUNNING', started_at = ?, error_msg = '' WHERE id = ?",
                (now_str, due_row['id']),
            )
            updated_row = conn.execute("SELECT * FROM jobs WHERE id = ?", (due_row['id'],)).fetchone()
            return self._hydrate_jobs(conn, [updated_row])[0]

    def update_job_status(self, job_id: str, status: str, error_msg: str = '') -> None:
        now_str = self._now_str()
        finished = now_str if status in ('DONE', 'FAILED', 'CANCELLED') else None
        with self._conn() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, error_msg = ?, finished_at = COALESCE(?, finished_at) WHERE id = ?",
                (status, error_msg, finished, job_id),
            )

    def update_step_status(
        self,
        step_id: int,
        status: str,
        session_id: str = '',
        report_url: str = '',
        error_msg: str = '',
    ) -> None:
        now_str = self._now_str()
        started = now_str if status == 'RUNNING' else None
        finished = now_str if status in ('DONE', 'FAILED', 'CANCELLED') else None
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE job_steps SET
                    status = ?,
                    session_id = CASE WHEN ? != '' THEN ? ELSE session_id END,
                    report_url = CASE WHEN ? != '' THEN ? ELSE report_url END,
                    error_msg = CASE WHEN ? != '' THEN ? ELSE error_msg END,
                    started_at = COALESCE(?, started_at),
                    finished_at = COALESCE(?, finished_at)
                WHERE id = ?
                """,
                (
                    status,
                    session_id, session_id,
                    report_url, report_url,
                    error_msg, error_msg,
                    started, finished,
                    step_id,
                ),
            )

    def recover_stale_running_jobs(self) -> int:
        """Если воркер упал/перезапустился посреди задачи — переводит зависшие RUNNING в FAILED."""
        now_str = self._now_str()
        with self._conn() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'FAILED', error_msg = 'Interrupted by scheduler restart', finished_at = ?
                WHERE status = 'RUNNING'
                """,
                (now_str,),
            )
            conn.execute(
                """
                UPDATE job_steps
                SET status = 'FAILED', error_msg = 'Interrupted by scheduler restart', finished_at = ?
                WHERE status = 'RUNNING'
                """,
                (now_str,),
            )
            return cur.rowcount