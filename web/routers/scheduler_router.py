#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
REST API для вкладки «Планировщик» (NetStorm Scheduler).
Работает поверх SQLite (lib/scheduler/db.py) и отдаёт хвост scheduler.log.
"""

import os
import re
import sys
import json
import logging
from collections import deque
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

logger = logging.getLogger("pmi_web")

_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))          # web/routers
_BASE_DIR = os.path.dirname(os.path.dirname(_CURRENT_DIR))         # /opt/pmi
_LIB_DIR = os.path.join(_BASE_DIR, "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)

try:
    from shared import SharedConfig
    LOG_BASE_DIR = SharedConfig.get("paths.logs", os.path.join(_BASE_DIR, "logs"))
except Exception:
    SharedConfig = None
    LOG_BASE_DIR = os.path.join(_BASE_DIR, "logs")

from scheduler.db import SchedulerDB

router = APIRouter(prefix="/api/scheduler", tags=["Scheduler"])
db = SchedulerDB()
SCHEDULER_LOG_PATH = os.path.join(LOG_BASE_DIR, "scheduler.log")


class StepPayload(BaseModel):
    scen_id: str
    label: Optional[str] = ""
    preset: str = "default"
    preset_label: Optional[str] = "Default"
    inject_ips: bool = False
    est_min: int = 10
    custom_overrides: Optional[Dict[str, Any]] = None
    custom_args: Optional[str] = None
    custom_summary: Optional[str] = None


class JobPayload(BaseModel):
    date: str
    time: str
    program: str
    dut_label: Optional[str] = ""
    cooldown_sec: int = 60
    stop_on_fail: bool = True
    estimated_min: Optional[int] = None
    steps: List[StepPayload]


class EngineTogglePayload(BaseModel):
    paused: bool


class DuplicatePayload(BaseModel):
    days_offset: int = 1
class ServiceWindowPayload(BaseModel):
    title: str
    kind: str = "once"                     # 'once' | 'recurring'
    start_at: Optional[str] = None         # 'YYYY-MM-DD HH:MM' (для once)
    end_at: Optional[str] = None           # 'YYYY-MM-DD HH:MM' (для once)
    weekdays: List[int] = []               # [0..6] (0=Пн .. 6=Вс, для recurring)
    start_time: Optional[str] = None       # 'HH:MM' (для recurring)
    end_time: Optional[str] = None         # 'HH:MM' (для recurring)
    policy: str = "defer"                  # 'defer' | 'skip'
    enabled: bool = True


class ConflictCheckPayload(BaseModel):
    date: str
    time: str
    estimated_min: int = 10
    exclude_job_id: Optional[str] = None


def _validate_window_payload(payload: ServiceWindowPayload) -> None:
    if not payload.title.strip():
        raise HTTPException(status_code=400, detail="Укажите название сервисного окна.")
    if payload.kind not in ("once", "recurring"):
        raise HTTPException(status_code=400, detail="kind должен быть 'once' или 'recurring'.")
    if payload.policy not in ("defer", "skip"):
        raise HTTPException(status_code=400, detail="policy должна быть 'defer' или 'skip'.")

    if payload.kind == "once":
        if not payload.start_at or not payload.end_at:
            raise HTTPException(status_code=400, detail="Для разового окна укажите start_at и end_at.")
        try:
            s = datetime.strptime(payload.start_at.strip().replace("T", " ")[:16], "%Y-%m-%d %H:%M")
            e = datetime.strptime(payload.end_at.strip().replace("T", " ")[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            raise HTTPException(status_code=400, detail="Формат даты/времени: YYYY-MM-DD HH:MM.")
        if e <= s:
            raise HTTPException(status_code=400, detail="Время окончания окна должно быть позже начала.")
    else:
        valid_days = [d for d in payload.weekdays if 0 <= d <= 6]
        if not valid_days:
            raise HTTPException(status_code=400, detail="Выберите хотя бы один день недели (0=Пн..6=Вс).")
        if not payload.start_time or not payload.end_time:
            raise HTTPException(status_code=400, detail="Укажите start_time и end_time (HH:MM).")
        try:
            datetime.strptime(payload.start_time.strip()[:5], "%H:%M")
            datetime.strptime(payload.end_time.strip()[:5], "%H:%M")
        except ValueError:
            raise HTTPException(status_code=400, detail="Неверный формат времени (ожидается HH:MM).")

def _model_to_dict(model: BaseModel) -> Dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump()
    return model.dict()


def _validate_job_payload(payload: JobPayload) -> None:
    if not payload.steps:
        raise HTTPException(status_code=400, detail="Выберите хотя бы один сценарий.")
    if not payload.program.strip():
        raise HTTPException(status_code=400, detail="Не указана программа тестирования.")
    try:
        datetime.strptime(payload.date.strip(), "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Неверный формат даты (ожидается YYYY-MM-DD).")
    t = payload.time.strip()
    try:
        datetime.strptime(t[:5], "%H:%M")
    except ValueError:
        raise HTTPException(status_code=400, detail="Неверный формат времени (ожидается HH:MM).")

EMIX_PROFILE_RE = re.compile(r"\bastf_[a-z0-9_]*emix[a-z0-9_]*\b")
SCENARIO_KEY_RE = re.compile(r"^\s{4}([A-Za-z0-9_.-]+)\s*:")


def _resolve_program_path(program_filename: str) -> Optional[str]:
    safe_name = os.path.basename(program_filename.strip())
    if not safe_name:
        return None
    cfg_dir = (
        SharedConfig.get("paths.config", os.path.join(_BASE_DIR, "config"))
        if SharedConfig
        else os.path.join(_BASE_DIR, "config")
    )
    candidate = os.path.join(cfg_dir, safe_name)
    return candidate if os.path.isfile(candidate) else None


def _get_ips_capable_scenarios(program_filename: str) -> List[str]:
    path = _resolve_program_path(program_filename)
    if not path:
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except OSError as e:
        logger.warning(f"[Scheduler] Failed to read '{path}': {e}")
        return []

    in_scenarios = False
    cur_scen: Optional[str] = None
    matched_ids: Set[str] = set()

    for line in lines:
        stripped = line.lstrip()
        indent = len(line) - len(stripped)

        if not in_scenarios:
            if indent == 0 and re.match(r"^scenarios\s*:", stripped):
                in_scenarios = True
            continue

        if indent == 0 and stripped and not stripped.startswith("#"):
            break

        m = SCENARIO_KEY_RE.match(line)
        if m and m.group(1) != "label":
            cur_scen = m.group(1)

        if cur_scen and EMIX_PROFILE_RE.search(line):
            matched_ids.add(cur_scen)

    return sorted(matched_ids)

@router.get("/ips-scenarios")
async def get_ips_scenarios(program: str = Query(..., min_length=1)):
    """Возвращает scen_id сценариев, использующих astf_pcap_emixer.py или его алиасы."""
    return {
        "program": os.path.basename(program.strip()),
        "scen_ids": _get_ips_capable_scenarios(program),
    }

@router.get("/state")
async def get_scheduler_state():
    """Единая точка загрузки состояния движка, окон и списка всех задач."""
    return {
        "engine": db.get_engine_state(),
        "jobs": db.list_jobs(),
        "windows": db.list_windows(),
    }


@router.get("/jobs")
async def list_jobs():
    return {"jobs": db.list_jobs()}


@router.post("/jobs")
async def create_job(payload: JobPayload):
    _validate_job_payload(payload)
    job = db.create_job(_model_to_dict(payload))
    logger.info(
        f"[Scheduler] Created job {job['id']} at {job['scheduled_at']} "
        f"({job['program']}, {len(job['steps'])} step(s))"
    )
    conflicts = db.check_conflicts(job["scheduled_at"], job["estimated_min"], exclude_job_id=job["id"])
    return {"status": "success", "job": job, "conflicts": conflicts}


@router.put("/jobs/{job_id}")
async def update_job(job_id: str, payload: JobPayload):
    _validate_job_payload(payload)
    try:
        job = db.update_job(job_id, _model_to_dict(payload))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена.")
    logger.info(f"[Scheduler] Updated job {job_id} -> {job['scheduled_at']}")
    conflicts = db.check_conflicts(job["scheduled_at"], job["estimated_min"], exclude_job_id=job["id"])
    return {"status": "success", "job": job, "conflicts": conflicts}


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str):
    try:
        deleted = db.delete_job(job_id)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not deleted:
        raise HTTPException(status_code=404, detail="Задача не найдена.")
    logger.info(f"[Scheduler] Deleted job {job_id}")
    return {"status": "success", "deleted_id": job_id}


@router.post("/jobs/{job_id}/duplicate")
async def duplicate_job(job_id: str, payload: Optional[DuplicatePayload] = None):
    days_offset = payload.days_offset if payload else 1
    job = db.duplicate_job(job_id, days_offset=days_offset)
    if not job:
        raise HTTPException(status_code=404, detail="Исходная задача не найдена.")
    logger.info(f"[Scheduler] Duplicated job {job_id} -> {job['id']} ({job['scheduled_at']})")
    return {"status": "success", "job": job}


@router.post("/engine")
async def set_engine_state(payload: EngineTogglePayload):
    engine = db.set_engine_paused(payload.paused)
    logger.info(f"[Scheduler] Engine paused set to: {engine['paused']}")
    return {"status": "success", "engine": engine}


@router.get("/log")
async def get_scheduler_log(lines: int = Query(default=200, ge=10, le=2000)):
    if not os.path.exists(SCHEDULER_LOG_PATH):
        return {
            "path": SCHEDULER_LOG_PATH,
            "exists": False,
            "content": "# Файл лога ещё не создан (демон pmi-scheduler не запускался).",
        }
    try:
        with open(SCHEDULER_LOG_PATH, "r", encoding="utf-8", errors="ignore") as f:
            tail = "".join(deque(f, maxlen=lines))
        return {
            "path": SCHEDULER_LOG_PATH,
            "exists": True,
            "content": tail or "# Лог пуст.",
        }
    except Exception as e:
        logger.error(f"[Scheduler] Failed to read log {SCHEDULER_LOG_PATH}: {e}")
        raise HTTPException(status_code=500, detail=f"Ошибка чтения лога: {e}")

@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    try:
        job = db.cancel_job(job_id)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена.")
    logger.info(f"[Scheduler] Cancelled job {job_id}")
    return {"status": "success", "job": job}


@router.post("/conflicts")
async def check_schedule_conflicts(payload: ConflictCheckPayload):
    try:
        datetime.strptime(payload.date.strip(), "%Y-%m-%d")
        datetime.strptime(payload.time.strip()[:5], "%H:%M")
    except ValueError:
        raise HTTPException(status_code=400, detail="Неверный формат даты или времени.")
    sched_at = f"{payload.date.strip()} {payload.time.strip()[:5]}:00"
    return db.check_conflicts(sched_at, payload.estimated_min, exclude_job_id=payload.exclude_job_id)


@router.get("/windows")
async def list_windows():
    return {"windows": db.list_windows(), "active_window": db.get_active_window()}


@router.post("/windows")
async def create_window(payload: ServiceWindowPayload):
    _validate_window_payload(payload)
    win = db.create_window(_model_to_dict(payload))
    logger.info(f"[Scheduler] Created service window {win['id']} ({win['title']}, {win['kind']}, policy={win['policy']})")
    return {"status": "success", "window": win}


@router.put("/windows/{win_id}")
async def update_window(win_id: str, payload: ServiceWindowPayload):
    _validate_window_payload(payload)
    win = db.update_window(win_id, _model_to_dict(payload))
    if not win:
        raise HTTPException(status_code=404, detail="Сервисное окно не найдено.")
    logger.info(f"[Scheduler] Updated service window {win_id}")
    return {"status": "success", "window": win}


@router.delete("/windows/{win_id}")
async def delete_window(win_id: str):
    if not db.delete_window(win_id):
        raise HTTPException(status_code=404, detail="Сервисное окно не найдено.")
    logger.info(f"[Scheduler] Deleted service window {win_id}")
    return {"status": "success", "deleted_id": win_id}