#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Incremental SQLite registry and cache for PMI reporting.
Non-invasive module: can be initialized and smoke-tested standalone
before wiring into scanner.py / generate_index.py.
"""

import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCHEMA_VERSION = "1"
DEFAULT_PARSER_VERSION = "1"
DEFAULT_DB_PATH = "/var/lib/netstorm/reports.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    day_key TEXT NOT NULL DEFAULT 'unknown',
    day_label TEXT NOT NULL DEFAULT '',
    weekday TEXT NOT NULL DEFAULT '',
    dut_key TEXT,
    dut_display TEXT,
    dut_modes TEXT,
    stand_mode TEXT,
    is_calibration INTEGER NOT NULL DEFAULT 0,
    dut_type TEXT NOT NULL DEFAULT 'ngfw',
    scenario_code TEXT NOT NULL DEFAULT 'UNKNOWN',
    scenario_name TEXT NOT NULL DEFAULT 'Unknown Scenario',
    status_text TEXT NOT NULL DEFAULT 'No Report',
    status_icon TEXT NOT NULL DEFAULT '⚪',
    is_success INTEGER NOT NULL DEFAULT 0,
    exclude_from_summary INTEGER NOT NULL DEFAULT 0,
    duration_sec INTEGER NOT NULL DEFAULT 0,
    main_metric TEXT NOT NULL DEFAULT '-',
    metric_val REAL NOT NULL DEFAULT 0.0,
    report_mtime_ns INTEGER NOT NULL DEFAULT 0,
    report_size INTEGER NOT NULL DEFAULT 0,
    meta_mtime_ns INTEGER NOT NULL DEFAULT 0,
    log_mtime_ns INTEGER NOT NULL DEFAULT 0,
    parser_version TEXT NOT NULL DEFAULT '1',
    local_present INTEGER NOT NULL DEFAULT 1,
    payload_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runs_day_key ON runs(day_key);
CREATE INDEX IF NOT EXISTS idx_runs_dut_key ON runs(dut_key);
CREATE INDEX IF NOT EXISTS idx_runs_stand_mode ON runs(stand_mode);
CREATE INDEX IF NOT EXISTS idx_runs_calibration ON runs(is_calibration);

CREATE TABLE IF NOT EXISTS mirror_state (
    run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
    mirror_synced INTEGER NOT NULL DEFAULT 0,
    mirror_path TEXT,
    mirror_mtime_ns INTEGER NOT NULL DEFAULT 0,
    needs_resync INTEGER NOT NULL DEFAULT 0,
    archived_local INTEGER NOT NULL DEFAULT 0,
    synced_at TEXT
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect_db(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_db(db_path: str = DEFAULT_DB_PATH, parser_version: str = DEFAULT_PARSER_VERSION) -> None:
    conn = connect_db(db_path)
    try:
        with conn:
            conn.executescript(SCHEMA_SQL)
            now = _now_iso()
            conn.executemany(
                """
                INSERT INTO meta (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                [
                    ("schema_version", str(SCHEMA_VERSION)),
                    ("parser_version", str(parser_version)),
                    ("initialized_at", now),
                ],
            )
    finally:
        conn.close()


def file_fingerprint(path: Optional[str]) -> tuple[int, int]:
    if not path:
        return 0, 0
    try:
        st = os.stat(path)
        return int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        return 0, 0


def get_run_fingerprints(db_path: str = DEFAULT_DB_PATH) -> Dict[str, Dict[str, Any]]:
    if not Path(db_path).exists():
        return {}
    conn = connect_db(db_path)
    try:
        rows = conn.execute(
            """
            SELECT run_id, report_mtime_ns, report_size, meta_mtime_ns,
                   log_mtime_ns, parser_version, local_present
            FROM runs
            """
        ).fetchall()
        return {r["run_id"]: dict(r) for r in rows}
    finally:
        conn.close()


def upsert_run(
    db_path: str,
    run: Dict[str, Any],
    fingerprints: Dict[str, int],
    parser_version: str = DEFAULT_PARSER_VERSION,
    stand_mode: Optional[str] = None,
    is_calibration: Optional[bool] = None,
) -> None:
    meta = run.get("meta") or {}
    run_id = str(run["dir_name"])
    rep_mtime, rep_size = fingerprints.get("report_mtime_ns", 0), fingerprints.get("report_size", 0)
    meta_mtime = fingerprints.get("meta_mtime_ns", 0)
    log_mtime = fingerprints.get("log_mtime_ns", 0)
    local_present = 1 if fingerprints.get("local_present", 1) else 0

    dut_modes = run.get("dut_modes")
    cal_flag = 1 if (is_calibration if is_calibration is not None else (run.get("dut_key") == "calibration")) else 0
    eff_stand_mode = stand_mode if stand_mode is not None else (dut_modes if cal_flag else None)

    now = _now_iso()
    payload = json.dumps(run, ensure_ascii=False, default=str)

    conn = connect_db(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, day_key, day_label, weekday, dut_key, dut_display,
                    dut_modes, stand_mode, is_calibration, dut_type,
                    scenario_code, scenario_name, status_text, status_icon,
                    is_success, exclude_from_summary, duration_sec,
                    main_metric, metric_val, report_mtime_ns, report_size,
                    meta_mtime_ns, log_mtime_ns, parser_version,
                    local_present, payload_json, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(run_id) DO UPDATE SET
                    day_key = excluded.day_key,
                    day_label = excluded.day_label,
                    weekday = excluded.weekday,
                    dut_key = excluded.dut_key,
                    dut_display = excluded.dut_display,
                    dut_modes = excluded.dut_modes,
                    stand_mode = excluded.stand_mode,
                    is_calibration = excluded.is_calibration,
                    dut_type = excluded.dut_type,
                    scenario_code = excluded.scenario_code,
                    scenario_name = excluded.scenario_name,
                    status_text = excluded.status_text,
                    status_icon = excluded.status_icon,
                    is_success = excluded.is_success,
                    exclude_from_summary = excluded.exclude_from_summary,
                    duration_sec = excluded.duration_sec,
                    main_metric = excluded.main_metric,
                    metric_val = excluded.metric_val,
                    report_mtime_ns = excluded.report_mtime_ns,
                    report_size = excluded.report_size,
                    meta_mtime_ns = excluded.meta_mtime_ns,
                    log_mtime_ns = excluded.log_mtime_ns,
                    parser_version = excluded.parser_version,
                    local_present = excluded.local_present,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    run_id,
                    run.get("day_key") or "unknown",
                    run.get("day_label") or "",
                    run.get("weekday") or "",
                    run.get("dut_key"),
                    run.get("dut_display"),
                    dut_modes,
                    eff_stand_mode,
                    cal_flag,
                    meta.get("type") or "ngfw",
                    meta.get("scenario_code") or "UNKNOWN",
                    meta.get("scenario_name") or "Unknown Scenario",
                    meta.get("status_text") or "No Report",
                    meta.get("status_icon") or "⚪",
                    1 if meta.get("is_success") else 0,
                    1 if meta.get("exclude_from_summary") else 0,
                    int(meta.get("duration_sec") or 0),
                    meta.get("main_metric") or "-",
                    float(meta.get("metric_val") or 0.0),
                    int(rep_mtime),
                    int(rep_size),
                    int(meta_mtime),
                    int(log_mtime),
                    str(parser_version),
                    local_present,
                    payload,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO mirror_state (run_id, mirror_synced, needs_resync)
                VALUES (?, 0, 0)
                ON CONFLICT(run_id) DO UPDATE SET
                    needs_resync = CASE
                        WHEN mirror_state.mirror_synced = 1 THEN 1
                        ELSE mirror_state.needs_resync
                    END
                """,
                (run_id,),
            )
    finally:
        conn.close()


def mark_mirror_synced(
    db_path: str,
    run_ids: Iterable[str],
    mirror_path: Optional[str] = None,
    mirror_mtime_ns: int = 0,
) -> int:
    ids = [str(r) for r in run_ids]
    if not ids:
        return 0
    now = _now_iso()
    conn = connect_db(db_path)
    try:
        with conn:
            for rid in ids:
                conn.execute(
                    """
                    INSERT INTO mirror_state (
                        run_id, mirror_synced, mirror_path, mirror_mtime_ns, needs_resync, synced_at
                    ) VALUES (?, 1, ?, ?, 0, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        mirror_synced = 1,
                        mirror_path = COALESCE(excluded.mirror_path, mirror_state.mirror_path),
                        mirror_mtime_ns = CASE
                            WHEN excluded.mirror_mtime_ns > 0 THEN excluded.mirror_mtime_ns
                            ELSE mirror_state.mirror_mtime_ns
                        END,
                        needs_resync = 0,
                        synced_at = excluded.synced_at
                    """,
                    (rid, mirror_path, int(mirror_mtime_ns), now),
                )
        return len(ids)
    finally:
        conn.close()


def load_runs_for_index(db_path: str = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    if not Path(db_path).exists():
        return []
    conn = connect_db(db_path)
    try:
        rows = conn.execute(
            "SELECT payload_json FROM runs ORDER BY run_id DESC"
        ).fetchall()
        out = []
        for r in rows:
            try:
                out.append(json.loads(r["payload_json"]))
            except Exception:
                continue
        return out
    finally:
        conn.close()


def get_stats(db_path: str = DEFAULT_DB_PATH) -> Dict[str, Any]:
    conn = connect_db(db_path)
    try:
        total_runs = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        cal_runs = conn.execute("SELECT COUNT(*) FROM runs WHERE is_calibration = 1").fetchone()[0]
        synced = conn.execute("SELECT COUNT(*) FROM mirror_state WHERE mirror_synced = 1").fetchone()[0]
        resync = conn.execute("SELECT COUNT(*) FROM mirror_state WHERE needs_resync = 1").fetchone()[0]
        meta_rows = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta").fetchall()}
        return {
            "db_path": db_path,
            "runs_total": total_runs,
            "calibration_runs": cal_runs,
            "mirror_synced": synced,
            "needs_resync": resync,
            "meta": meta_rows,
        }
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="PMI reports SQLite cache utility")
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help="Path to SQLite DB")
    parser.add_argument("--init", action="store_true", help="Initialize schema")
    parser.add_argument("--parser-version", default=DEFAULT_PARSER_VERSION)
    parser.add_argument("--stats", action="store_true", help="Print DB statistics")
    args = parser.parse_args()

    if args.init:
        init_db(args.db, parser_version=args.parser_version)
    if args.stats or not args.init:
        print(json.dumps(get_stats(args.db), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
