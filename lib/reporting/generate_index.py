#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dynamic index generator for PMI test results (Jinja2 Dashboard).
Controller script: Uses scanner to fetch data, generates UI blocks, and renders HTML via Jinja2.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import re
from datetime import datetime
from collections import defaultdict
from jinja2 import Environment, FileSystemLoader

# Утилиты
from tools.helpers import log_info, get_results_dir, get_logs_dir, format_human_duration
# Сканер (Бизнес-логика)
from tools.scanner import get_test_runs

def generate_global_ndr_dashboard(runs, dut_display_map):
    mode_results = defaultdict(lambda: {'ns': {}, 'we': {}})
    valid_runs = [r for r in runs if r['meta'].get('is_success') and r.get('dut_key') and r.get('dut_key') != 'calibration' and r['meta'].get('type') != 'anti-ddos']
    
    for r in valid_runs:
        scen = r['meta'].get('scenario_code', '')
        mode = r.get('dut_modes', '')
        dut = r.get('dut_key')
        val = r['meta'].get('metric_val', 0.0)
        
        if val <= 0: continue
        if 'NDR' in scen:
            if '_NS' in scen:
                if dut not in mode_results[mode]['ns'] or val > mode_results[mode]['ns'][dut]: mode_results[mode]['ns'][dut] = val
            elif '_WE' in scen:
                if dut not in mode_results[mode]['we'] or val > mode_results[mode]['we'][dut]: mode_results[mode]['we'][dut] = val

    if not mode_results: return ""

    def get_smart_short_name(full_name):
        name = full_name.replace(' NGFW', '').replace(' DCFW', '').strip()
        parts = name.split()
        if not parts: return "N/A"
        if parts[0] == 'Kaspersky': return parts[1]        
        if parts[0] == 'UserGate': return f"UG {parts[1]}" 
        if parts[0] == 'PT': return f"PT {parts[1]}"       
        return " ".join(parts[:2])                         

    def render_chart(results_dict, max_val, title):
        if not results_dict or max_val <= 0 or len(results_dict) < 2:
            return f"<div><div class='dash-col-title'>{title}</div><div class='bar-chart'><div style='color:#bdc3c7; font-size: 13px; font-weight:600; align-self: center;'>Недостаточно данных для сравнения</div></div></div>"
        
        bars_html = []
        for dut in sorted(results_dict.keys()):
            val = results_dict[dut]
            pct = int((val / max_val) * 85)
            bars_html.append(f'<div class="bar-group"><div class="bar" style="height: {pct}%;"><div class="bar-val">{val / 1_000_000_000:.1f}G</div></div><div class="bar-lbl">{get_smart_short_name(dut_display_map[dut])}</div></div>')
        return f'<div><div class="dash-col-title">{title}</div><div class="bar-chart">{"".join(bars_html)}</div></div>'

    sorted_modes = sorted(mode_results.keys(), key=lambda m: (len(mode_results[m]['ns']) + len(mode_results[m]['we']), len(m)), reverse=True)
    tabs_html, panels_html = ['<div class="mode-tabs">'], []
    valid_tab_count = 0

    for mode in sorted_modes:
        res_ns, res_we = mode_results[mode]['ns'], mode_results[mode]['we']
        if len(res_ns) < 2 and len(res_we) < 2: continue
            
        panel_id = f"global-mode-{valid_tab_count}"
        active_cls = " active" if valid_tab_count == 0 else ""
        tabs_html.append(f'<button type="button" class="mode-tab-btn{active_cls}" onclick="switchModeTab(event, \'{panel_id}\')">{mode}</button>')
        panels_html.append(f'<div id="{panel_id}" class="mode-panel{active_cls}"><div class="dash-grid">{render_chart(res_ns, max(res_ns.values()) if res_ns else 0.0, "North-South ⬇️")}{render_chart(res_we, max(res_we.values()) if res_we else 0.0, "West-East ➡️")}</div></div>')
        valid_tab_count += 1

    if valid_tab_count == 0: return ""
    tabs_html.append("</div>")
    return f'<div class="summary-card global-dash"><div class="summary-title">Top-Level Capacity (NDR) Benchmark</div><div class="summary-subtitle">Сравнение абсолютной пропускной способности. Кликните на профиль для фильтрации.</div>{"".join(tabs_html)}{"".join(panels_html)}</div>'

def generate_dut_summary(runs, dut_name):
    CATEGORY_MAP = {'SYN': 'Theoretical Hardware Capacity Limits (Synthetic)', 'CAP': 'Effective Capacity & Feature Degradation (PCAP Mixes)', 'RS': 'Infrastructure Resiliency & Burst Stress Test', 'ST': 'Stability & Soak Test', 'B': 'Baseline & Health Checks', 'L34': 'Volumetric & Infrastructure Attacks (L3/L4)', 'L7': 'Application Layer Attacks (L7)', 'M': 'Mixed & Mitigation Quality Scenarios (L3/L7)'}
    PREFIX_ORDER = ['SYN', 'CAP', 'RS', 'ST', 'B', 'L34', 'L7', 'M', 'OTHER']

    def get_scenario_prefix(scen_code):
        if not scen_code: return 'OTHER'
        m_ngfw = re.search(r'\[(SYN|CAP|RS|ST)\d+_', scen_code)
        if m_ngfw: return m_ngfw.group(1)
        m_ddos = re.search(r'\[([A-Z0-9]+)_', scen_code)
        if not m_ddos: return 'OTHER'
        token = m_ddos.group(1)
        if token.startswith('B') and token[1:].isdigit(): return 'B'
        if token in ('L3', 'L4'): return 'L34'
        if token == 'L7': return 'L7'
        if token.startswith('M') and token[1:].isdigit(): return 'M'
        return 'OTHER'

    grouped = defaultdict(lambda: defaultdict(list))
    valid_runs = [r for r in runs if r['meta'].get('is_success') and r.get('dut_modes') and r['meta'].get('scenario_code') not in (None, '', 'UNKNOWN')]
    if not valid_runs: return ""

    for r in valid_runs: grouped[r['dut_modes']][r['meta']['scenario_code']].append(r)
    sorted_modes = sorted(grouped.keys(), key=len)
    tabs_html, panels_html = ['<div class="mode-tabs">'], []

    for m_idx, mode in enumerate(sorted_modes):
        panel_id = f"mode-panel-{m_idx}"
        active_cls = " active" if m_idx == 0 else ""
        tabs_html.append(f'<button type="button" class="mode-tab-btn{active_cls}" onclick="switchModeTab(event, \'{panel_id}\')">{mode}</button>')
        panels_html.append(f'<div id="{panel_id}" class="mode-panel{active_cls}">')

        cat_groups = defaultdict(dict)
        for scen in grouped[mode].keys(): cat_groups[get_scenario_prefix(scen)][scen] = grouped[mode][scen]
        
        for prefix in sorted(cat_groups.keys(), key=lambda x: PREFIX_ORDER.index(x) if x in PREFIX_ORDER else 99):
            rows_html = []
            for scen in sorted(cat_groups[prefix].keys()):
                top_2 = sorted(cat_groups[prefix][scen], key=lambda x: x['meta'].get('metric_val', 0.0), reverse=True)[:2]
                row_cls, rep_badge = "rep-single", '<span style="color:#95a5a6; font-size:12px;">1 run</span>'
                if len(top_2) == 2:
                    base_val = max(top_2[0]['meta'].get('metric_val', 0.0), top_2[1]['meta'].get('metric_val', 0.0))
                    diff = (abs(top_2[0]['meta'].get('metric_val', 0.0) - top_2[1]['meta'].get('metric_val', 0.0)) / base_val) if base_val > 0 else 0.0
                    row_cls, rep_badge = ("rep-ok", f'<span style="color:#1e8449; font-size:12px; font-weight:600;">Δ {diff * 100:.1f}%</span>') if diff < 0.15 else ("rep-warn", f'<span style="color:#9a7d0a; font-size:12px; font-weight:600;">Δ {diff * 100:.1f}%</span>')
                
                for run_idx, run in enumerate(top_2):
                    scen_cell = f'<td rowspan="{len(top_2)}"><b>{scen}</b> {top_2[0]["meta"].get("scenario_clean", "")}</td>' if run_idx == 0 else ""
                    rep_cell = f'<td rowspan="{len(top_2)}" style="text-align:center;">{rep_badge}</td>' if run_idx == 0 else ""
                    rows_html.append(f'<tr class="{row_cls}">{scen_cell}<td><a href="{run["dir_name"]}/report_{run["dir_name"]}.html" target="_blank">{run["dir_name"]}</a></td><td class="summary-metric">{run["meta"]["main_metric"]}</td>{rep_cell}</tr>')
            panels_html.append(f'<details class="ns-category-details"><summary class="ns-category-summary">{CATEGORY_MAP.get(prefix, "Other Scenarios")}</summary><table class="summary-table"><thead><tr><th>Тип теста</th><th style="width: 150px;">Session ID</th><th style="width: 160px;">Validated Result</th><th style="width: 110px; text-align:center;">Повтор</th></tr></thead><tbody>{"".join(rows_html)}</tbody></table></details>')
        panels_html.append("</div>")
    tabs_html.append("</div>")
    return f'<div class="summary-card"><div class="summary-title">Performance Executive Summary</div><div class="summary-subtitle">Предельные показатели по успешным прогонам (PASS) для <b>{dut_name}</b>. Для каждого сценария берутся топ-2 результата. Кликните на категорию, чтобы развернуть.</div>{"".join(tabs_html)}{"".join(panels_html)}<div class="rep-legend"><span><i class="rep-swatch" style="background:#eafaf1;"></i>2 прогона, расхождение &lt; 15% (зачтено)</span><span><i class="rep-swatch" style="background:#fef9e7;"></i>2 прогона, расхождение &ge; 15% (разброс)</span><span><i class="rep-swatch" style="background:#ffffff;"></i>1 прогон (без повтора)</span></div></div>'

def run_generator():
    results_dir, logs_dir = get_results_dir(), get_logs_dir()
    runs = get_test_runs(results_dir, logs_dir)
    if not runs: return
    
    by_month, by_dut, dut_display_map, dut_type_map = defaultdict(list), defaultdict(list), {}, {}
    latest_ngfw_month, latest_ddos_month = None, None

    for r in runs:
        month, r_type = r['day_key'][:7], r['meta'].get('type', 'ngfw').lower()
        by_month[month].append(r)
        
        if r_type == 'ngfw' and (not latest_ngfw_month or month > latest_ngfw_month): latest_ngfw_month = month
        if r_type == 'anti-ddos' and (not latest_ddos_month or month > latest_ddos_month): latest_ddos_month = month
            
        if r['dut_key']:
            by_dut[r['dut_key']].append(r)
            if r['dut_key'] not in dut_display_map: 
                dut_display_map[r['dut_key']] = r['dut_display']
                dut_type_map[r['dut_key']] = r_type
                
    sorted_months = sorted(by_month.keys(), reverse=True)
    latest_ngfw_month = latest_ngfw_month or sorted_months[0]
    latest_ddos_month = latest_ddos_month or sorted_months[0]
                
    month_counts = {m: len(by_month[m]) for m in sorted_months}
    sorted_duts = sorted(by_dut.keys(), key=lambda k: dut_display_map[k].lower())
    dut_counts = {d: len(by_dut[d]) for d in sorted_duts}
    real_duts = [k for k in sorted_duts if k != 'calibration']
    
    stats = {
        'total_runs': len(runs),
        'total_months': len(sorted_months),
        'total_duration_fmt': format_human_duration(sum(r['meta'].get('duration_sec', 0) for r in runs)),
        'total_duts': len(real_duts),
        'total_vendors': len(set([dut_display_map[k].split(' ')[0] for k in real_duts])),
        'max_dut_tests': dut_counts[max(real_duts, key=lambda k: dut_counts[k])] if real_duts else 0,
        'max_dut_name': dut_display_map[max(real_duts, key=lambda k: dut_counts[k])] if real_duts else "None",
        'max_m_count': max(month_counts.values()) if month_counts else 1,
        'max_dut_count': max(dut_counts.values()) if dut_counts else 1
    }

    env = Environment(loader=FileSystemLoader(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates')))
    template = env.get_template('index_dashboard.html')
    global_dashboard_html = generate_global_ndr_dashboard(runs, dut_display_map)

    # MONTHLY ARCHIVES
    for i, month in enumerate(sorted_months):
        day_groups = defaultdict(list)
        for r in by_month[month]: day_groups[r['day_key']].append(r)
        out_path = os.path.join(results_dir, 'index.html' if i == 0 else f'archive_{month.replace("-", "_")}.html')
        is_ddos = (month == latest_ddos_month)
        
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(template.render(
                generated_ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), stats=stats, sorted_months=sorted_months,
                month_counts=month_counts, sorted_duts=sorted_duts, dut_counts=dut_counts, dut_display_map=dut_display_map,
                dut_type_map=dut_type_map, active_page_key=month, link_ngfw="index.html" if latest_ngfw_month == sorted_months[0] else f"archive_{latest_ngfw_month.replace('-', '_')}.html",
                link_ddos="index.html" if latest_ddos_month == sorted_months[0] else f"archive_{latest_ddos_month.replace('-', '_')}.html",
                chk_ngfw=not is_ddos, chk_ddos=is_ddos, global_dashboard_html=global_dashboard_html, is_dut_page=False,
                dut_summary_html="", sorted_days=sorted(day_groups.keys(), reverse=True), day_groups=day_groups
            ))
        log_info(f"Generated Time Archive: {out_path}")

    # DUT PAGES
    for dut_key in sorted_duts:
        day_groups = defaultdict(list)
        for r in by_dut[dut_key]: day_groups[r['day_key']].append(r)
        out_path, is_ddos = os.path.join(results_dir, f"dut_{dut_key}.html"), (dut_type_map.get(dut_key) == 'anti-ddos')
        
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(template.render(
                generated_ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), stats=stats, sorted_months=sorted_months,
                month_counts=month_counts, sorted_duts=sorted_duts, dut_counts=dut_counts, dut_display_map=dut_display_map,
                dut_type_map=dut_type_map, active_page_key=dut_key, link_ngfw="index.html" if latest_ngfw_month == sorted_months[0] else f"archive_{latest_ngfw_month.replace('-', '_')}.html",
                link_ddos="index.html" if latest_ddos_month == sorted_months[0] else f"archive_{latest_ddos_month.replace('-', '_')}.html",
                chk_ngfw=not is_ddos, chk_ddos=is_ddos, global_dashboard_html="", is_dut_page=True,
                dut_summary_html=generate_dut_summary(by_dut[dut_key], dut_display_map[dut_key]), sorted_days=sorted(day_groups.keys(), reverse=True), day_groups=day_groups
            ))
        log_info(f"Generated DUT Archive: {out_path}")

if __name__ == '__main__':
    if '--generate' in sys.argv: run_generator()
    else: print("Use --generate flag to build the dashboard.")