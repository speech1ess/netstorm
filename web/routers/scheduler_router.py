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
    """Единая точка загрузки состояния движка и списка всех задач."""
    return {
        "engine": db.get_engine_state(),
        "jobs": db.list_jobs(),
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
    return {"status": "success", "job": job}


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
    return {"status": "success", "job": job}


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