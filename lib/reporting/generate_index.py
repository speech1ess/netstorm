#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dynamic index generator for PMI test results (Jinja2 Dashboard + JS Pagination).
Controller script: Uses scanner to fetch data, writes runs_data.js,
generates clean index.html, DUT profile pages, and legacy month redirects.
"""

import os
import sys
import re
import json
import shutil
from datetime import datetime
from collections import defaultdict
from jinja2 import Environment, FileSystemLoader

PMI_LIB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PMI_LIB_DIR not in sys.path:
    sys.path.insert(0, PMI_LIB_DIR)

from pmi_logger import Log
from reporting.tools.helpers import (
    get_results_dir, get_logs_dir, format_human_duration,
    parse_duration_to_seconds, detect_metric_unit, get_expected_metric_unit
)
from reporting.tools.scanner import get_test_runs, get_test_runs_incremental

VENDOR_ALIASES = {
    'континент': ('Код Безопасности', 'security_code'),
    'код':       ('Код Безопасности', 'security_code'),
    'pt':        ('Positive Technologies', 'positive_technologies'),
    'positive':  ('Positive Technologies', 'positive_technologies'),
    'kaspersky': ('Kaspersky', 'kaspersky'),
    'usergate':  ('UserGate', 'usergate'),
    'бифит':     ('БИФИТ', 'bifit'),
}

PROGRAM_META = {
    'ngfw':      {'label': 'NGFW',      'icon': '🛡️'},
    'anti-ddos': {'label': 'Anti-DDoS', 'icon': '🌊'},
}


def get_vendor_info(dut_display):
    if not dut_display:
        return None, None
    first = dut_display.strip().split()[0]
    if first.lower() in VENDOR_ALIASES:
        return VENDOR_ALIASES[first.lower()]
    key = re.sub(r'[^\w]+', '_', first.lower()).strip('_')
    return first, key


def get_program_info(prog_key):
    if prog_key in PROGRAM_META:
        return PROGRAM_META[prog_key]
    return {'label': prog_key.upper(), 'icon': '🧪'}


def sync_vendor_logos(results_dir):
    src_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets', 'logos')
    dst_dir = os.path.join(results_dir, 'assets', 'logos')
    if not os.path.isdir(src_dir):
        Log.debug(f"INDEX: Vendor logos dir not found: {src_dir}")
        return {}

    os.makedirs(dst_dir, exist_ok=True)
    shutil.copytree(src_dir, dst_dir, dirs_exist_ok=True)

    ext_priority = {'.svg': 0, '.png': 1, '.webp': 2, '.ico': 3}
    found = {}
    for fname in os.listdir(src_dir):
        stem, ext = os.path.splitext(fname)
        ext_l = ext.lower()
        if ext_l not in ext_priority:
            continue
        key = stem.lower()
        if key not in found or ext_priority[ext_l] < ext_priority[found[key][1]]:
            found[key] = (fname, ext_l)
    
    Log.info(f"INDEX: Synced {len(found)} vendor logo(s) -> {dst_dir}")

    return {k: f"assets/logos/{fname}" for k, (fname, _) in found.items()}


def has_ips_mode(mode_str):
    return 'IPS' in [p.strip().upper() for p in mode_str.split(',')]


def mode_sort_key(mode_str):
    parts = [p.strip() for p in mode_str.split(',') if p.strip()]
    return (len(parts), mode_str.lower())

MIN_SOAK_HOURS = 8

def is_valid_soak_for_summary(run, min_hours=MIN_SOAK_HOURS):
    scen = run['meta'].get('scenario_code', '')
    if not scen.startswith('[ST'):
        return True
    metric = run['meta'].get('main_metric', '')
    uptime_sec = 0
    if '@' in metric:
        uptime_sec = parse_duration_to_seconds(metric.split('@')[0].strip())
    dur_sec = int(run['meta'].get('duration_sec') or 0)
    effective_sec = uptime_sec if uptime_sec > 0 else dur_sec
    return effective_sec >= min_hours * 3600

def generate_global_ndr_dashboard(runs, dut_display_map):
    mode_results = defaultdict(lambda: {'ns': {}, 'we': {}})
    valid_runs = [
        r for r in runs
        if r['meta'].get('is_success')
        and not r['meta'].get('exclude_from_summary')
        and r.get('dut_key')
        and r.get('dut_key') != 'calibration'
        and r['meta'].get('type', 'ngfw').lower() != 'anti-ddos'
    ]

    for r in valid_runs:
        scen = r['meta'].get('scenario_code', '')
        mode = r.get('dut_modes', '')
        dut = r.get('dut_key')
        val = r['meta'].get('metric_val', 0.0)

        if val <= 0:
            continue
        if 'NDR' in scen:
            if '_NS' in scen:
                if dut not in mode_results[mode]['ns'] or val > mode_results[mode]['ns'][dut]:
                    mode_results[mode]['ns'][dut] = val
            elif '_WE' in scen:
                if dut not in mode_results[mode]['we'] or val > mode_results[mode]['we'][dut]:
                    mode_results[mode]['we'][dut] = val

    if not mode_results:
        return ""

    def get_smart_short_name(full_name):
        name = full_name.replace(' NGFW', '').replace(' DCFW', '').strip()
        parts = name.split()
        if not parts:
            return "N/A"
        if parts[0] == 'Kaspersky' and len(parts) > 1:
            return parts[1]
        if parts[0] == 'UserGate' and len(parts) > 1:
            return f"UG {parts[1]}"
        if parts[0] == 'PT' and len(parts) > 1:
            return f"PT {parts[1]}"
        return " ".join(parts[:2])

    def render_chart(results_dict, max_val, title):
        if not results_dict or max_val <= 0 or len(results_dict) < 2:
            return (
                f"<div><div class='dash-col-title'>{title}</div>"
                f"<div class='bar-chart'><div style='color:#bdc3c7; font-size: 13px; font-weight:600; align-self: center;'>"
                f"Недостаточно данных для сравнения</div></div></div>"
            )

        bars_html = []
        for dut in sorted(results_dict.keys()):
            val = results_dict[dut]
            pct = int((val / max_val) * 85)
            bars_html.append(
                f'<div class="bar-group"><div class="bar" style="height: {pct}%;">'
                f'<div class="bar-val">{val / 1_000_000_000:.1f}G</div></div>'
                f'<div class="bar-lbl">{get_smart_short_name(dut_display_map[dut])}</div></div>'
            )
        return f'<div><div class="dash-col-title">{title}</div><div class="bar-chart">{"".join(bars_html)}</div></div>'

    valid_modes = [
        m for m in mode_results.keys()
        if len(mode_results[m]['ns']) >= 2 or len(mode_results[m]['we']) >= 2
    ]
    no_ips_modes = sorted([m for m in valid_modes if not has_ips_mode(m)], key=mode_sort_key)
    with_ips_modes = sorted([m for m in valid_modes if has_ips_mode(m)], key=mode_sort_key)

    if not valid_modes:
        return ""

    def mode_bar_score(m):
        ns_cnt = len(mode_results[m]['ns'])
        we_cnt = len(mode_results[m]['we'])
        visible_bars = (ns_cnt if ns_cnt >= 2 else 0) + (we_cnt if we_cnt >= 2 else 0)
        distinct_duts = len(set(mode_results[m]['ns']) | set(mode_results[m]['we']))
        return (visible_bars, distinct_duts, 0 if has_ips_mode(m) else 1)

    default_mode = max(valid_modes, key=mode_bar_score)

    tabs_html, panels_html = ['<div class="mode-tabs">'], []
    valid_tab_count = 0

    def add_mode_tab(mode, icon):
        nonlocal valid_tab_count
        res_ns, res_we = mode_results[mode]['ns'], mode_results[mode]['we']
        panel_id = f"global-mode-{valid_tab_count}"
        active_cls = " active" if mode == default_mode else ""
        tabs_html.append(
            f'<button type="button" class="mode-tab-btn{active_cls}" '
            f'onclick="switchModeTab(event, \'{panel_id}\')">{icon} {mode}</button>'
        )
        panels_html.append(
            f'<div id="{panel_id}" class="mode-panel{active_cls}">'
            f'<div class="dash-grid">'
            f'{render_chart(res_ns, max(res_ns.values()) if res_ns else 0.0, "North-South ⬇️")}'
            f'{render_chart(res_we, max(res_we.values()) if res_we else 0.0, "West-East ➡️")}'
            f'</div></div>'
        )
        valid_tab_count += 1

    for mode in no_ips_modes:
        add_mode_tab(mode, "⭕")
    if no_ips_modes and with_ips_modes:
        tabs_html.append('<span class="mode-tab-sep" aria-hidden="true">||</span>')
    for mode in with_ips_modes:
        add_mode_tab(mode, "☣️")

    if valid_tab_count == 0:
        return ""
    tabs_html.append("</div>")
    return (
        f'<div class="summary-card global-dash">'
        f'<div class="summary-title">Top-Level Capacity (NDR) Benchmark</div>'
        f'<div class="summary-subtitle">Сравнение абсолютной пропускной способности. Кликните на профиль для фильтрации.</div>'
        f'{"".join(tabs_html)}{"".join(panels_html)}</div>'
    )


def generate_dut_summary(runs, dut_name):
    CATEGORY_MAP = {
        'SYN': 'Theoretical Hardware Capacity Limits (Synthetic)',
        'CAP': 'Effective Capacity & Feature Degradation (PCAP Mixes)',
        'RS': 'Infrastructure Resiliency & Burst Stress Test',
        'ST': 'Stability & Soak Test',
        'B': 'Baseline & Health Checks',
        'L34': 'Volumetric & Infrastructure Attacks (L3/L4)',
        'L7': 'Application Layer Attacks (L7)',
        'M': 'Mixed & Mitigation Quality Scenarios (L3/L7)',
    }
    PREFIX_ORDER = ['SYN', 'CAP', 'RS', 'ST', 'B', 'L34', 'L7', 'M', 'OTHER']

    def get_scenario_prefix(scen_code):
        if not scen_code:
            return 'OTHER'
        m_ngfw = re.search(r'\[(SYN|CAP|RS|ST)\d+_', scen_code)
        if m_ngfw:
            return m_ngfw.group(1)
        m_ddos = re.search(r'\[([A-Z0-9]+)_', scen_code)
        if not m_ddos:
            return 'OTHER'
        token = m_ddos.group(1)
        if token.startswith('B') and token[1:].isdigit():
            return 'B'
        if token in ('L3', 'L4'):
            return 'L34'
        if token == 'L7':
            return 'L7'
        if token.startswith('M') and token[1:].isdigit():
            return 'M'
        return 'OTHER'

    grouped = defaultdict(lambda: defaultdict(list))
    valid_runs = [
        r for r in runs
        if r['meta'].get('is_success')
        and not r['meta'].get('exclude_from_summary')
        and r.get('dut_modes')
        and r['meta'].get('scenario_code') not in (None, '', 'UNKNOWN')
        and is_valid_soak_for_summary(r)
    ]
    if not valid_runs:
        return ""

    for r in valid_runs:
        scen_code = r['meta']['scenario_code']
        expected_unit = get_expected_metric_unit(scen_code)
        actual_unit = detect_metric_unit(r['meta'].get('main_metric', ''))
        if expected_unit and actual_unit != expected_unit:
            continue
        grouped[r['dut_modes']][scen_code].append(r)

    if not grouped:
        return ""

    no_ips_modes = sorted([m for m in grouped.keys() if not has_ips_mode(m)], key=mode_sort_key)
    with_ips_modes = sorted([m for m in grouped.keys() if has_ips_mode(m)], key=mode_sort_key)
    use_ips_icons = bool(with_ips_modes)

    tabs_html, panels_html = ['<div class="mode-tabs">'], []
    m_idx = 0

    def add_dut_tab(mode, icon_prefix):
        nonlocal m_idx
        panel_id = f"mode-panel-{m_idx}"
        active_cls = " active" if m_idx == 0 else ""
        tabs_html.append(
            f'<button type="button" class="mode-tab-btn{active_cls}" '
            f'onclick="switchModeTab(event, \'{panel_id}\')">{icon_prefix}{mode}</button>'
        )
        panels_html.append(f'<div id="{panel_id}" class="mode-panel{active_cls}">')

        cat_groups = defaultdict(dict)
        for scen in grouped[mode].keys():
            cat_groups[get_scenario_prefix(scen)][scen] = grouped[mode][scen]

        for prefix in sorted(cat_groups.keys(), key=lambda x: PREFIX_ORDER.index(x) if x in PREFIX_ORDER else 99):
            rows_html = []
            for scen in sorted(cat_groups[prefix].keys()):
                sorted_runs = sorted(cat_groups[prefix][scen], key=lambda x: x['meta'].get('metric_val', 0.0), reverse=True)
                top1_unit = detect_metric_unit(sorted_runs[0]['meta'].get('main_metric', ''))
                top_2 = [
                    x for x in sorted_runs
                    if detect_metric_unit(x['meta'].get('main_metric', '')) == top1_unit
                ][:2]
                row_cls, rep_badge = "rep-single", '<span style="color:#95a5a6; font-size:12px;">1 run</span>'
                if len(top_2) == 2:
                    base_val = max(top_2[0]['meta'].get('metric_val', 0.0), top_2[1]['meta'].get('metric_val', 0.0))
                    diff = (abs(top_2[0]['meta'].get('metric_val', 0.0) - top_2[1]['meta'].get('metric_val', 0.0)) / base_val) if base_val > 0 else 0.0
                    row_cls, rep_badge = (
                        ("rep-ok", f'<span style="color:#1e8449; font-size:12px; font-weight:600;">Δ {diff * 100:.1f}%</span>')
                        if diff < 0.15
                        else ("rep-warn", f'<span style="color:#9a7d0a; font-size:12px; font-weight:600;">Δ {diff * 100:.1f}%</span>')
                    )

                for run_idx, run in enumerate(top_2):
                    scen_cell = f'<td rowspan="{len(top_2)}"><b>{scen}</b> {top_2[0]["meta"].get("scenario_clean", "")}</td>' if run_idx == 0 else ""
                    rep_cell = f'<td rowspan="{len(top_2)}" style="text-align:center;">{rep_badge}</td>' if run_idx == 0 else ""
                    rows_html.append(
                        f'<tr class="{row_cls}">{scen_cell}'
                        f'<td><a href="{run["dir_name"]}/report_{run["dir_name"]}.html" target="_blank">{run["dir_name"]}</a></td>'
                        f'<td class="summary-metric">{run["meta"]["main_metric"]}</td>{rep_cell}</tr>'
                    )
            panels_html.append(
                f'<details class="ns-category-details">'
                f'<summary class="ns-category-summary">{CATEGORY_MAP.get(prefix, "Other Scenarios")}</summary>'
                f'<table class="summary-table"><thead><tr><th>Тип теста</th><th style="width: 150px;">Session ID</th>'
                f'<th style="width: 160px;">Validated Result</th><th style="width: 110px; text-align:center;">Повтор</th></tr></thead>'
                f'<tbody>{"".join(rows_html)}</tbody></table></details>'
            )
        panels_html.append("</div>")
        m_idx += 1

    for mode in no_ips_modes:
        add_dut_tab(mode, "⭕ " if use_ips_icons else "")
    if no_ips_modes and with_ips_modes:
        tabs_html.append('<span class="mode-tab-sep" aria-hidden="true">||</span>')
    for mode in with_ips_modes:
        add_dut_tab(mode, "☣️ ")

    tabs_html.append("</div>")
    return (
        f'<div class="summary-card">'
        f'<div class="summary-title">Performance Executive Summary</div>'
        f'<div class="summary-subtitle">Предельные показатели по успешным прогонам (PASS) для <b>{dut_name}</b>. '
        f'Для каждого сценария берутся топ-2 результата. Кликните на категорию, чтобы развернуть.</div>'
        f'{"".join(tabs_html)}{"".join(panels_html)}'
        f'<div class="rep-legend">'
        f'<span><i class="rep-swatch" style="background:#eafaf1;"></i>2 прогона, расхождение &lt; 15% (зачтено)</span>'
        f'<span><i class="rep-swatch" style="background:#fef9e7;"></i>2 прогона, расхождение &ge; 15% (разброс)</span>'
        f'<span><i class="rep-swatch" style="background:#ffffff;"></i>1 прогон (без повтора)</span>'
        f'</div></div>'
    )


def write_month_redirect(results_dir, month):
    out_path = os.path.join(results_dir, f'archive_{month.replace("-", "_")}.html')
    target = f'index.html#month={month}'
    html = (
        '<!DOCTYPE html><html lang="ru"><head><meta charset="UTF-8">'
        f'<meta http-equiv="refresh" content="0; url={target}">'
        f'<title>Redirecting to {month}</title>'
        f'<script>window.location.replace("{target}");</script>'
        f'</head><body>Redirecting to <a href="{target}">{month}</a>...</body></html>\n'
    )
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(html)


def run_generator(use_db=True):
    results_dir, logs_dir = get_results_dir(), get_logs_dir()
    Log.info(f"INDEX: Scanning results in {results_dir} (logs: {logs_dir}, use_db={use_db})...")
    runs = get_test_runs_incremental(results_dir, logs_dir, use_db=use_db)
    if not runs:
        Log.warning("INDEX: No test runs found, skipping dashboard generation.")
        return

    by_month = defaultdict(list)
    by_dut = defaultdict(list)
    dut_display_map, dut_type_map, dut_vendor_map = {}, {}, {}
    vendor_display_map = {}
    programs_seen = set()
    js_runs = []

    for r in runs:
        month = r['day_key'][:7]
        r_type = r['meta'].get('type', 'ngfw').lower()
        programs_seen.add(r_type)
        by_month[month].append(r)

        v_name, v_key = None, ''
        dk = r.get('dut_key') or ''
        if dk:
            by_dut[dk].append(r)
            if dk not in dut_display_map:
                dut_display_map[dk] = r['dut_display']
                dut_type_map[dk] = r_type
            if dk != 'calibration':
                v_name, v_key = get_vendor_info(r['dut_display'])
                if v_key:
                    vendor_display_map[v_key] = v_name
                    dut_vendor_map[dk] = v_key

        st_icon = r['meta'].get('status_icon', '⚪')
        st_code = 'ok' if r['meta'].get('is_success') else ('fail' if st_icon == '🔴' else ('deg' if st_icon == '🟡' else 'none'))

        js_runs.append({
            'id': r['dir_name'],
            'day': r['day_key'],
            'day_lbl': r['day_label'],
            'wday': r['weekday'],
            'm': month,
            't': r_type,
            'dk': dk,
            'dd': r.get('dut_display') or '',
            'dn': r['meta'].get('dut_name', ''),
            'vk': v_key,
            'st': st_code,
            'si': st_icon,
            'stxt': r['meta'].get('status_text', ''),
            'sn': r['meta'].get('scenario_name', ''),
            'sec': r['meta'].get('sec_badge', ''),
            'res': r['meta'].get('main_metric', '-'),
            'dur': int(r['meta'].get('duration_sec') or 0),
            'lnk': r.get('links', []),
        })

    sorted_months = sorted(by_month.keys(), reverse=True)
    month_counts = {m: len(by_month[m]) for m in sorted_months}
    sorted_duts = sorted(by_dut.keys(), key=lambda k: dut_display_map[k].lower())
    dut_counts = {d: len(by_dut[d]) for d in sorted_duts}
    real_duts = [k for k in sorted_duts if k != 'calibration']
    sorted_vendors = sorted(vendor_display_map.keys(), key=lambda k: vendor_display_map[k].lower())

    prog_order = ['ngfw', 'anti-ddos']
    sorted_programs = sorted(programs_seen, key=lambda p: (prog_order.index(p) if p in prog_order else 99, p))
    programs_list = [{'key': p, **get_program_info(p)} for p in sorted_programs]
    prog_labels_map = {p['key']: p['label'] for p in programs_list}

    runs_ok = sum(1 for r in js_runs if r['st'] == 'ok')
    runs_fail = sum(1 for r in js_runs if r['st'] == 'fail')
    runs_deg = sum(1 for r in js_runs if r['st'] == 'deg')
    runs_none = sum(1 for r in js_runs if r['st'] == 'none')

    top_dut_key = max(real_duts, key=lambda k: dut_counts[k]) if real_duts else None
    stats = {
        'total_runs': len(js_runs),
        'runs_ok': runs_ok,
        'runs_fail': runs_fail,
        'runs_degraded': runs_deg,
        'runs_none': runs_none,
        'total_programs': len(programs_list),
        'programs_list': " · ".join(p['label'] for p in programs_list),
        'total_months': len(sorted_months),
        'total_duration_fmt': format_human_duration(sum(r['dur'] for r in js_runs)),
        'total_duts': len(real_duts),
        'total_vendors': len(sorted_vendors),
        'max_dut_tests': dut_counts[top_dut_key] if top_dut_key else 0,
        'max_dut_name': dut_display_map[top_dut_key] if top_dut_key else "None",
        'max_dut_count': max((dut_counts[k] for k in real_duts), default=1),
    }

    build_ts = datetime.now().strftime("%Y%m%d%H%M%S")
    generated_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    vendor_logo_map = sync_vendor_logos(results_dir)

    # Единый JSON-датасет для пагинации и мгновенной фильтрации в браузере
    runs_data_path = os.path.join(results_dir, 'runs_data.js')
    with open(runs_data_path, 'w', encoding='utf-8') as f:
        f.write("window.NETSTORM_RUNS = ")
        json.dump(js_runs, f, ensure_ascii=False, separators=(',', ':'))
        f.write(";\n")
    Log.info(f"Generated Runs Dataset: {runs_data_path} ({len(js_runs)} runs)")

    env = Environment(loader=FileSystemLoader(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates')))
    template = env.get_template('index_dashboard.html')
    global_dashboard_html = generate_global_ndr_dashboard(runs, dut_display_map)

    common_ctx = dict(
        generated_ts=generated_ts,
        build_ts=build_ts,
        stats=stats,
        programs_list=programs_list,
        prog_labels_json=json.dumps(prog_labels_map, ensure_ascii=False),
        sorted_vendors=sorted_vendors,
        vendor_display_map=vendor_display_map,
        vendor_logo_map=vendor_logo_map,
        sorted_months=sorted_months,
        month_counts=month_counts,
        sorted_duts=sorted_duts,
        dut_counts=dut_counts,
        dut_display_map=dut_display_map,
        dut_type_map=dut_type_map,
        dut_vendor_map=dut_vendor_map,
    )

    # 1. ГЛАВНАЯ СТРАНИЦА (чистая, все прогоны с пагинацией)
    index_path = os.path.join(results_dir, 'index.html')
    with open(index_path, 'w', encoding='utf-8') as f:
        f.write(template.render(
            **common_ctx,
            is_dut_page=False,
            active_dut_key="",
            global_dashboard_html=global_dashboard_html,
            dut_summary_html="",
        ))
    Log.info(f"Generated Main Dashboard: {index_path}")

    # 2. РЕДИРЕКТЫ ДЛЯ СТАРЫХ ССЫЛОК archive_YYYY_MM.html
    for month in sorted_months:
        write_month_redirect(results_dir, month)
    Log.info(f"Generated {len(sorted_months)} legacy month redirects")

    # 3. СТРАНИЦЫ DUT
    for dut_key in sorted_duts:
        out_path = os.path.join(results_dir, f"dut_{dut_key}.html")
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(template.render(
                **common_ctx,
                is_dut_page=True,
                active_dut_key=dut_key,
                global_dashboard_html="",
                dut_summary_html=generate_dut_summary(by_dut[dut_key], dut_display_map[dut_key]),
            ))
        Log.info(f"Generated DUT Archive: {out_path}")
    
    Log.success(
    f"INDEX: Dashboard rebuild complete "
    f"({len(js_runs)} runs, {len(sorted_duts)} DUTs, {len(sorted_months)} months)"
)

if __name__ == '__main__':
    if '--generate' in sys.argv:
        run_generator(use_db=('--no-db' not in sys.argv))
    else:
        Log.warning("INDEX: Use --generate flag to build the dashboard.")