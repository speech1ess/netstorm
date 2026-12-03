#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dynamic index generator for PMI test results (Compact Table Dashboard).
Scans /opt/pmi/results/, parses HTML reports for metrics, and generates index.html.
Includes Time-based (Monthly) and Hardware-based (DUT) index generation with Executive Summary.
"""

import os
import sys
import re
import json
from datetime import datetime
from collections import defaultdict

try:
    from shared import SharedConfig
    from pmi_logger import Log
except ImportError:
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        from shared import SharedConfig
        from pmi_logger import Log
    except ImportError:
        SharedConfig = None
        Log = None

def _log_info(msg):
    if Log: Log.info(f"INDEX: {msg}")
    else: print(f"INDEX: {msg}")

def _log_error(msg):
    if Log: Log.error(f"INDEX: {msg}")
    else: print(f"INDEX ERROR: {msg}")

# ─────────────────────────────────────────────────────────────
# EMBEDDED HTML TEMPLATES (Стиль: Компактные таблицы)
# ─────────────────────────────────────────────────────────────

BASE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>PMI Test Registry</title>
    <style>
        :root {{ --bg: #f4f6f9; --card-bg: #ffffff; --text: #2c3e50; --border: #e1e8ed; --primary: #3498db; --success: #2ecc71; --fail: #e74c3c; }}
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background: var(--bg); color: var(--text); padding: 20px; }}
        .header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 30px; background: var(--card-bg); padding: 20px 30px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.05); }}
        .header h1 {{ margin: 0; font-size: 24px; }}
        .stats {{ color: #7f8c8d; font-size: 14px; text-align: right; }}
        
        .nav-menu {{ background: var(--card-bg); padding: 15px 20px; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); margin-bottom: 30px; line-height: 1.8; font-size: 14px; border-left: 4px solid var(--primary); }}
        .nav-menu a {{ color: var(--primary); text-decoration: none; transition: color 0.2s; }}
        .nav-menu a:hover {{ color: #2980b9; text-decoration: underline; }}
        .nav-row {{ margin-bottom: 5px; }}
        .nav-row:last-child {{ margin-bottom: 0; }}
        .nav-label {{ color: #7f8c8d; font-weight: bold; width: 80px; display: inline-block; }}
        
        .day-group {{ margin-bottom: 30px; }}
        .day-header {{ font-size: 18px; font-weight: bold; margin-bottom: 15px; color: #34495e; border-bottom: 2px solid var(--primary); padding-bottom: 5px; display: inline-block; }}
        .weekday {{ color: #95a5a6; font-size: 14px; font-weight: normal; margin-left: 10px; }}
        
        table {{ width: 100%; border-collapse: collapse; background: var(--card-bg); border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,0.05); }}
        th, td {{ padding: 12px 15px; text-align: left; border-bottom: 1px solid var(--border); }}
        th {{ background: #f8f9fa; font-size: 12px; text-transform: uppercase; color: #7f8c8d; letter-spacing: 0.5px; }}
        tr:last-child td {{ border-bottom: none; }}
        tr:hover {{ background: #fdfefe; }}
        
        .col-id {{ width: 140px; font-family: monospace; font-size: 12px; color: #95a5a6; }}
        .col-dut {{ width: 200px; font-weight: 600; color: #2c3e50; }}
        .col-scenario {{ font-weight: 500; }}
        .col-sec {{ width: 80px; text-align: center; font-size: 12px; font-weight: bold; }}
        .col-result {{ font-weight: bold; color: #2c3e50; width: 120px; }}
        .col-status {{ width: 60px; text-align: center; font-size: 18px; }}
        .col-actions {{ width: 120px; text-align: right; }}
        
        /* Стили для сводной таблицы DUT */
        .summary-card {{ background: #fff; border-radius: 8px; padding: 20px; box-shadow: 0 4px 15px rgba(0,0,0,0.05); margin-bottom: 40px; border-top: 4px solid #8e44ad; }}
        .summary-title {{ font-size: 18px; font-weight: bold; color: #2c3e50; margin-bottom: 5px; }}
        .summary-subtitle {{ font-size: 13px; color: #7f8c8d; margin-bottom: 20px; }}
        .summary-table th {{ background: #f4ecf8; color: #8e44ad; font-weight: bold; }}
        .summary-table td.grp-mode {{ font-weight: bold; background: #faf9fc; color: #34495e; border-right: 1px solid var(--border); width: 200px; vertical-align: top; }}
        .summary-table a {{ color: var(--primary); text-decoration: none; font-family: monospace; font-weight: bold; }}
        .summary-table a:hover {{ text-decoration: underline; }}
        .summary-metric {{ font-weight: bold; color: #27ae60; font-size: 14px; }}
        
        .btn {{ display: inline-block; padding: 6px 12px; border-radius: 4px; text-decoration: none; font-size: 13px; font-weight: 500; transition: background 0.2s; }}
        .btn-report {{ background: var(--primary); color: white; }}
        .btn-report:hover {{ background: #2980b9; }}
        .btn-log {{ background: #95a5a6; color: white; margin-left: 5px; }}
        .btn-log:hover {{ background: #7f8c8d; }}
        
        .text-success {{ color: var(--success); }}
        .text-fail {{ color: var(--fail); }}
        .text-muted {{ color: #95a5a6; font-weight: normal; font-size: 13px; }}
        
        .badge-on {{ color: #e74c3c; }}
        .badge-off {{ color: #bdc3c7; }}
        .summary-card {{ background: #fff; border-radius: 8px; padding: 20px; box-shadow: 0 4px 15px rgba(0,0,0,0.05); margin-bottom: 40px; border-top: 4px solid #8e44ad; }}

        .summary-title {{ font-size: 18px; font-weight: bold; color: #2c3e50; margin-bottom: 5px; }}
        .summary-subtitle {{ font-size: 13px; color: #7f8c8d; margin-bottom: 15px; }}

        .mode-tabs {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 15px; border-bottom: 1px solid var(--border); padding-bottom: 10px; }}
        .mode-tab-btn {{ background: #f8f9fa; border: 1px solid var(--border); color: #2c3e50; padding: 7px 14px; border-radius: 6px; cursor: pointer; font-size: 13px; font-weight: 600; transition: all 0.15s; }}
        .mode-tab-btn:hover {{ background: #ebf5fb; border-color: var(--primary); }}
        .mode-tab-btn.active {{ background: #8e44ad; color: #fff; border-color: #8e44ad; }}

        .mode-panel {{ display: none; }}
        .mode-panel.active {{ display: block; }}

        .summary-table th {{ background: #f4ecf8; color: #8e44ad; font-weight: bold; }}
        .summary-table a {{ color: var(--primary); text-decoration: none; font-family: monospace; font-weight: bold; }}
        .summary-table a:hover {{ text-decoration: underline; }}
        .summary-metric {{ font-size: 14px; color: #2c3e50; }}

        .rep-ok td {{ background-color: #eafaf1; }}
        .rep-ok .summary-metric {{ font-weight: 800; color: #1e8449; }}
        .rep-warn td {{ background-color: #fef9e7; }}
        .rep-warn .summary-metric {{ font-weight: 700; color: #9a7d0a; }}
        .rep-single .summary-metric {{ font-weight: 600; color: #2c3e50; }}

        .rep-legend {{ margin-top: 12px; font-size: 12px; color: #7f8c8d; display: flex; gap: 18px; flex-wrap: wrap; }}
        .rep-swatch {{ display: inline-block; width: 12px; height: 12px; border-radius: 3px; vertical-align: middle; margin-right: 5px; border: 1px solid rgba(0,0,0,0.1); }}
    </style>
</head>
<body>
    <div class="header">
        <h1>PMI Test Registry</h1>
        <div class="stats">{total_runs} sessions recorded<br>Updated: {generated_ts}</div>
    </div>
    {body}
    <script>
        function switchModeTab(evt, panelId) {{
            const card = evt.currentTarget.closest('.summary-card');
            if (!card) return;
            card.querySelectorAll('.mode-tab-btn').forEach(btn => btn.classList.remove('active'));
            card.querySelectorAll('.mode-panel').forEach(panel => panel.classList.remove('active'));
            evt.currentTarget.classList.add('active');
            const target = card.querySelector('#' + panelId);
            if (target) target.classList.add('active');
        }}
    </script>
</body>
</html>
"""

DAY_GROUP_TEMPLATE = """
<div class="day-group">
    <div class="day-header">{day_label} <span class="weekday">{weekday}</span></div>
    <table>
        <thead>
            <tr>
                <th class="col-id">Session ID</th>
                <th class="col-dut">DUT</th>
                <th class="col-status">St</th>
                <th class="col-scenario">Scenario</th>
                <th class="col-sec">IPS/AV</th>
                <th class="col-result">Peak Load</th>
                <th class="col-actions">Actions</th>
            </tr>
        </thead>
        <tbody>
            {rows_html}
        </tbody>
    </table>
</div>
"""

TABLE_ROW_TEMPLATE = """
<tr>
    <td class="col-id">{dir_name}</td>
    <td class="col-dut">{dut_name}</td>
    <td class="col-status" title="{status_text}">{status_icon}</td>
    <td class="col-scenario">{scenario_name}</td>
    <td class="col-sec">{sec_badge}</td>
    <td class="col-result">{main_metric}</td>
    <td class="col-actions">{links_html}</td>
</tr>
"""

LINK_TEMPLATE = '<a href="{path}" class="btn {style}" target="_blank">{icon}</a>'

NAV_TEMPLATE = """
<div class="nav-menu">
    <div class="nav-row"><span class="nav-label">По дате:</span> {links_time}</div>
    <div class="nav-row"><span class="nav-label">По DUT:</span> {links_dut}</div>
</div>
"""

# ─────────────────────────────────────────────────────────────
# LOGIC & EXTRACTION
# ─────────────────────────────────────────────────────────────

def get_results_dir():
    if SharedConfig: return SharedConfig.get('paths.results', "/opt/pmi/results")
    return "/opt/pmi/results"

def parse_dir_datetime(dir_name):
    m = re.match(r'(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})', dir_name)
    if not m: return None
    year, month, day, hour, minute, second = map(int, m.groups())
    return datetime(year, month, day, hour, minute, second)

def normalize_dut_name(raw_name):
    """
    Строго валидирует и извлекает базовое имя оборудования и режимы.
    Очищает режимы от мусора, сортирует их и нормализует легаси-названия.
    Формат: "Модель (Версия_ПО) [Режим]"
    """
    if not raw_name:
        return None, None, None

    match = re.match(r'^(.+?)\s+\((.+?)\)\s+\[(.+?)\]$', raw_name.strip())
    if not match:
        return None, None, None
        
    model = match.group(1).strip()
    raw_modes = match.group(3).strip()
    
    # 1. Генерируем ключ для DUT
    group_key = model.lower().replace(' ', '_').replace('-', '_')
    
    # 2. Нормализация режимов (Tabs)
    # Заменяем легаси
    raw_modes = raw_modes.replace("L3 Inline Mode", "FW")
    # Вырезаем эмодзи и спецсимволы (оставляем только буквы, цифры, пробелы, запятые и дефисы)
    raw_modes = re.sub(r'[^\w\s,\-]', '', raw_modes)
    
    parts = set()
    for p in raw_modes.split(','):
        p = p.strip()
        if not p: 
            continue
            
        # Причесываем регистр для консистентности
        p_upper = p.upper()
        if p_upper == 'FW': parts.add('FW')
        elif p_upper == 'APPID': parts.add('AppID')
        elif p_upper == 'GEOIP': parts.add('GeoIP')
        elif p_upper == 'IPS': parts.add('IPS')
        else: parts.add(p) # Если попалось что-то нестандартное, оставляем как есть
        
    # Сортируем: FW всегда на первом месте (0), остальное по алфавиту (1)
    sorted_modes = sorted(list(parts), key=lambda x: (0 if x == 'FW' else 1, x))
    clean_modes = ", ".join(sorted_modes)
    
    return model, group_key, clean_modes

def parse_metric_value(metric_str):
    """
    Хелпер для извлечения числового значения из строки (например "1 200 000 CPS" -> 1200000.0)
    Нужно для сравнения максимумов в сводной таблице.
    """
    if not metric_str or metric_str == '-': return 0.0
    # Убираем все не-цифры и не-точки
    clean_str = re.sub(r'[^\d\.]', '', metric_str.replace(' ', ''))
    try:
        return float(clean_str)
    except:
        return 0.0

def extract_run_info(dir_path, dir_name, has_report):
    """Извлекаем данные из session_meta.json и парсим HTML-отчет"""
    info = {
        'scenario_name': 'Unknown Scenario',
        'scenario_code': 'UNKNOWN', # [SYN2_TCP_STEP]
        'main_metric': '-',
        'metric_val': 0.0,
        'status_icon': '⚪',
        'status_text': 'No Report',
        'dut_name': 'Unknown DUT',
        'sec_badge': '<span class="badge-off" title="No Security Profile">⭕ OFF</span>',
        'is_success': False
    }

    logs_dir = SharedConfig.get('paths.logs', "/opt/pmi/logs") if SharedConfig else "/opt/pmi/logs"
    meta_path = os.path.join(logs_dir, dir_name, 'session_meta.json')
    
    if os.path.exists(meta_path):
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
                if meta.get('dut_label'):
                    info['dut_name'] = meta['dut_label'].strip()
        except Exception as e:
            _log_error(f"Error reading session_meta.json in {dir_name}: {e}")

    report_path = os.path.join(dir_path, f"report_{dir_name}.html")
    if not has_report or not os.path.exists(report_path):
        return info

    try:
        with open(report_path, 'r', encoding='utf-8') as f:
            full_html = f.read()

        html = full_html.split('<pre class="log-view">')[0]

        scen_id = None
        scen_match = re.search(r'\[([A-Z0-9_]+)\]', html)
        if scen_match:
            scen_id = scen_match.group(1)
            info['scenario_code'] = f"[{scen_id}]"
            info['scenario_name'] = scen_id

        clean_name = None
        pipe_match = re.search(r'\|\s*([^<]+?)\s*<', html)
        if pipe_match:
            clean_name = pipe_match.group(1).replace('\n', '').strip()
        else:
            sub_match = re.search(r'class=["\']subtitle["\'][^>]*>\s*([^<]+)', html)
            if sub_match:
                clean_name = sub_match.group(1).replace('\n', '').strip()

        if clean_name and "Матрица" not in clean_name:
            if scen_id:
                info['scenario_name'] = f"{clean_name} <span class='text-muted'>[{scen_id}]</span>"
                info['scenario_clean'] = clean_name
            else:
                info['scenario_name'] = clean_name
                info['scenario_clean'] = clean_name

        if re.search(r'("inject_malware"\s*:\s*1|\'inject_malware\'\s*:\s*1)', html, re.IGNORECASE):
            info['sec_badge'] = '<span class="badge-on" title="Malware Validation Active">🛡️ ON</span>'

        if "✅ Pass" in html or "LIMIT FOUND" in html or "Validated Non-Drop Rate" in html or "Certificate of Stability" in html:
            info['status_icon'] = '🟢'
            info['status_text'] = 'Success / Limit Found'
            info['is_success'] = True
        elif "💀" in html or "Fail" in html or "Drops:" in html:
            info['status_icon'] = '🔴'
            info['status_text'] = 'Failed / Drops Detected'
        else:
            info['status_icon'] = '🟡'

        metric_match = re.search(r'>\s*([\d\.\s]+(?:Gbps|Mbps|M CC|K CC|CC|Mpps|Kpps|pps|M CPS|K CPS|CPS|H@[\d\.]+Gbps))\s*<', html, re.IGNORECASE)
        if metric_match:
            info['main_metric'] = metric_match.group(1).strip()
            # Для сортировки парсим цифру, кроме soak-тестов (там строка хитрее, берем 0)
            if 'H@' not in info['main_metric']:
                info['metric_val'] = parse_metric_value(info['main_metric'])
            
    except Exception as e:
        _log_error(f"Error parsing HTML {report_path}: {e}")

    return info

def get_test_runs():
    results_dir = get_results_dir()
    runs = []
    if not os.path.exists(results_dir): return []

    try:
        dirs = sorted([d for d in os.listdir(results_dir) if os.path.isdir(os.path.join(results_dir, d)) and re.match(r'\d{8}_\d{6}', d)], reverse=True)
    except: return []

    for dir_name in dirs:
        dir_path = os.path.join(results_dir, dir_name)
        dt = parse_dir_datetime(dir_name)
        
        links = []
        has_report = False
        report_file = f"report_{dir_name}.html"
        
        if os.path.exists(os.path.join(dir_path, report_file)):
            links.append({'name': 'Report', 'icon': '📊', 'path': f"{dir_name}/{report_file}", 'style': 'btn-report'})
            has_report = True
            
        if os.path.exists(os.path.join(dir_path, "pmi_session.log")):
            links.append({'name': 'Log', 'icon': '📄', 'path': f"{dir_name}/pmi_session.log", 'style': 'btn-log'})

        if links:
            meta = extract_run_info(dir_path, dir_name, has_report)
            
            disp_dut, key_dut, modes = normalize_dut_name(meta['dut_name'])
            
            runs.append({
                'dir_name': dir_name,
                'day_key': dt.strftime("%Y-%m-%d") if dt else "unknown",
                'day_label': dt.strftime("%d %b %Y") if dt else "Unknown Date",
                'weekday': dt.strftime("%A") if dt else "",
                'dut_display': disp_dut,
                'dut_key': key_dut,
                'dut_modes': modes,
                'links': links,
                'meta': meta
            })
            
    return runs

def get_nav_menu(sorted_months, month_counts, sorted_duts, dut_counts, dut_display_map, active_page_key):
    """Формирует HTML блока навигации."""
    links_time = []
    for m in sorted_months:
        filename = "index.html" if m == sorted_months[0] else f"archive_{m.replace('-', '_')}.html"
        label = f"{m} ({month_counts[m]})"
        style = "font-weight: bold;" if m == active_page_key else ""
        links_time.append(f'<a href="{filename}" style="{style} margin-right: 15px;">{label}</a>')
        
    links_dut = []
    if sorted_duts:
        for d_key in sorted_duts:
            filename = f"dut_{d_key}.html"
            label = f"{dut_display_map[d_key]} ({dut_counts[d_key]})"
            style = "font-weight: bold;" if d_key == active_page_key else ""
            links_dut.append(f'<a href="{filename}" style="{style} margin-right: 15px;">{label}</a>')
    else:
        links_dut.append('<span style="color: #bdc3c7;">Нет валидных данных оборудования</span>')

    return NAV_TEMPLATE.format(
        links_time=" | ".join(links_time),
        links_dut=" | ".join(links_dut)
    )

def generate_dut_summary(runs, dut_name):
    """
    Генерирует сводную таблицу (Executive Summary) для страницы DUT с вкладками по режимам
    и оценкой повторяемости (разброс между топ-2 успешными прогонами < 15%).
    """
    grouped = defaultdict(lambda: defaultdict(list))

    valid_runs = [r for r in runs if r['meta'].get('is_success') and r.get('dut_modes')]
    if not valid_runs:
        return ""

    for r in valid_runs:
        mode = r['dut_modes']
        scen_code = r['meta']['scenario_code']
        grouped[mode][scen_code].append(r)

    sorted_modes = sorted(grouped.keys(), key=len)

    tabs_html = ['<div class="mode-tabs">']
    panels_html = []

    for m_idx, mode in enumerate(sorted_modes):
        panel_id = f"mode-panel-{m_idx}"
        active_cls = " active" if m_idx == 0 else ""
        tabs_html.append(
            f'<button type="button" class="mode-tab-btn{active_cls}" '
            f'onclick="switchModeTab(event, \'{panel_id}\')">{mode}</button>'
        )

        rows_html = []
        tests_in_mode = grouped[mode]
        for scen in sorted(tests_in_mode.keys()):
            top_2 = sorted(
                tests_in_mode[scen],
                key=lambda x: x['meta'].get('metric_val', 0.0),
                reverse=True
            )[:2]

            # Определяем статус повторяемости по топ-2 прогонам
            row_cls = "rep-single"
            rep_badge = '<span style="color:#95a5a6; font-size:12px;">1 run</span>'

            if len(top_2) == 2:
                v1 = top_2[0]['meta'].get('metric_val', 0.0)
                v2 = top_2[1]['meta'].get('metric_val', 0.0)
                base_val = max(v1, v2)
                diff_ratio = (abs(v1 - v2) / base_val) if base_val > 0 else 0.0

                if diff_ratio < 0.15:
                    row_cls = "rep-ok"
                    rep_badge = f'<span style="color:#1e8449; font-size:12px; font-weight:600;">Δ {diff_ratio * 100:.1f}%</span>'
                else:
                    row_cls = "rep-warn"
                    rep_badge = f'<span style="color:#9a7d0a; font-size:12px; font-weight:600;">Δ {diff_ratio * 100:.1f}%</span>'

            scen_clean = top_2[0]['meta'].get('scenario_clean', '')
            scen_rowspan = len(top_2)

            for run_idx, run in enumerate(top_2):
                report_link = f"{run['dir_name']}/report_{run['dir_name']}.html"
                scen_cell = (
                    f'<td rowspan="{scen_rowspan}"><b>{scen}</b> {scen_clean}</td>'
                    if run_idx == 0 else ""
                )
                repeat_cell = (
                    f'<td rowspan="{scen_rowspan}" style="text-align:center;">{rep_badge}</td>'
                    if run_idx == 0 else ""
                )

                rows_html.append(f"""
                    <tr class="{row_cls}">
                        {scen_cell}
                        <td><a href="{report_link}" target="_blank">{run['dir_name']}</a></td>
                        <td class="summary-metric">{run['meta']['main_metric']}</td>
                        {repeat_cell}
                    </tr>
                """)

        panels_html.append(f"""
            <div id="{panel_id}" class="mode-panel{active_cls}">
                <table class="summary-table">
                    <thead>
                        <tr>
                            <th>Тип теста</th>
                            <th style="width: 150px;">Session ID</th>
                            <th style="width: 160px;">Результат (Пик)</th>
                            <th style="width: 110px; text-align:center;">Повтор</th>
                        </tr>
                    </thead>
                    <tbody>
                        {"".join(rows_html)}
                    </tbody>
                </table>
            </div>
        """)

    tabs_html.append("</div>")

    return f"""
    <div class="summary-card">
        <div class="summary-title">Performance Executive Summary</div>
        <div class="summary-subtitle">
            Предельные показатели по успешным прогонам (PASS) для <b>{dut_name}</b>.
            Для каждого сценария берутся топ-2 результата.
        </div>
        {"".join(tabs_html)}
        {"".join(panels_html)}
        <div class="rep-legend">
            <span><i class="rep-swatch" style="background:#eafaf1;"></i>2 прогона, расхождение &lt; 15% (зачтено)</span>
            <span><i class="rep-swatch" style="background:#fef9e7;"></i>2 прогона, расхождение &ge; 15% (разброс)</span>
            <span><i class="rep-swatch" style="background:#ffffff;"></i>1 прогон (без повтора)</span>
        </div>
    </div>
    """

def generate_page_html(runs, nav_menu, is_dut_page=False, dut_name=""):
    """Сборка HTML-страницы. Если is_dut_page=True, добавляет сводную таблицу наверх."""
    body = nav_menu
    
    if is_dut_page and runs:
        body += generate_dut_summary(runs, dut_name)
    
    by_day = defaultdict(list)
    for r in runs: 
        by_day[r['day_key']].append(r)
        
    sorted_days = sorted(by_day.keys(), reverse=True)
    
    for day in sorted_days:
        day_runs = by_day[day]
        first = day_runs[0]
        rows_html = "".join([TABLE_ROW_TEMPLATE.format(
            dir_name=r['dir_name'],
            dut_name=r['meta']['dut_name'],
            status_icon=r['meta']['status_icon'],
            status_text=r['meta']['status_text'],
            scenario_name=r['meta']['scenario_name'],
            sec_badge=r['meta']['sec_badge'],
            main_metric=r['meta']['main_metric'],
            links_html="".join([LINK_TEMPLATE.format(**lnk) for lnk in r['links']])
        ) for r in day_runs])
        
        body += DAY_GROUP_TEMPLATE.format(
            day_label=first['day_label'],
            weekday=first['weekday'],
            rows_html=rows_html
        )
    
    return BASE_TEMPLATE.format(total_runs=len(runs), body=body, generated_ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

def run_generator():
    runs = get_test_runs()
    if not runs: return
    
    by_month = defaultdict(list)
    by_dut = defaultdict(list)
    dut_display_map = {} 
    
    for r in runs:
        month = r['day_key'][:7]
        by_month[month].append(r)
        
        if r['dut_key']:
            by_dut[r['dut_key']].append(r)
            if r['dut_key'] not in dut_display_map:
                dut_display_map[r['dut_key']] = r['dut_display']
                
    sorted_months = sorted(by_month.keys(), reverse=True)
    month_counts = {m: len(by_month[m]) for m in sorted_months}
    
    sorted_duts = sorted(by_dut.keys(), key=lambda k: dut_display_map[k].lower())
    dut_counts = {d: len(by_dut[d]) for d in sorted_duts}
    
    results_dir = get_results_dir()
    
    # 1. Генерация по месяцам (Time-based, без Executive Summary)
    for i, month in enumerate(sorted_months):
        filename = 'index.html' if i == 0 else f'archive_{month.replace("-", "_")}.html'
        out_path = os.path.join(results_dir, filename)
        nav_menu = get_nav_menu(sorted_months, month_counts, sorted_duts, dut_counts, dut_display_map, active_page_key=month)
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(generate_page_html(by_month[month], nav_menu, is_dut_page=False))
        _log_info(f"Generated Time Archive: {out_path}")

    # 2. Генерация по DUT (Hardware-based, с Executive Summary)
    for dut_key in sorted_duts:
        filename = f"dut_{dut_key}.html"
        out_path = os.path.join(results_dir, filename)
        nav_menu = get_nav_menu(sorted_months, month_counts, sorted_duts, dut_counts, dut_display_map, active_page_key=dut_key)
        
        dut_pretty_name = dut_display_map[dut_key]
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(generate_page_html(by_dut[dut_key], nav_menu, is_dut_page=True, dut_name=dut_pretty_name))
        _log_info(f"Generated DUT Archive: {out_path}")

if __name__ == '__main__':
    if '--generate' in sys.argv:
        run_generator()
    else:
        # Для отладки: выводим только текущий месяц
        runs = get_test_runs()
        if runs:
            latest_month = sorted(list(set([r['day_key'][:7] for r in runs])), reverse=True)[0]
            print(f"Debug: Would generate {latest_month} archive and DUT pages.")