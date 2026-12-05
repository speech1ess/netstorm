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
    <title>NetStorm Load Testing Analytics</title>
    <style>
        :root {{ --bg: #f4f6f9; --card-bg: #ffffff; --text: #2c3e50; --border: #e1e8ed; --primary: #3498db; --success: #2ecc71; --fail: #e74c3c; }}
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background: var(--bg); color: var(--text); padding: 20px; }}
        
        /* СВЕТЛАЯ ШАПКА */
        .ns-header {{ background: var(--card-bg); color: var(--text); padding: 25px 30px; border-radius: 8px; margin-bottom: 30px; box-shadow: 0 2px 8px rgba(0,0,0,0.04); border: 1px solid var(--border); border-top: 4px solid var(--primary); }}
        .ns-title {{ margin: 0 0 8px 0; font-size: 24px; font-weight: 700; color: #2c3e50; }}
        .ns-subtitle {{ font-size: 13px; color: #7f8c8d; margin-bottom: 25px; }}
        
        /* GRID ДЛЯ 6 ПЛАШЕК */
        .ns-stats-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 15px; margin-bottom: 10px; }}
        .ns-stat-box {{ background: #f8f9fa; padding: 15px 20px; border-radius: 8px; border: 1px solid #e1e8ed; transition: transform 0.2s; }}
        .ns-stat-box:hover {{ transform: translateY(-2px); box-shadow: 0 4px 6px rgba(0,0,0,0.05); }}
        .ns-stat-val {{ font-size: 26px; font-weight: 800; margin-bottom: 4px; color: #2c3e50; }}
        .ns-stat-lbl {{ font-size: 11px; color: #7f8c8d; text-transform: uppercase; letter-spacing: 0.5px; font-weight: 700; line-height: 1.2; }}

        /* НАВИГАЦИЯ */
        .nav-menu {{ background: var(--card-bg); padding: 20px; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); margin-bottom: 30px; border-left: 4px solid var(--primary); }}
        .nav-row {{ margin-bottom: 12px; display: flex; align-items: center; flex-wrap: wrap; }}
        .nav-row:last-child {{ margin-bottom: 0; }}
        .nav-label {{ color: #7f8c8d; font-weight: bold; width: 80px; font-size: 14px; margin-right: 10px; }}
        
        /* ЧИПЫ */
        .ns-chip {{ position: relative; display: inline-flex; align-items: center; padding: 6px 12px; background: #f8f9fa; border: 1px solid #e2e8f0; border-radius: 20px; margin: 4px 6px 4px 0; font-size: 13px; color: #475569; text-decoration: none; overflow: hidden; transition: all 0.2s; z-index: 1; }}
        .ns-chip:hover {{ box-shadow: 0 2px 4px rgba(0,0,0,0.08); transform: translateY(-1px); }}
        .ns-chip-bg {{ position: absolute; left: 0; top: 0; bottom: 0; background: rgba(52, 152, 219, 0.15); z-index: -1; }}
        .ns-chip-count {{ background: rgba(0,0,0,0.06); padding: 2px 6px; border-radius: 10px; font-size: 11px; margin-left: 8px; font-weight: 700; }}

        /* ОСТАЛЬНЫЕ СТИЛИ */
        .day-group {{ margin-bottom: 30px; }}
        .day-header {{ font-size: 18px; font-weight: bold; margin-bottom: 15px; color: #34495e; border-bottom: 2px solid var(--primary); padding-bottom: 5px; display: inline-block; }}
        .weekday {{ color: #95a5a6; font-size: 14px; font-weight: normal; margin-left: 10px; }}
        table {{ width: 100%; border-collapse: collapse; background: var(--card-bg); border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,0.05); margin-bottom: 20px; }}
        th, td {{ padding: 12px 15px; text-align: left; border-bottom: 1px solid var(--border); font-size: 14px; }}
        th {{ background: #f8f9fa; font-size: 12px; text-transform: uppercase; color: #7f8c8d; letter-spacing: 0.5px; font-weight: 600; }}
        tr:last-child td {{ border-bottom: none; }}
        tr:hover {{ background: #fdfefe; }}
        
        .col-id {{ width: 140px; font-family: monospace; font-size: 12px; color: #95a5a6; }}
        .col-dut {{ width: 200px; font-weight: 600; color: #2c3e50; }}
        .col-scenario {{ font-weight: 500; }}
        .col-sec {{ width: 80px; text-align: center; font-size: 12px; font-weight: bold; }}
        .col-result {{ font-weight: bold; color: #2c3e50; width: 120px; }}
        .col-status {{ width: 40px; text-align: center; font-size: 18px; }}
        .col-actions {{ width: 120px; text-align: right; }}
        
        .btn {{ display: inline-block; padding: 6px 12px; border-radius: 4px; text-decoration: none; font-size: 13px; font-weight: 500; transition: background 0.2s; }}
        .btn-report {{ background: var(--primary); color: white; }}
        .btn-report:hover {{ background: #2980b9; }}
        .btn-log {{ background: #95a5a6; color: white; margin-left: 5px; }}
        .btn-log:hover {{ background: #7f8c8d; }}
        
        .badge-on {{ color: #e74c3c; }}
        .badge-off {{ color: #bdc3c7; }}
        
        /* EXECUTIVE CARD */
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

        /* КАТЕГОРИИ (АККОРДЕОН) */
        .ns-category-details {{ margin-bottom: 15px; background: #fff; border: 1px solid var(--border); border-radius: 6px; overflow: hidden; box-shadow: 0 1px 2px rgba(0,0,0,0.02); }}
        .ns-category-summary {{ padding: 12px 15px; background: #f8f9fa; font-weight: 700; color: #2c3e50; cursor: pointer; list-style: none; display: flex; align-items: center; font-size: 13px; text-transform: uppercase; letter-spacing: 0.5px; transition: background 0.2s; }}
        .ns-category-summary:hover {{ background: #f1f3f5; }}
        .ns-category-summary::-webkit-details-marker {{ display: none; }}
        .ns-category-summary::before {{ content: '▶'; display: inline-block; margin-right: 10px; font-size: 10px; color: #7f8c8d; transition: transform 0.2s; }}
        .ns-category-details[open] .ns-category-summary::before {{ transform: rotate(90deg); }}
        .ns-category-details .summary-table {{ margin-bottom: 0; border-top: 1px solid var(--border); border-radius: 0; box-shadow: none; }}
        .ns-category-details[open] .ns-category-summary {{ border-bottom: 1px solid var(--border); }}

        /* GLOBAL DASHBOARD (CSS BARS) */
        .global-dash {{ border-top: 4px solid #1abc9c; padding-bottom: 30px; }}
        .dash-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 40px; margin-top: 15px; }}
        @media (max-width: 900px) {{ .dash-grid {{ grid-template-columns: 1fr; }} }}
        .dash-col-title {{ font-size: 15px; font-weight: 700; color: #34495e; text-align: center; margin-bottom: 20px; text-transform: uppercase; letter-spacing: 1px; }}
        
        .bar-chart {{ display: flex; align-items: flex-end; justify-content: center; gap: 35px; height: 200px; padding-bottom: 50px; position: relative; border-bottom: 2px solid #e1e8ed; }}
        .bar-group {{ display: flex; flex-direction: column; align-items: center; justify-content: flex-end; width: 50px; height: 100%; position: relative; }}
        .bar {{ width: 100%; border-radius: 4px 4px 0 0; background: linear-gradient(to top, #3498db, #2980b9); position: relative; transition: height 0.5s ease-out; min-height: 2px; }}
        .bar-val {{ position: absolute; top: -25px; left: 50%; transform: translateX(-50%); font-size: 13px; font-weight: 800; color: #2c3e50; white-space: nowrap; }}
        .bar-lbl {{ position: absolute; bottom: -45px; left: 50%; transform: translateX(-50%); font-size: 11px; font-weight: 700; color: #7f8c8d; text-align: center; width: 85px; line-height: 1.2; word-wrap: break-word; }}

    </style>
</head>
<body>
    <div class="ns-header">
        <h1 class="ns-title">NetStorm NGFW Load Testing Reports</h1>
        <div class="ns-subtitle">Generated: {generated_ts} | Target: L4-L7 Hardware Capacity Limits</div>
        
        <div class="ns-stats-grid">
            <div class="ns-stat-box" style="border-left-color: #3b82f6;">
                <div class="ns-stat-val">{total_runs}</div>
                <div class="ns-stat-lbl">Total Tests</div>
            </div>
            <div class="ns-stat-box" style="border-left-color: #8b5cf6;">
                <div class="ns-stat-val">{total_duration_fmt}</div>
                <div class="ns-stat-lbl">Total Execution Time</div>
            </div>
            <div class="ns-stat-box" style="border-left-color: #10b981;">
                <div class="ns-stat-val">{total_months}</div>
                <div class="ns-stat-lbl">Months Active</div>
            </div>
            <div class="ns-stat-box" style="border-left-color: #f59e0b;">
                <div class="ns-stat-val">{total_duts}</div>
                <div class="ns-stat-lbl">DUT Models</div>
            </div>
            <div class="ns-stat-box" style="border-left-color: #ec4899;">
                <div class="ns-stat-val">{total_vendors}</div>
                <div class="ns-stat-lbl">Vendors</div>
            </div>
            <div class="ns-stat-box" style="border-left-color: #06b6d4;">
                <div class="ns-stat-val">{max_dut_tests}</div>
                <div class="ns-stat-lbl">Max ({max_dut_name})</div>
            </div>
        </div>
    </div>
    
    {global_dashboard}
    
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
                <th class="col-result">Validated Result</th>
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
    if not raw_name: return None, None, None
    if 'Calibration run' in raw_name: return '--=Calibration run=--', 'calibration', 'Direct Link'
    match = re.match(r'^(.+?)\s+\((.+?)\)\s+\[(.+?)\]$', raw_name.strip())
    if not match: return None, None, None
    model = match.group(1).strip()
    raw_modes = match.group(3).strip()
    group_key = model.lower().replace(' ', '_').replace('-', '_')
    raw_modes = raw_modes.replace("L3 Inline Mode", "FW")
    raw_modes = re.sub(r'[^\w\s,\-]', '', raw_modes)
    parts = set()
    for p in raw_modes.split(','):
        p = p.strip()
        if not p: continue
        p_upper = p.upper()
        if p_upper == 'FW': parts.add('FW')
        elif p_upper == 'APPID': parts.add('AppID')
        elif p_upper == 'GEOIP': parts.add('GeoIP')
        elif p_upper == 'IPS': parts.add('IPS')
        else: parts.add(p) 
    sorted_modes = sorted(list(parts), key=lambda x: (0 if x == 'FW' else 1, x))
    clean_modes = ", ".join(sorted_modes)
    return model, group_key, clean_modes

def parse_metric_value(metric_str):
    if not metric_str or metric_str == '-': return 0.0
    target_str = metric_str.split('@')[-1].strip()
    upper_str = target_str.upper()
    clean_str = re.sub(r'[^\d\.]', '', target_str.replace(' ', ''))
    try: val = float(clean_str)
    except ValueError: return 0.0
    if 'GBPS' in upper_str: val *= 1_000_000_000
    elif 'MBPS' in upper_str: val *= 1_000_000
    elif 'KBPS' in upper_str: val *= 1_000
    elif 'MPPS' in upper_str: val *= 1_000_000
    elif 'KPPS' in upper_str: val *= 1_000
    elif 'M CC' in upper_str or 'M CPS' in upper_str: val *= 1_000_000
    elif 'K CC' in upper_str or 'K CPS' in upper_str: val *= 1_000
    return val

def parse_duration_to_seconds(dur_str):
    if not dur_str: return 0
    sec = 0
    if ':' in dur_str:
        parts = dur_str.split(':')
        if len(parts) == 3: sec = int(parts[0])*3600 + int(parts[1])*60 + int(parts[2])
        elif len(parts) == 2: sec = int(parts[0])*60 + int(parts[1])
    else:
        h = re.search(r'(\d+)\s*h', dur_str, re.IGNORECASE)
        m = re.search(r'(\d+)\s*m', dur_str, re.IGNORECASE)
        s = re.search(r'(\d+)\s*s', dur_str, re.IGNORECASE)
        if h: sec += int(h.group(1))*3600
        if m: sec += int(m.group(1))*60
        if s: sec += int(s.group(1))
    return sec

def format_human_duration(total_sec):
    if total_sec == 0: return "0h"
    mo = total_sec // (86400 * 30)
    rem = total_sec % (86400 * 30)
    d = rem // 86400
    h = (rem % 86400) // 3600
    res = []
    if mo > 0: res.append(f"{mo}mo")
    if d > 0: res.append(f"{d}d")
    if h > 0 or not res: res.append(f"{h}h")
    return " ".join(res)

def extract_run_info(dir_path, dir_name, has_report):
    info = {
        'scenario_name': 'Unknown Scenario',
        'scenario_code': 'UNKNOWN',
        'duration_sec': 0,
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
    if not has_report or not os.path.exists(report_path): return info

    try:
        with open(report_path, 'r', encoding='utf-8') as f: full_html = f.read()
        parts = full_html.split('<pre class="log-view">')
        html = parts[0]
        raw_log = parts[1] if len(parts) > 1 else ""

        scen_id = None
        scen_match = re.search(r'\[((?:SYN|CAP|RS|ST)\d+_[A-Z0-9_]+)\]', html)
        if scen_match:
            scen_id = scen_match.group(1)
            info['scenario_code'] = f"[{scen_id}]"
            info['scenario_name'] = scen_id

        clean_name = None
        pipe_match = re.search(r'\|\s*([^<]+?)\s*<', html)
        if pipe_match: clean_name = pipe_match.group(1).replace('\n', '').strip()
        else:
            sub_match = re.search(r'class=["\']subtitle["\'][^>]*>\s*([^<]+)', html)
            if sub_match: clean_name = sub_match.group(1).replace('\n', '').strip()

        if clean_name and "Матрица" not in clean_name:
            if scen_id:
                info['scenario_name'] = f"{clean_name} <span class='text-muted'>[{scen_id}]</span>"
                info['scenario_clean'] = clean_name
            else:
                info['scenario_name'] = clean_name
                info['scenario_clean'] = clean_name

        if re.search(r'("inject_malware"\s*:\s*1|\'inject_malware\'\s*:\s*1)', html, re.IGNORECASE):
            info['sec_badge'] = '<span class="badge-on" title="Malware Validation Active">🛡️ ON</span>'

        if "Certificate of Performance" in html or "Certificate of Stability" in html or "Certificate of Stress Resiliency" in html:
            info['status_icon'] = '🟢'
            info['status_text'] = 'Verified PASS'
            info['is_success'] = True
        elif "LIMIT FOUND" in html:
            info['status_icon'] = '🟢'
            info['status_text'] = 'Limit Found'
            info['is_success'] = True
        elif "✅ Pass" in html or "Validated Non-Drop Rate" in html:
            info['status_icon'] = '🟢'
            info['status_text'] = 'Success'
            info['is_success'] = True
        elif "💀" in html or "FAIL" in html or "CP Fail" in html:
            info['status_icon'] = '🔴'
            info['status_text'] = 'Failed'
            info['is_success'] = False
        elif "Drops:" in html or "Dropped:" in html or "DEGRADED" in html:
            info['status_icon'] = '🟡'
            info['status_text'] = 'Degraded'
            info['is_success'] = False
        else:
            info['status_icon'] = '⚪'
            info['is_success'] = False

        metric_found = False
        if scen_id and scen_id.startswith('ST'):
            uptime_m = re.search(r'Continuous Uptime[^<]*</[^>]+>\s*<[^>]+>\s*([^<]+)', html, re.IGNORECASE)
            load_m = re.search(r'Average Load[^<]*</[^>]+>\s*<[^>]+>\s*([\d\.\s]+(?:Gbps|Mbps))', html, re.IGNORECASE)
            if uptime_m and load_m:
                up_str = uptime_m.group(1).strip().replace(' 0m', '').upper()
                load_str = load_m.group(1).strip()
                info['main_metric'] = f"{up_str} @ {load_str}"
                metric_found = True

        if not metric_found:
            cert_pattern = r'(?:Max Stable Connection Rate|Validated Non-Drop Rate|Average Load)[^<]*</[^>]+>\s*<[^>]+>\s*([\d\.\s]+(?:Gbps|Mbps|M CC|K CC|CC|Mpps|Kpps|pps|M CPS|K CPS|CPS))'
            cert_match = re.search(cert_pattern, html, re.IGNORECASE)
            if cert_match:
                info['main_metric'] = cert_match.group(1).strip()
                metric_found = True
            
        if not metric_found and raw_log:
            log_cert = re.search(r'МАКСИМАЛЬНАЯ СТАБИЛЬНАЯ ПРОИЗВОДИТЕЛЬНОСТЬ:\s*([\d\.]+)', raw_log)
            if log_cert:
                val = float(log_cert.group(1))
                if 'CPS' in info.get('scenario_clean', ''): info['main_metric'] = f"{int(val * 1000):,} CPS".replace(',', ' ')
                else: info['main_metric'] = f"{val}"
                metric_found = True

        if not metric_found:
            peak_match = re.search(r'>\s*([\d\.\s]+(?:Gbps|Mbps|M CC|K CC|CC|Mpps|Kpps|pps|M CPS|K CPS|CPS|H@[\d\.]+Gbps))\s*<', html, re.IGNORECASE)
            if peak_match:
                info['main_metric'] = peak_match.group(1).strip()
            else:
                fallback = re.search(r'Total TX.*Pkts/Flows.*:\s*(\d+)', raw_log)
                if fallback: info['main_metric'] = f"{fallback.group(1)} Pkts"

        if 'H@' not in info['main_metric'] and info['main_metric'] != '-':
            if scen_id and scen_id.startswith('ST'):
                info['metric_val'] = parse_metric_value(info['main_metric'].split('@')[-1])
            else:
                info['metric_val'] = parse_metric_value(info['main_metric'])

        info['duration_sec'] = 0
        dur_match = re.search(r'Total Duration</div>\s*<div[^>]*>([^<]+)</div>', html)
        if dur_match: info['duration_sec'] = parse_duration_to_seconds(dur_match.group(1).strip())

    except Exception as e:
        _log_error(f"Error parsing HTML {report_path}: {e}")
    return info

def get_test_runs():
    results_dir = get_results_dir()
    runs = []
    if not os.path.exists(results_dir): return []

    try: dirs = sorted([d for d in os.listdir(results_dir) if os.path.isdir(os.path.join(results_dir, d)) and re.match(r'\d{8}_\d{6}', d)], reverse=True)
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
    
    calculate_st_percentages(runs)
    return runs

def get_nav_menu(sorted_months, month_counts, sorted_duts, dut_counts, dut_display_map, active_page_key):
    max_m_count = max(month_counts.values()) if month_counts else 1
    max_dut_count = max(dut_counts.values()) if dut_counts else 1
    
    links_time = []
    for m in sorted_months:
        count = month_counts[m]
        filename = "index.html" if m == sorted_months[0] else f"archive_{m.replace('-', '_')}.html"
        if count < 10:
            bg_style = "background: #f8f9fa; border-color: #e2e8f0; color: #475569;"
            count_style = "background: #e2e8f0; color: #64748b;"
        else:
            ratio = (count / max_m_count) ** 0.5 
            hue = int(120 * (1 - ratio))
            bg_style = f"background: hsla({hue}, 80%, 50%, 0.15); border-color: hsla({hue}, 70%, 50%, 0.3); color: hsla({hue}, 90%, 25%, 1);"
            count_style = f"background: hsla({hue}, 80%, 50%, 0.25); color: hsla({hue}, 90%, 20%, 1);"
        
        active_border = f"border: 2px solid hsla({hue}, 80%, 40%, 1);" if count >= 10 and m == active_page_key else ("border: 2px solid #3b82f6;" if m == active_page_key else "")
        links_time.append(f'<a href="{filename}" class="ns-chip" style="{bg_style} {active_border}">{m} <span class="ns-chip-count" style="{count_style}">{count}</span></a>')
        
    links_dut = []
    if sorted_duts:
        for d_key in sorted_duts:
            if d_key == 'calibration': continue
            count = dut_counts[d_key]
            filename = f"dut_{d_key}.html"
            label = dut_display_map[d_key]
            active_cls = " border: 2px solid #3b82f6;" if d_key == active_page_key else ""
            percent = int((count / max_dut_count) * 100)
            links_dut.append(f'<a href="{filename}" class="ns-chip" style="{active_cls}"><div class="ns-chip-bg" style="width: {percent}%;"></div>{label} <span class="ns-chip-count">{count}</span></a>')
    else:
        links_dut.append('<span style="color: #bdc3c7;">Нет данных оборудования</span>')

    return NAV_TEMPLATE.format(links_time="".join(links_time), links_dut="".join(links_dut))

def generate_global_ndr_dashboard(runs, dut_display_map):
    """Генерирует глобальный CSS Bar Chart для NS и WE NDR тестов по вкладкам режимов"""
    
    mode_results = defaultdict(lambda: {'ns': {}, 'we': {}})
    valid_runs = [r for r in runs if r['meta'].get('is_success') and r.get('dut_key') and r.get('dut_key') != 'calibration']
    
    for r in valid_runs:
        scen = r['meta'].get('scenario_code', '')
        mode = r.get('dut_modes', '')
        dut = r.get('dut_key')
        val = r['meta'].get('metric_val', 0.0)
        
        if val <= 0: continue
        
        if 'NDR' in scen:
            if '_NS' in scen:
                if dut not in mode_results[mode]['ns'] or val > mode_results[mode]['ns'][dut]:
                    mode_results[mode]['ns'][dut] = val
            elif '_WE' in scen:
                if dut not in mode_results[mode]['we'] or val > mode_results[mode]['we'][dut]:
                    mode_results[mode]['we'][dut] = val

    if not mode_results: return ""

    def get_smart_short_name(full_name):
        name = full_name.replace(' NGFW', '').replace(' DCFW', '').strip()
        parts = name.split()
        if not parts: return "N/A"
        if parts[0] == 'Kaspersky': return parts[1]        # "KX-1000"
        if parts[0] == 'UserGate': return f"UG {parts[1]}" # "UG E1010"
        if parts[0] == 'PT': return f"PT {parts[1]}"       # "PT 2010" или "PT 2050"
        return " ".join(parts[:2])                         # "Континент 4"

    def render_chart(results_dict, max_val, title):
        if not results_dict or max_val <= 0 or len(results_dict) < 2:
            return f"<div><div class='dash-col-title'>{title}</div><div class='bar-chart'><div style='color:#bdc3c7; font-size: 13px; font-weight:600; align-self: center;'>Недостаточно данных для сравнения</div></div></div>"
        
        bars_html = []
        for dut in sorted(results_dict.keys()):
            val = results_dict[dut]
            pct = int((val / max_val) * 85)
            short_name = get_smart_short_name(dut_display_map[dut])
            gbps_val = val / 1_000_000_000
            
            bars_html.append(f'''
                <div class="bar-group">
                    <div class="bar" style="height: {pct}%;">
                        <div class="bar-val">{gbps_val:.1f}G</div>
                    </div>
                    <div class="bar-lbl">{short_name}</div>
                </div>
            ''')
            
        return f'''
        <div>
            <div class="dash-col-title">{title}</div>
            <div class="bar-chart">
                {"".join(bars_html)}
            </div>
        </div>
        '''

    sorted_modes = sorted(mode_results.keys(), key=lambda m: (len(mode_results[m]['ns']) + len(mode_results[m]['we']), len(m)), reverse=True)

    tabs_html = ['<div class="mode-tabs">']
    panels_html = []
    
    valid_tab_count = 0

    for mode in sorted_modes:
        res_ns = mode_results[mode]['ns']
        res_we = mode_results[mode]['we']
        
        # Пропускаем режимы, где нет данных для сравнения ни в одном из направлений
        if len(res_ns) < 2 and len(res_we) < 2:
            continue
            
        panel_id = f"global-mode-{valid_tab_count}"
        active_cls = " active" if valid_tab_count == 0 else ""
        
        tabs_html.append(f'<button type="button" class="mode-tab-btn{active_cls}" onclick="switchModeTab(event, \'{panel_id}\')">{mode}</button>')
        
        max_ns = max(res_ns.values()) if res_ns else 0.0
        max_we = max(res_we.values()) if res_we else 0.0
        
        chart_ns = render_chart(res_ns, max_ns, "North-South ⬇️")
        chart_we = render_chart(res_we, max_we, "West-East ➡️")
        
        panels_html.append(f'''
            <div id="{panel_id}" class="mode-panel{active_cls}">
                <div class="dash-grid">
                    {chart_ns}
                    {chart_we}
                </div>
            </div>
        ''')
        valid_tab_count += 1

    if valid_tab_count == 0:
        return ""

    tabs_html.append("</div>")

    return f'''
    <div class="summary-card global-dash">
        <div class="summary-title">Top-Level Capacity (NDR) Benchmark</div>
        <div class="summary-subtitle">Сравнение абсолютной пропускной способности. Кликните на профиль для фильтрации.</div>
        {"".join(tabs_html)}
        {"".join(panels_html)}
    </div>
    '''

def generate_dut_summary(runs, dut_name):
    CATEGORY_MAP = {
        'SYN': 'Theoretical Hardware Capacity Limits (Synthetic)',
        'CAP': 'Effective Capacity & Feature Degradation (PCAP Mixes)',
        'RS':  'Infrastructure Resiliency & Burst Stress Test',
        'ST':  'Stability & Soak Test'
    }
    PREFIX_ORDER = ['SYN', 'CAP', 'RS', 'ST', 'OTHER']

    grouped = defaultdict(lambda: defaultdict(list))
    valid_runs = [r for r in runs if r['meta'].get('is_success') and r.get('dut_modes')]
    if not valid_runs: return ""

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
        tabs_html.append(f'<button type="button" class="mode-tab-btn{active_cls}" onclick="switchModeTab(event, \'{panel_id}\')">{mode}</button>')
        panels_html.append(f'<div id="{panel_id}" class="mode-panel{active_cls}">')

        tests_in_mode = grouped[mode]
        cat_groups = defaultdict(dict)
        for scen in tests_in_mode.keys():
            m = re.search(r'\[(SYN|CAP|RS|ST)\d+_', scen)
            prefix = m.group(1) if m else 'OTHER'
            cat_groups[prefix][scen] = tests_in_mode[scen]

        sorted_prefixes = sorted(cat_groups.keys(), key=lambda x: PREFIX_ORDER.index(x) if x in PREFIX_ORDER else 99)

        for prefix in sorted_prefixes:
            cat_title = CATEGORY_MAP.get(prefix, 'Other Scenarios')
            rows_html = []
            scen_dict = cat_groups[prefix]

            for scen in sorted(scen_dict.keys()):
                top_2 = sorted(scen_dict[scen], key=lambda x: x['meta'].get('metric_val', 0.0), reverse=True)[:2]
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
                    scen_cell = (f'<td rowspan="{scen_rowspan}"><b>{scen}</b> {scen_clean}</td>' if run_idx == 0 else "")
                    repeat_cell = (f'<td rowspan="{scen_rowspan}" style="text-align:center;">{rep_badge}</td>' if run_idx == 0 else "")

                    rows_html.append(f"""
                        <tr class="{row_cls}">
                            {scen_cell}
                            <td><a href="{report_link}" target="_blank">{run['dir_name']}</a></td>
                            <td class="summary-metric">{run['meta']['main_metric']}</td>
                            {repeat_cell}
                        </tr>
                    """)

            panels_html.append(f"""
                <details class="ns-category-details">
                    <summary class="ns-category-summary">{cat_title}</summary>
                    <table class="summary-table">
                        <thead>
                            <tr>
                                <th>Тип теста</th>
                                <th style="width: 150px;">Session ID</th>
                                <th style="width: 160px;">Validated Result</th>
                                <th style="width: 110px; text-align:center;">Повтор</th>
                            </tr>
                        </thead>
                        <tbody>
                            {"".join(rows_html)}
                        </tbody>
                    </table>
                </details>
            """)
        panels_html.append("</div>")
    tabs_html.append("</div>")

    return f"""
    <div class="summary-card">
        <div class="summary-title">Performance Executive Summary</div>
        <div class="summary-subtitle">
            Предельные показатели по успешным прогонам (PASS) для <b>{dut_name}</b>.
            Для каждого сценария берутся топ-2 результата. Кликните на категорию, чтобы развернуть.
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

def generate_page_html(runs, nav_menu, global_stats, global_dashboard="", is_dut_page=False, dut_name=""):
    body = nav_menu
    
    if is_dut_page and runs: body += generate_dut_summary(runs, dut_name)
    
    by_day = defaultdict(list)
    for r in runs: by_day[r['day_key']].append(r)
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
        body += DAY_GROUP_TEMPLATE.format(day_label=first['day_label'], weekday=first['weekday'], rows_html=rows_html)
    
    return BASE_TEMPLATE.format(body=body, generated_ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), global_dashboard=global_dashboard, **global_stats)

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
            if r['dut_key'] not in dut_display_map: dut_display_map[r['dut_key']] = r['dut_display']
                
    sorted_months = sorted(by_month.keys(), reverse=True)
    month_counts = {m: len(by_month[m]) for m in sorted_months}
    sorted_duts = sorted(by_dut.keys(), key=lambda k: dut_display_map[k].lower())
    dut_counts = {d: len(by_dut[d]) for d in sorted_duts}
    
    total_runs = len(runs)
    total_months = len(sorted_months)
    total_sec = sum(r['meta'].get('duration_sec', 0) for r in runs)
    total_duration_fmt = format_human_duration(total_sec)
    
    real_duts = [k for k in sorted_duts if k != 'calibration']
    total_duts = len(real_duts)
    vendors = set([dut_display_map[k].split(' ')[0] for k in real_duts])
    total_vendors = len(vendors)
    
    max_dut_count = 0
    max_dut_name = "None"
    if real_duts:
        max_dut_key = max(real_duts, key=lambda k: dut_counts[k])
        max_dut_count = dut_counts[max_dut_key]
        max_dut_name = dut_display_map[max_dut_key]

    global_stats = {
        'total_runs': total_runs,
        'total_duts': total_duts,
        'total_vendors': total_vendors,
        'total_months': total_months,
        'total_duration_fmt': total_duration_fmt,
        'max_dut_tests': max_dut_count,
        'max_dut_name': max_dut_name
    }

    results_dir = get_results_dir()
    
    global_dashboard_html = generate_global_ndr_dashboard(runs, dut_display_map)
    
    for i, month in enumerate(sorted_months):
        filename = 'index.html' if i == 0 else f'archive_{month.replace("-", "_")}.html'
        out_path = os.path.join(results_dir, filename)
        nav_menu = get_nav_menu(sorted_months, month_counts, sorted_duts, dut_counts, dut_display_map, active_page_key=month)
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(generate_page_html(by_month[month], nav_menu, global_stats, global_dashboard_html, is_dut_page=False))
        _log_info(f"Generated Time Archive: {out_path}")

    for dut_key in sorted_duts:
        filename = f"dut_{dut_key}.html"
        out_path = os.path.join(results_dir, filename)
        nav_menu = get_nav_menu(sorted_months, month_counts, sorted_duts, dut_counts, dut_display_map, active_page_key=dut_key)
        dut_pretty_name = dut_display_map[dut_key]
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(generate_page_html(by_dut[dut_key], nav_menu, global_stats, global_dashboard="", is_dut_page=True, dut_name=dut_pretty_name))
        _log_info(f"Generated DUT Archive: {out_path}")

def calculate_st_percentages(runs):
    ndr_baselines = {}
    for r in runs:
        if not r['meta'].get('is_success'): continue
        scen = r['meta'].get('scenario_code', '')
        dut = r.get('dut_key')
        modes = r.get('dut_modes', 'FW') 
        if 'NDR' in scen and dut:
            direction = 'NS' if '_NS' in scen else ('WE' if '_WE' in scen else None)
            if direction:
                key = f"{dut}_{modes}_{direction}"
                val = r['meta'].get('metric_val', 0.0)
                if key not in ndr_baselines or val > ndr_baselines[key]: ndr_baselines[key] = val

    for r in runs:
        scen = r['meta'].get('scenario_code', '')
        if scen.startswith('[ST') and ' @ ' in r['meta'].get('main_metric', ''):
            dut = r.get('dut_key')
            modes = r.get('dut_modes', 'FW')
            direction = 'NS' if '_NS' in scen else ('WE' if '_WE' in scen else None)
            if dut and direction:
                key = f"{dut}_{modes}_{direction}"
                baseline = ndr_baselines.get(key, 0.0)
                if baseline > 0:
                    st_val = r['meta'].get('metric_val', 0.0)
                    percent = int((st_val / baseline) * 100)
                    old_metric = r['meta']['main_metric']
                    r['meta']['main_metric'] = f"{old_metric} ({percent}% NDR)"

if __name__ == '__main__':
    if '--generate' in sys.argv: run_generator()
    else:
        runs = get_test_runs()
        if runs:
            latest_month = sorted(list(set([r['day_key'][:7] for r in runs])), reverse=True)[0]
            print(f"Debug: Would generate {latest_month} archive and DUT pages.")