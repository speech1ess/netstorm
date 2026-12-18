#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import json
import re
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
from reporting.strategies.calibration_strategy import CalibrationReportStrategy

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



def is_calibration_session(session_id: str, forced_calibration=None) -> bool:
    """
    Определяет, является ли сессия калибровочным прогоном стенда.
    Приоритет: CLI (--calibration / --no-calibration) -> session_meta.json (calibration / dut_label).
    """
    if forced_calibration is not None:
        return bool(forced_calibration)

    logs_root = Path(SharedConfig.get('paths.logs', '/opt/pmi/logs'))
    results_root = Path(SharedConfig.get('paths.results', '/opt/pmi/results'))
    for base_dir in (logs_root, results_root):
        meta_file = base_dir / session_id / "session_meta.json"
        if meta_file.exists():
            try:
                meta = json.loads(meta_file.read_text(encoding='utf-8'))
                if meta.get('calibration') is True:
                    return True
                dut_label = str(meta.get('dut_label') or '').strip().lower()
                if dut_label.startswith('--=calibration run=--'):
                    return True
            except Exception as e:
                Log.warning(f"[Reporter] Не удалось прочитать calibration-флаг из {meta_file}: {e}")
    return False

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


def parse_session_ids(cli_args, env_val=""):
    raw_items = list(cli_args or [])
    if not raw_items and env_val:
        raw_items = [env_val]
    result, seen = [], set()
    for item in raw_items:
        for token in re.split(r'[\s,;]+', item.strip()):
            if token and token not in seen:
                seen.add(token)
                result.append(token)
    return result


def process_session(session_id: str, forced_type: str = None, skip_index: bool = False, forced_calibration=None) -> bool:
    Log.info(f"[Reporter] Инициализация генератора отчетов для сессии: {session_id}")

    # Приоритет выбора стратегии: CLI --type -> session_meta.json -> .active_pmi
    if forced_type:
        test_type = normalize_dut_type(forced_type)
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
        strategy = StrategyClass(session_id, config={'skip_index': skip_index})
        if is_calibration_session(session_id, forced_calibration=forced_calibration):
            Log.info(f"[Reporter] Активирована обёртка CalibrationReportStrategy поверх {StrategyClass.__name__}")
            strategy = CalibrationReportStrategy(strategy)
        strategy.run_pipeline()
        return True
    except Exception as e:
        Log.error(f"[Reporter] Фатальный сбой пайплайна для {session_id}: {e}")
        traceback.print_exc()
        return False


def main():
    parser = argparse.ArgumentParser(description="PMI Report Generator (Data-Driven Pipeline)")
    parser.add_argument(
        "session_ids",
        nargs="*",
        help="ID сессии или список ID через пробел/запятую (например: id1,id2 id3)"
    )
    parser.add_argument("-t", "--type", type=str, help="Принудительно задать тип отчета (antiddos, ddos, ngfw)")
    cal_group = parser.add_mutually_exclusive_group()
    cal_group.add_argument("--calibration", dest="calibration", action="store_true", default=None, help="Принудительно отрендерить как Calibration Report")
    cal_group.add_argument("--no-calibration", dest="calibration", action="store_false", help="Принудительно отключить Calibration Report")
    args = parser.parse_args()

    session_ids = parse_session_ids(args.session_ids, os.environ.get("PMI_RUN_ID", ""))
    if not session_ids:
        parser.print_help()
        Log.error("Error: Обязательный параметр session_id не передан.")
        sys.exit(1)

    total = len(session_ids)
    failed = []
    for idx, sid in enumerate(session_ids, start=1):
        if total > 1:
            Log.info(f"[Reporter] === [{idx}/{total}] Сессия: {sid} ===")
        if not process_session(sid, args.type, skip_index=(total > 1), forced_calibration=args.calibration):
            failed.append(sid)

    if total > 1:
        Log.info(f"[Reporter] Пакетная генерация завершена: OK={total - len(failed)}, FAILED={len(failed)}")
        if len(failed) < total:
            from reporting.generate_index import run_generator
            run_generator()
        if failed:
            Log.error(f"[Reporter] Упавшие сессии: {', '.join(failed)}")

    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()