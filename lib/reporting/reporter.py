#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import json
import argparse
import traceback
from pathlib import Path

# Добавляем корень проекта в sys.path (Tech Debt: перевести на пакетную структуру)
pmi_lib = Path(__file__).resolve().parent.parent
if str(pmi_lib) not in sys.path:
    sys.path.insert(0, str(pmi_lib))

from shared import SharedConfig
from pmi_logger import Log
from reporting.strategies.ddos_strategy import DDoSReportStrategy
from reporting.strategies.ngfw_strategy import NGFWReportStrategy

# Реестр стратегий (Фабрика)
STRATEGIES = {
    'antiddos': DDoSReportStrategy,
    'ddos': DDoSReportStrategy,
    'ngfw': NGFWReportStrategy,
    'default': DDoSReportStrategy  # Фолбэк на старую логику
}


def normalize_dut_type(raw_type: str) -> str:
    """Нормализует строки вида 'Anti-DDoS', 'anti_ddos', 'DDOS', 'NGFW'."""
    if not raw_type:
        return ""
    return str(raw_type).strip().lower().replace('-', '').replace('_', '').replace(' ', '')


def load_type_from_session_meta(session_id: str) -> str:
    """
    Пытается прочитать тип DUT из session_meta.json самой сессии (logs/ или results/).
    Поддерживает оба ключа: 'dut_type' (новые запуски) и 'type' (восстановленные necromancer).
    """
    logs_root = Path(SharedConfig.get('paths.logs', '/opt/pmi/logs'))
    results_root = Path(SharedConfig.get('paths.results', '/opt/pmi/results'))

    for base_dir in (logs_root, results_root):
        meta_file = base_dir / session_id / "session_meta.json"
        if meta_file.exists():
            try:
                meta = json.loads(meta_file.read_text(encoding='utf-8'))
                raw_type = meta.get('dut_type') or meta.get('type') or ""
                norm = normalize_dut_type(raw_type)
                if norm and norm != 'unknown':
                    Log.info(f"[Reporter] Тип DUT взят из {meta_file}: '{raw_type}' -> '{norm}'")
                    return norm
            except Exception as e:
                Log.warning(f"[Reporter] Не удалось прочитать {meta_file}: {e}")
    return ""


def load_session_config() -> str:
    """
    Фоллбэк: определяет тип тестируемого устройства (DUT) из текущего активного конфига.
    """
    config_dir = Path(SharedConfig.get('paths.config', '/opt/pmi/config'))
    state_file = config_dir / ".active_pmi"
    active_conf_name = "test_program.yaml"

    if state_file.exists():
        try:
            active_conf_name = state_file.read_text(encoding='utf-8').strip() or active_conf_name
        except IOError as e:
            Log.warning(f"[Reporter] Не удалось прочитать {state_file.name}: {e}")

    try:
        active_conf = SharedConfig.load_yaml(active_conf_name)
        if not active_conf:
            return 'default'

        raw_test_type = active_conf.get('program', {}).get('dut', {}).get('type', 'default')
        return normalize_dut_type(raw_test_type) or 'default'

    except Exception as e:
        Log.error(f"[Reporter] Ошибка загрузки конфигурации {active_conf_name}: {e}")
        return 'default'


def main():
    parser = argparse.ArgumentParser(description="PMI Report Generator (Data-Driven Pipeline)")
    parser.add_argument("session_id", nargs="?", help="ID сессии (имя папки в logs/)")
    parser.add_argument("-t", "--type", type=str, help="Принудительно задать тип отчета (antiddos, ddos, ngfw)")
    args = parser.parse_args()

    session_id = args.session_id or os.environ.get("PMI_RUN_ID")
    if not session_id:
        parser.print_help()
        Log.error("Error: Обязательный параметр session_id не передан.")
        sys.exit(1)

    Log.info(f"[Reporter] Инициализация генератора отчетов для сессии: {session_id}")

    # Приоритет выбора стратегии: CLI --type -> session_meta.json -> .active_pmi
    if args.type:
        test_type = normalize_dut_type(args.type)
        Log.info(f"[Reporter] Тип отчета ПЕРЕОПРЕДЕЛЕН через CLI: '{test_type}'")
    else:
        test_type = load_type_from_session_meta(session_id) or load_session_config()

    StrategyClass = STRATEGIES.get(test_type)
    if not StrategyClass:
        Log.warning(f"[Reporter] Неизвестный тип DUT '{test_type}'. Используем fallback: default")
        StrategyClass = STRATEGIES['default']
    else:
        Log.info(f"[Reporter] Выбрана стратегия '{test_type}': {StrategyClass.__name__}")

    try:
        strategy = StrategyClass(session_id, config={})
        strategy.run_pipeline()
    except Exception as e:
        Log.error(f"[Reporter] Фатальный сбой пайплайна: {e}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()