#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import subprocess
import datetime
import shutil
import signal
import logging
import copy
import json
import yaml
import builtins
from typing import Optional

try:
    from jinja2 import Template, Environment, FileSystemLoader, StrictUndefined
except ImportError:
    print("\033[91mCRITICAL ERROR: 'jinja2' library is missing.\033[0m")
    print("Please install it: pip3 install jinja2")
    sys.exit(1)

# ═══════════════════════════════════════════════════════════
# 1. COLORS
# ═══════════════════════════════════════════════════════════
class Colors:
    RED     = '\033[0;31m'
    GREEN   = '\033[0;32m'
    YELLOW  = '\033[1;33m'
    BLUE    = '\033[0;34m'
    MAGENTA = '\033[0;35m'
    CYAN    = '\033[0;36m'
    BOLD    = '\033[1m'
    ENDC    = '\033[0m'
    DIM     = '\033[2m'

# ═══════════════════════════════════════════════════════════
# 2. CONFIG ENGINE (Jinja2 Version)
# ═══════════════════════════════════════════════════════════
def _deep_merge_override(base: dict, override: dict, replace_keys=("interfaces",)) -> dict:
    """Рекурсивный merge runtime_override поверх global.yaml (interfaces заменяется целиком)."""
    for k, v in override.items():
        if k not in replace_keys and isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge_override(base[k], v, replace_keys=replace_keys)
        else:
            base[k] = copy.deepcopy(v)
    return base


class ConfigLoader:
    _instance = None
    _base_config = None
    _global_config = None
    _override_path = None
    _override_mtime = -1.0
    _cache = {}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(ConfigLoader, cls).__new__(cls)
            cls._instance._load_global()
        return cls._instance

    def _load_global(self):
        """Loads global.yaml, renders Jinja2 context, and applies runtime_override."""
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        config_path = os.path.join(base_dir, 'config', 'global.yaml')

        if not os.path.exists(config_path):
            self._base_config = {'paths': {'base': base_dir}}
            self._global_config = copy.deepcopy(self._base_config)
            return

        with open(config_path, 'r', encoding='utf-8') as f:
            raw_text = f.read()
        raw_yaml = yaml.safe_load(raw_text) or {}

        if 'paths' not in raw_yaml: raw_yaml['paths'] = {}
        if 'base' not in raw_yaml['paths']: raw_yaml['paths']['base'] = base_dir

        env = Environment(loader=FileSystemLoader(os.path.dirname(config_path)))
        template = env.from_string(raw_text)
        rendered_yaml = template.render(raw_yaml)

        self._base_config = yaml.safe_load(rendered_yaml) or {}
        self._override_path = self._base_config.get('runtime_override')
        self._override_mtime = -1.0
        self._global_config = copy.deepcopy(self._base_config)
        self._refresh_override()

    def _refresh_override(self):
        """Hot-reloads runtime_override JSON (active_stand.json) when file mtime changes."""
        path = self._override_path
        if not path:
            return
        try:
            mtime = os.path.getmtime(path) if os.path.exists(path) else None
        except OSError:
            mtime = None

        if mtime == self._override_mtime:
            return

        merged = copy.deepcopy(self._base_config)
        if mtime is not None:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    override_data = json.load(f)
                if isinstance(override_data, dict):
                    _deep_merge_override(merged, override_data)
            except Exception as e:
                sys.stderr.write(f"⚠️ [ConfigLoader] Failed to load runtime_override '{path}': {e}\n")

        self._global_config = merged
        self._override_mtime = mtime
        self._cache.clear()

    def load_yaml(self, filename: str) -> dict:
        """Loads any YAML from config/ dir, rendering it with Global Context"""
        self._refresh_override()
        if filename in self._cache:
            return self._cache[filename]

        base_dir = self.get('paths.base')
        path = os.path.join(base_dir, 'config', filename)

        if not os.path.exists(path):
            return {}

        with open(path, 'r', encoding='utf-8') as f:
            template_str = f.read()

        t = Template(template_str)
        rendered = t.render(self._global_config)
        data = yaml.safe_load(rendered)

        self._cache[filename] = data
        return data

    def get(self, key_path: str, default=None):
        """Dot-notation access: get('paths.logs', '/tmp')"""
        self._refresh_override()
        keys = key_path.split('.')
        val = self._global_config
        try:
            for k in keys:
                val = val[k]
            return val
        except (KeyError, TypeError, AttributeError):
            return default

# ═══════════════════════════════════════════════════════════
# 3. TRAP MANAGER (Graceful Exit)
# ═══════════════════════════════════════════════════════════
class TrapManager:
    def __init__(self):
        self._callbacks = []
        signal.signal(signal.SIGINT, self._handler)
        signal.signal(signal.SIGTERM, self._handler)

    def register(self, func):
        self._callbacks.append(func)

    def _handler(self, sig, frame):
        print(f"\n{Colors.YELLOW}Received Signal {sig}. Cleaning up...{Colors.ENDC}")
        for func in reversed(self._callbacks):
            try:
                func()
            except Exception as e:
                print(f"Cleanup error: {e}")
        
        # Trigger report generation on exit
        on_exit()
        sys.exit(0)

# ═══════════════════════════════════════════════════════════
# 4. GLOBAL EXIT HOOK (Reports Generation)
# ═══════════════════════════════════════════════════════════
def on_exit():
    """
    Глобальный хук завершения оркестратора.
    Безопасно порождает независимый (detached) процесс генерации отчета.
    """
    try:
        # Защита от рекурсии: запускаем только если мы - главный Оркестратор
        if os.environ.get("PMI_IS_ORCH") != "1":
            return
            
        session_id = os.environ.get("PMI_RUN_ID")
        if not session_id:
            return

        base_dir = SharedConfig.get('paths.base', '/opt/pmi')
        
        # 🟢 Жестко переключаемся на твой новый фасад
        report_engine_script = os.path.join(base_dir, 'lib', 'reporting', 'reporter.py')

        # Fallback для старых веток, если где-то еще не смержили
        if not os.path.exists(report_engine_script):
            report_engine_script = os.path.join(base_dir, 'lib', 'reporting', 'generate_run_summary.py')

        if not os.path.exists(report_engine_script):
            sys.stderr.write(f"⚠️ [Report Engine] FATAL: Entry point not found: {report_engine_script}\n")
            return

        # 🟢 СТРОГИЙ КОНТРАКТ: Передаем session_id как позиционный аргумент
        cmd = [
            sys.executable, 
            report_engine_script, 
            session_id
        ]
        
        # 🟢 АРХИТЕКТУРНЫЙ ФИКС: Убираем Black Hole.
        # Пишем stderr отвязанного процесса в лог сессии, чтобы видеть краши репортера
        log_dir = os.path.join(SharedConfig.get('paths.logs', '/opt/pmi/logs'), session_id)
        os.makedirs(log_dir, exist_ok=True)
        crash_log_path = os.path.join(log_dir, f"reporter_crash_{session_id}.log")

        # Запуск в режиме Fire-and-Forget
        with open(crash_log_path, 'a') as err_file:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL, # Обычный вывод глушим
                stderr=err_file,           # Ошибки пишем на диск
                start_new_session=True 
            )

    except Exception as e:
        sys.stderr.write(f"⚠️ [PMI Exit Hook] FATAL: Could not spawn report engine: {e}\n")

# 🟢 ГЛОБАЛЬНЫЙ ПРЕДОХРАНИТЕЛЬ ДЛЯ ВЕБ-РЕЖИМА
# Если загрузились под Веб-сервером, отключаем функцию input()
if os.environ.get("PMI_WEB_MODE") == "1":
    builtins.input = lambda prompt='': ''

# ═══════════════════════════════════════════════════════════
# INITIALIZATION (Order is Critical!)
# ═══════════════════════════════════════════════════════════

# 1. First: Config
SharedConfig = ConfigLoader()

# 2. Second: Logger
# IMPORTANT: We do NOT instantiate Logger here to avoid Circular Import.
# Modules must import 'Log' from 'pmi_logger.py' directly.
# Log = Logger()  <-- COMMENTED OUT INTENTIONALLY

# 3. Third: Trap Manager
SharedTrap = TrapManager()