# -*- coding: utf-8 -*-
import json
import math
import os
import re
import time
from shared import SharedConfig

BASE_DIR = SharedConfig.get('paths.base_dir', '/opt/pmi')
TIMER_STATE_FILE = os.path.join(BASE_DIR, '.runtime_timer.json')


def parse_seconds(val, default=0.0) -> float:
    if val is None:
        return float(default)
    if isinstance(val, (int, float)):
        return max(0.0, float(val))
    s = str(val).strip().lower()
    if not s:
        return float(default)
    try:
        return max(0.0, float(s))
    except ValueError:
        pass
    m = re.match(r'^(\d+(?:\.\d+)?)\s*([smhd])$', s)
    if m:
        num = float(m.group(1))
        mul = {'s': 1.0, 'm': 60.0, 'h': 3600.0, 'd': 86400.0}[m.group(2)]
        return num * mul
    return float(default)


def estimate_binary_remaining(min_val, max_val, precision, iteration, max_iterations=15) -> int:
    span = max(0.0, float(max_val) - float(min_val))
    prec = max(1e-9, float(precision))
    if span <= prec:
        return 0
    steps = math.ceil(math.log2(span / prec))
    cap = max(0, int(max_iterations) - int(iteration) + 1)
    return max(1, min(steps, cap))


class RuntimeTimer:
    """Атомарный трекер прогресса и обратного отсчета текущей сессии для Web UI."""

    def __init__(self, state_file: str = TIMER_STATE_FILE):
        self.state_file = state_file
        self._state = {}
        self._rem_after_step = None
        self._rem_after_cooldown = None

    def _write(self):
        tmp = self.state_file + ".tmp"
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self._state, f, ensure_ascii=False)
            os.replace(tmp, self.state_file)
        except Exception:
            pass

    def start_session(self, session_id: str, scenario_id: str, label: str = ""):
        now = time.time()
        self._rem_after_step = None
        self._rem_after_cooldown = None
        self._state = {
            "session_id": str(session_id or ""),
            "scenario_id": str(scenario_id or ""),
            "label": str(label or scenario_id or ""),
            "mode": "fixed",
            "phase": "starting",
            "started_at": now,
            "phase_started_at": now,
            "phase_end_at": None,
            "total_end_at": None,
            "total_is_est": False,
            "step_idx": None,
            "step_total": None,
            "step_label": "",
        }
        self._write()

    def set_step_plan(
        self,
        mode: str,
        step_idx=None,
        step_total=None,
        rem_after_step_sec=None,
        rem_after_cooldown_sec=None,
        total_is_est: bool = False,
        step_label: str = "",
    ):
        self._rem_after_step = rem_after_step_sec
        self._rem_after_cooldown = rem_after_cooldown_sec
        self._state.update({
            "mode": mode,
            "step_idx": step_idx,
            "step_total": step_total,
            "total_is_est": bool(total_is_est),
            "step_label": str(step_label or ""),
        })
        self._write()

    def begin_step(self, duration_sec: float):
        now = time.time()
        dur = parse_seconds(duration_sec, 0.0)
        mode = self._state.get("mode", "fixed")

        if mode == "sweep" or dur <= 0:
            phase_end = None
            total_end = None
        else:
            phase_end = now + dur
            if self._rem_after_step is not None:
                total_end = phase_end + max(0.0, float(self._rem_after_step))
            else:
                total_end = phase_end if self._state.get("step_total") in (None, 1) else None

        self._state.update({
            "phase": "running",
            "phase_started_at": now,
            "phase_end_at": phase_end,
            "total_end_at": total_end,
        })
        self._write()

    def begin_cooldown(self, sleep_sec: float):
        now = time.time()
        dur = parse_seconds(sleep_sec, 0.0)
        phase_end = (now + dur) if dur > 0 else None
        total_end = None
        if phase_end is not None and self._rem_after_cooldown is not None:
            total_end = phase_end + max(0.0, float(self._rem_after_cooldown))
        self._state.update({
            "phase": "cooldown",
            "phase_started_at": now,
            "phase_end_at": phase_end,
            "total_end_at": total_end,
        })
        self._write()

    def set_paused(self, prompt_msg: str = ""):
        now = time.time()
        self._state.update({
            "phase": "paused",
            "phase_started_at": now,
            "phase_end_at": None,
            "total_end_at": None,
            "step_label": (prompt_msg or "")[:120],
        })
        self._write()

    def set_finalizing(self):
        now = time.time()
        self._state.update({
            "phase": "finalizing",
            "phase_started_at": now,
            "phase_end_at": None,
            "total_end_at": None,
        })
        self._write()

    def clear(self):
        self._state = {}
        self._rem_after_step = None
        self._rem_after_cooldown = None
        try:
            if os.path.exists(self.state_file):
                os.remove(self.state_file)
        except OSError:
            pass


def read_runtime_timer(state_file: str = TIMER_STATE_FILE):
    if not os.path.exists(state_file):
        return None
    try:
        with open(state_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) and data.get("phase") else None
    except Exception:
        return None


runtime_timer = RuntimeTimer()