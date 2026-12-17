import importlib
import logging
import re
import os
import yaml
from pydantic import BaseModel
from fastapi import APIRouter, Request

from shared import SharedConfig
from menu_builder import MenuBuilder
import scenario_loader
from tools import profile_explorer
from tools.target_manager import (
    NGINX_ENABLED, CONF_BACKEND, CONF_STATIC, 
    switch_nginx, start_workers, stop_workers
)

router = APIRouter(prefix="/api", tags=["Config & Menu"])
logger = logging.getLogger("pmi_web")

def strip_ansi(text):
    return re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])').sub('', text)

def get_menu_nodes(items):
    """Твой оригинальный парсер меню (с фильтром для веба)"""
    nodes = []
    for item in items:
        if not isinstance(item, dict): continue
        
        # 🟢 ФИЛЬТР ДЛЯ ВЕБ
        if item.get('ui_target') == 'tui_only':
            continue
            
        label = strip_ansi(item.get('label', ''))
        
        if any(word == label.lower().strip() or label.lower().strip().startswith(word + ' ') for word in ['back', 'exit']): 
            continue

        item_type = item.get('type')

        if item_type == 'submenu' and 'items' in item:
            if children := get_menu_nodes(item['items']):
                nodes.append({"type": "folder", "label": label, "children": children})
                
        elif item_type == 'generator':
            func_name = item.get('function')
            if func_name == 'get_program_selector_menu': continue
            try:
                mod = importlib.import_module(item.get('module'))
                if children := get_menu_nodes(getattr(mod, func_name)() ):
                    nodes.append({"type": "folder", "label": label, "children": children})
            except Exception as e:
                logger.error(f"Generator error: {e}")
                
        elif item_type in ['python', 'command', 'exit']:
            # 🟢 ЧИСТАЯ ТАМОЖНЯ: добавили 'is_series' в белый список
            clean_keys = ['type', 'cmd', 'module', 'function', 'args', 'tool', 'confirm_msg', 'is_series', 'custom_schema']
            clean_item = {k: v for k, v in item.items() if k in clean_keys}
            clean_item['label'] = label
            
            if clean_item.get('module') == 'scenario_runner':
                clean_item['is_attack'] = True
                clean_item['scen_id'] = clean_item.get('args', ['Unknown'])[0] if clean_item.get('args') else 'Unknown'
                clean_item['preset'] = clean_item['args'][1] if len(clean_item.get('args', [])) > 1 else 'default'
            else:
                clean_item['is_attack'] = False
                
            nodes.append(clean_item)

    return nodes

def _read_sw_iep_calibration() -> dict:
    res = {"sw_iep_calibration": None, "sw_iep_vlan500_vrf": None, "sw_iep_state_at": None}
    try:
        import json
        state_path = "/var/lib/netstorm-netops/state.json"
        if os.path.exists(state_path):
            with open(state_path, "r", encoding="utf-8") as f:
                m = json.load(f).get("meta", {})
            res["sw_iep_calibration"] = m.get("sw_iep_calibration")
            res["sw_iep_vlan500_vrf"] = m.get("sw_iep_vlan500_vrf")
            res["sw_iep_state_at"] = m.get("generated_at")
    except Exception:
        pass
    return res

def _extract_pmi_meta(filename: str) -> dict:
    meta = {"description": "", "dut_label": "", "dut_name": "", "dut_modes": [], **_read_sw_iep_calibration()}
    if not filename:
        return meta
    cfg_dir = SharedConfig.get('paths.config', '/opt/pmi/config')
    path = os.path.join(cfg_dir, os.path.basename(filename))
    if not os.path.exists(path):
        return meta
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
        prog = data.get('program') or {}
        meta["description"] = str(prog.get('description') or '').strip()

        raw_dut = prog.get('dut')
        dut_label = ""
        if isinstance(raw_dut, list) and raw_dut:
            first = raw_dut[0]
            if isinstance(first, dict):
                dut_label = str(first.get('label') or first.get('name') or '').strip()
            else:
                dut_label = str(first or '').strip()
        elif isinstance(raw_dut, dict):
            name_parts = [
                str(raw_dut.get('name') or raw_dut.get('model') or '').strip(),
                str(raw_dut.get('version') or raw_dut.get('fw_version') or '').strip(),
            ]
            name_parts = [p for p in name_parts if p]
            base_name = f"{name_parts[0]} (v.{name_parts[1]})" if len(name_parts) == 2 else (name_parts[0] if name_parts else "")
            raw_modes = raw_dut.get('modes') or raw_dut.get('features') or raw_dut.get('active_modes') or []
            if isinstance(raw_modes, str):
                modes_list = [m.strip() for m in raw_modes.split(',') if m.strip()]
            elif isinstance(raw_modes, list):
                modes_list = [str(m).strip() for m in raw_modes if str(m).strip()]
            else:
                modes_list = []
            dut_label = str(raw_dut.get('label') or raw_dut.get('name') or '').strip()
        elif isinstance(raw_dut, str):
            dut_label = raw_dut.strip()

        meta["dut_label"] = dut_label
        if dut_label:
            m = re.match(r'^(.*?)\s*\[([^\]]+)\]\s*$', dut_label)
            if m:
                meta["dut_name"] = m.group(1).strip()
                meta["dut_modes"] = [x.strip() for x in m.group(2).split(',') if x.strip()]
            else:
                meta["dut_name"] = dut_label
    except Exception:
        pass
    return meta

@router.get("/configs")
async def get_configs():
    menu_items = scenario_loader.get_program_selector_menu()
    active = scenario_loader._get_active_config()
    available = [item['args'][0] for item in menu_items if item.get('function') == 'set_active_program']
    return {
        "active_config": active,
        "available_configs": available,
        "program_meta": _extract_pmi_meta(active),
    }

@router.post("/configs/active")
async def set_active_config(request: Request):
    data = await request.json()
    new_config = data.get('filename')
    if new_config:
        scenario_loader.set_active_program(new_config)
        return {
            "status": "ok",
            "active_config": new_config,
            "program_meta": _extract_pmi_meta(new_config),
        }
    return {"error": "Filename required"}, 400

@router.get("/menu")
async def api_menu():
    fresh_menu_builder = MenuBuilder() 
    return get_menu_nodes(fresh_menu_builder.menu_conf.get('items', []))

@router.get("/profiles")
async def get_profiles_menu():
    """Отдает только дерево профилей для новой вкладки"""
    raw_items = profile_explorer.get_explorer_menu()
    # Пропускаем их через наш парсер, чтобы фронт получил знакомый JSON
    return get_menu_nodes(raw_items)

# ==========================================================
# 🎯 TARGET MANAGER (Переключение режима NGINX)
# ==========================================================
class ModePayload(BaseModel):
    mode: str

@router.get("/target/mode")
async def get_target_mode():
    if os.path.exists(NGINX_ENABLED):
        real_path = os.path.realpath(NGINX_ENABLED)
        if CONF_BACKEND in real_path:
            return {"mode": "backend"}
        if CONF_STATIC in real_path:
            return {"mode": "static"}
    return {"mode": "unknown"}

@router.post("/target/mode")
async def set_target_mode(payload: ModePayload):
    if payload.mode == "backend":
        if switch_nginx(CONF_BACKEND):
            start_workers()
            return {"status": "success", "mode": "backend"}
    elif payload.mode == "static":
        stop_workers()
        if switch_nginx(CONF_STATIC):
            return {"status": "success", "mode": "static"}
    return {"error": "Failed to switch NGINX mode"}, 500

# ==========================================================
# 📄 CONFIG VIEWER (Динамическое чтение файлов)
# ==========================================================
import glob

def _get_allowed_configs():
    """Собирает динамический словарь разрешенных конфигов"""
    allowed_files = {
        "global.yaml": "/opt/pmi/config/global.yaml",
        "trex_cfg.yaml": "/etc/trex_cfg_2.yaml",
        ".env": "/opt/pmi/.env"
    }
    
    # 🟢 Динамически ищем все тестовые программы в папке config
    config_dir = "/opt/pmi/config"
    if os.path.exists(config_dir):
        for file in os.listdir(config_dir):
            if file.endswith(".yaml") and file.startswith("test_program"):
                allowed_files[file] = os.path.join(config_dir, file)
                
    return allowed_files

@router.get("/configs/list")
async def get_config_list():
    """Отдает фронтенду структуру для выпадающего списка"""
    allowed = _get_allowed_configs()
    
    programs = []
    system = []
    
    for filename, path in allowed.items():
        item = {"id": filename, "path": path}
        if filename.startswith("test_program"):
            programs.append(item)
        else:
            system.append(item)
            
    # Сортируем программы по алфавиту
    programs.sort(key=lambda x: x["id"])
    
    return {"programs": programs, "system": system}

@router.get("/configs/content")
async def get_config_content(filename: str):
    """Безопасный роут для чтения только разрешенных конфигов"""
    allowed_files = _get_allowed_configs()
    
    file_path = allowed_files.get(filename)
    if not file_path:
        return {"content": f"# ОШИБКА: Доступ к файлу '{filename}' запрещен или файл не зарегистрирован."}
        
    if not os.path.exists(file_path):
        return {"content": f"# Файл '{file_path}' не найден на диске."}
        
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return {"content": f.read()}
    except Exception as e:
        return {"content": f"# Ошибка чтения файла: {e}"}