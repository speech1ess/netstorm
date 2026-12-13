#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Фоновый демон планировщика NetStorm (pmi-scheduler.service).
Читает очередь из SQLite (data/scheduler.db), запускает scenario_runner.py
с нужной программой/пресетом/custom-нагрузкой без правки самого раннера,
автоматически снимает Web Mode паузу с флагом IPS, подставляет DUT Label
и пишет сводный лог в /opt/pmi/logs/scheduler.log.
"""

import os
import re
import sys
import time
import json
import shlex
import signal
import logging
import threading
import subprocess
from typing import Dict, List, Optional, Set, Tuple
from collections import deque

_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))   # lib/scheduler
_LIB_DIR = os.path.dirname(_CURRENT_DIR)                    # lib
_BASE_DIR = os.path.dirname(_LIB_DIR)                       # /opt/pmi

if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)

try:
    from shared import SharedConfig
    BASE_DIR = SharedConfig.get("paths.base", _BASE_DIR)
    LOG_BASE_DIR = SharedConfig.get("paths.logs", os.path.join(BASE_DIR, "logs"))
    RESULTS_DIR = SharedConfig.get("paths.results", os.path.join(BASE_DIR, "results"))
    _MONITOR_IP = SharedConfig.get("nodes.monitor.net.ip", "10.207.129.23")
except Exception:
    BASE_DIR = _BASE_DIR
    LOG_BASE_DIR = os.path.join(BASE_DIR, "logs")
    RESULTS_DIR = os.path.join(BASE_DIR, "results")
    _MONITOR_IP = "10.207.129.23"

from scheduler.db import SchedulerDB

RUNNER_SCRIPT = os.path.join(_LIB_DIR, "runners", "scenario_runner.py")
REPORTER_SCRIPT = os.path.join(_LIB_DIR, "reporting", "reporter.py")
SESSION_STATE_FILE = os.path.join(BASE_DIR, ".session_state.json")
SCHEDULER_LOG_PATH = os.path.join(LOG_BASE_DIR, "scheduler.log")
REPORTS_BASE_URL = os.environ.get("PMI_REPORTS_BASE_URL", f"http://{_MONITOR_IP}:8080").rstrip("/")

ACTIVE_TEST_PATTERN = "scenario_runner.py|jmeter_driver.py|trex_driver.py"
SESSION_DIR_RE = re.compile(r"^\d{8}_\d{6}$")
META_FROZEN_RE = re.compile(r"/(\d{8}_\d{6})/session_meta\.json")

POLL_INTERVAL_SEC = 3.0
HEARTBEAT_EVERY_SEC = 5.0

os.makedirs(LOG_BASE_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [SCHED] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(SCHEDULER_LOG_PATH, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("pmi_scheduler")


class SchedulerWorker:
    def __init__(self):
        self.db = SchedulerDB()
        self.stop_event = threading.Event()
        self._last_hb = 0.0
        self._last_busy_log = 0.0
        self._last_window_log = 0.0

    def request_stop(self, signum, _frame):
        log.warning(f"Received signal {signum}. Stopping scheduler worker gracefully...")
        self.stop_event.set()

    def _touch_heartbeat(self, force: bool = False, stand_busy: Optional[bool] = None) -> None:
        now = time.monotonic()
        if force or (now - self._last_hb) >= HEARTBEAT_EVERY_SEC:
            try:
                self.db.update_heartbeat(stand_busy=stand_busy)
                self._last_hb = now
            except Exception as e:
                log.error(f"Heartbeat update failed: {e}")

    @staticmethod
    def _is_stand_busy() -> bool:
        try:
            res = subprocess.run(
                ["pgrep", "-f", ACTIVE_TEST_PATTERN],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return res.returncode == 0
        except Exception:
            return False

    @staticmethod
    def _snapshot_session_dirs() -> Set[str]:
        if not os.path.isdir(LOG_BASE_DIR):
            return set()
        try:
            return {name for name in os.listdir(LOG_BASE_DIR) if SESSION_DIR_RE.match(name)}
        except OSError:
            return set()

    @staticmethod
    def _detect_new_session_dir(before_dirs: Set[str]) -> Optional[str]:
        current = SchedulerWorker._snapshot_session_dirs()
        created = sorted(current - before_dirs)
        return created[-1] if created else None

    @staticmethod
    def _patch_dut_label(session_id: str, dut_label: str) -> bool:
        if not dut_label or not session_id:
            return False
        meta_path = os.path.join(LOG_BASE_DIR, session_id, "session_meta.json")
        if not os.path.exists(meta_path):
            return False
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            if meta.get("dut_label") == dut_label:
                return True
            meta["dut_label"] = dut_label
            tmp_path = meta_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, meta_path)
            log.info(f"[{session_id}] Applied custom DUT Label: '{dut_label}'")
            return True
        except Exception as e:
            log.warning(f"[{session_id}] Failed to patch dut_label in session_meta.json: {e}")
            return False

    @staticmethod
    def _auto_resume_pause_if_needed(inject_ips: bool) -> bool:
        if not os.path.exists(SESSION_STATE_FILE):
            return False
        try:
            with open(SESSION_STATE_FILE, "r", encoding="utf-8") as f:
                st = json.load(f)
            if st.get("status") == "pause":
                tmp_path = SESSION_STATE_FILE + ".tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(
                        {"status": "running", "options": {"inject_ips": bool(inject_ips)}},
                        f,
                    )
                os.replace(tmp_path, SESSION_STATE_FILE)
                log.info(f"Auto-resumed Web Mode pause (inject_ips={bool(inject_ips)})")
                return True
        except Exception:
            pass
        return False

    @staticmethod
    def _build_runner_cmd(step: Dict) -> List[str]:
        cmd = [sys.executable, RUNNER_SCRIPT, step["scen_id"]]
        preset = (step.get("preset") or "default").strip()
        if preset and preset.lower() not in ("default", "null", "none", "custom"):
            cmd.append(preset)
        cmd.append("--batch")

        if step.get("custom_overrides"):
            cmd.extend([
                "--custom-payload",
                json.dumps(step["custom_overrides"], ensure_ascii=False),
            ])
        elif step.get("custom_args"):
            # Убираем одиночный --report, чтобы не сбить парсер пар --key val в scenario_runner.py
            tokens = [t for t in shlex.split(step["custom_args"]) if t != "--report"]
            cmd.extend(tokens)
        return cmd

    def _wait_for_report(self, session_id: str, timeout_sec: int = 35) -> str:
        if not session_id:
            return ""
        report_file = os.path.join(RESULTS_DIR, session_id, f"report_{session_id}.html")
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline and not self.stop_event.is_set():
            if os.path.exists(report_file) and os.path.getsize(report_file) > 0:
                return f"{REPORTS_BASE_URL}/{session_id}/report_{session_id}.html"
            self._touch_heartbeat()
            time.sleep(1.0)
        if os.path.exists(report_file):
            return f"{REPORTS_BASE_URL}/{session_id}/report_{session_id}.html"
        return ""

    def _run_step(self, job: Dict, step: Dict) -> Tuple[bool, str, str, str]:
        """
        Запускает один шаг через scenario_runner.py.
        Возвращает: (ok, session_id, report_url, error_msg).
        """
        cmd = self._build_runner_cmd(step)
        env = os.environ.copy()
        env["PMI_CURRENT_CONFIG"] = job["program"]
        env["PYTHONUNBUFFERED"] = "1"
        py_paths = [_LIB_DIR, os.path.join(_LIB_DIR, "monitoring")]
        if env.get("PYTHONPATH"):
            py_paths.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(py_paths)

        dut_label = (job.get("dut_label") or "").strip()
        inject_ips = bool(step.get("inject_ips"))
        before_dirs = self._snapshot_session_dirs()

        log.info(
            f"[Job {job['id']}] Step #{step['step_order'] + 1} START: "
            f"{step['scen_id']} (preset={step['preset']}, ips={inject_ips}, program={job['program']})"
        )
        log.info(f"[Job {job['id']}] CMD: {' '.join(shlex.quote(c) for c in cmd)}")

        stdout_tail = deque(maxlen=30)
        stdout_state = {"session_id": "", "finished_ok": False, "last_error": ""}

        def _drain_stdout(pipe):
            try:
                for raw_line in iter(pipe.readline, ""):
                    line = raw_line.strip()
                    if not line:
                        continue
                    stdout_tail.append(line)
                    if not stdout_state["session_id"]:
                        m = META_FROZEN_RE.search(line)
                        if m:
                            stdout_state["session_id"] = m.group(1)
                    if f"Orchestrator finished: {step['scen_id']}" in line:
                        stdout_state["finished_ok"] = True
                    if any(k in line for k in ("not found.", "CRITICAL", "ERROR", "Error:", "Exception:")):
                        stdout_state["last_error"] = line[:240]
            except Exception:
                pass
            finally:
                try:
                    pipe.close()
                except Exception:
                    pass

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="ignore",
                env=env,
            )
        except Exception as e:
            return False, "", "", f"Failed to spawn scenario_runner.py: {e}"

        reader = threading.Thread(target=_drain_stdout, args=(proc.stdout,), daemon=True)
        reader.start()

        session_id = ""
        dut_patched = not bool(dut_label)

        while proc.poll() is None:
            self._touch_heartbeat()

            if not session_id:
                session_id = stdout_state["session_id"] or (self._detect_new_session_dir(before_dirs) or "")
                if session_id:
                    log.info(f"[Job {job['id']}] Detected session_id={session_id}")
                    self.db.update_step_status(step["id"], "RUNNING", session_id=session_id)

            if session_id and not dut_patched:
                dut_patched = self._patch_dut_label(session_id, dut_label)

            # Снимаем паузу только после патча dut_label (если session_meta.json уже создан)
            if dut_patched or not session_id:
                self._auto_resume_pause_if_needed(inject_ips)

            if self.stop_event.is_set():
                log.warning(f"[Job {job['id']}] Worker stopping, terminating active step PID={proc.pid}...")
                try:
                    proc.terminate()
                except Exception:
                    pass
                break

            time.sleep(0.4)

        rc = proc.wait()
        reader.join(timeout=3.0)

        if not session_id:
            session_id = stdout_state["session_id"] or (self._detect_new_session_dir(before_dirs) or "")

        # Страховка: если dut_label не успел примениться до финиша — патчим и пересобираем отчёт
        rebuilt_report = False
        if session_id and dut_label and not dut_patched:
            if self._patch_dut_label(session_id, dut_label) and os.path.exists(REPORTER_SCRIPT):
                log.info(f"[{session_id}] Re-running reporter.py to apply custom DUT Label...")
                subprocess.call([sys.executable, REPORTER_SCRIPT, session_id], env=env)
                rebuilt_report = True

        def _dump_tail():
            if stdout_tail:
                log.error(
                    f"[Job {job['id']}] --- Runner output tail ({len(stdout_tail)} lines) ---\n"
                    + "\n".join(stdout_tail)
                    + "\n--- End of runner output ---"
                )

        # Проверяем успешность завершения (scenario_runner.py возвращает rc=0 даже при return False)
        if self.stop_event.is_set():
            return False, session_id, "", "Interrupted by scheduler service shutdown"
        if rc != 0:
            _dump_tail()
            detail = stdout_state["last_error"] or (stdout_tail[-1] if stdout_tail else "")
            msg = f"Process exited with code {rc}" + (f": {detail}" if detail else "")
            return False, session_id, "", msg[:300]
        if not session_id:
            _dump_tail()
            detail = stdout_state["last_error"] or (stdout_tail[-1] if stdout_tail else "No session created")
            return False, "", "", detail[:300]

        report_url = self._wait_for_report(session_id, timeout_sec=10 if rebuilt_report else 35)
        finished_ok = stdout_state["finished_ok"] or bool(report_url)
        if not finished_ok:
            _dump_tail()
            detail = stdout_state["last_error"] or "Scenario finished without report/completion marker"
            return False, session_id, report_url, detail[:300]

        return True, session_id, report_url, ""

    def _sleep_cooldown(self, seconds: int, job_id: str) -> bool:
        if seconds <= 0:
            return True
        log.info(f"[Job {job_id}] Cooldown pause: {seconds}s...")
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.stop_event.is_set():
                return False
            self._touch_heartbeat()
            time.sleep(min(1.0, max(0.1, deadline - time.monotonic())))
        return True

    def execute_job(self, job: Dict) -> None:
        job_id = job["id"]
        steps = job.get("steps", [])
        cooldown_sec = int(job.get("cooldown_sec") or 0)
        stop_on_fail = bool(job.get("stop_on_fail", True))
        done_steps = 0
        failed_steps = 0
        aborted = False

        log.info(
            f"=== JOB START [{job_id}] | {job['date']} {job['time']} | "
            f"program={job['program']} | dut_label='{job.get('dut_label') or 'default'}' | "
            f"steps={len(steps)} ==="
        )

        failed_steps = 0
        aborted = False

        for idx, step in enumerate(steps):
            if self.stop_event.is_set():
                self.db.update_step_status(step["id"], "CANCELLED", error_msg="Worker stopped")
                aborted = True
                continue

            if aborted:
                self.db.update_step_status(step["id"], "CANCELLED", error_msg="Skipped due to previous step failure")
                continue

            self.db.update_step_status(step["id"], "RUNNING")
            ok, session_id, report_url, err_msg = self._run_step(job, step)

            if ok:
                self.db.update_step_status(
                    step["id"], "DONE", session_id=session_id, report_url=report_url
                )
                log.info(
                    f"[Job {job_id}] Step #{idx + 1} DONE: {step['scen_id']} "
                    f"| session={session_id} | report={report_url or 'pending'}"
                )
                done_steps += 1
            else:
                failed_steps += 1
                self.db.update_step_status(
                    step["id"], "FAILED", session_id=session_id, report_url=report_url, error_msg=err_msg
                )
                log.error(f"[Job {job_id}] Step #{idx + 1} FAILED: {step['scen_id']} | {err_msg}")
                if stop_on_fail:
                    aborted = True
                    continue

            if idx < len(steps) - 1 and not aborted:
                if not self._sleep_cooldown(cooldown_sec, job_id):
                    aborted = True

        if self.stop_event.is_set():
            summary = f"Interrupted by shutdown ({done_steps}/{len(steps)} done)"
            self.db.update_job_status(job_id, "CANCELLED", error_msg=summary)
            log.warning(f"=== JOB CANCELLED [{job_id}]: {summary} ===")
        elif failed_steps > 0 and done_steps > 0:
            summary = f"Partial: {done_steps}/{len(steps)} done, {failed_steps} failed"
            self.db.update_job_status(job_id, "PARTIAL", error_msg=summary)
            log.warning(f"=== JOB PARTIAL [{job_id}]: {summary} ===")
        elif failed_steps > 0:
            summary = f"{failed_steps} of {len(steps)} step(s) failed"
            self.db.update_job_status(job_id, "FAILED", error_msg=summary)
            log.error(f"=== JOB FAILED [{job_id}]: {summary} ===")
        else:
            self.db.update_job_status(job_id, "DONE")
            log.info(f"=== JOB DONE [{job_id}]: All {len(steps)} step(s) completed ===")

    def run_forever(self) -> None:
        log.info(f"NetStorm Scheduler Worker starting (DB={self.db.db_path})...")
        recovered = self.db.recover_stale_running_jobs()
        if recovered:
            log.warning(f"Recovered {recovered} stale RUNNING job(s) from previous crash -> FAILED.")

        self._touch_heartbeat(force=True)

        while not self.stop_event.is_set():
            self._touch_heartbeat()
            try:
                stand_busy = self._is_stand_busy()
                self._touch_heartbeat(stand_busy=stand_busy)
                active_window = self.db.get_active_window()

                if active_window:
                    end_short = active_window["active_end"][11:16]
                    if active_window["policy"] == "skip":
                        reason = f"Пропущено: сервисное окно «{active_window['title']}» (до {end_short})"
                        skipped = self.db.skip_due_jobs(reason)
                        if skipped:
                            log.warning(f"Service window '{active_window['title']}' skipped job(s): {skipped}")
                    else:
                        reason = f"Отложено: сервисное окно «{active_window['title']}» (до {end_short})"
                        deferred = self.db.defer_due_jobs(reason)
                        now = time.monotonic()
                        if deferred or (now - self._last_window_log >= 60.0):
                            log.info(f"Service window active: '{active_window['title']}' until {active_window['active_end']} (policy=defer)")
                            self._last_window_log = now
                elif stand_busy:
                    self.db.defer_due_jobs("Отложено: стенд занят активным тестом")
                    now = time.monotonic()
                    if now - self._last_busy_log >= 30.0:
                        log.info("Stand is busy (active scenario/driver detected). Waiting...")
                        self._last_busy_log = now
                else:
                    job = self.db.claim_next_due_job()
                    if job:
                        self._touch_heartbeat(force=True, stand_busy=True)
                        self.execute_job(job)
                        self._touch_heartbeat(force=True, stand_busy=False)
                        continue
            except Exception as e:
                log.exception(f"Unexpected error in scheduler loop: {e}")

            self.stop_event.wait(POLL_INTERVAL_SEC)

        log.info("NetStorm Scheduler Worker stopped cleanly.")


def main():
    worker = SchedulerWorker()
    signal.signal(signal.SIGTERM, worker.request_stop)
    signal.signal(signal.SIGINT, worker.request_stop)
    worker.run_forever()


if __name__ == "__main__":
    main()