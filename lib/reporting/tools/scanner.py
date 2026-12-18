#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Scanner module for PMI Reporting.
Crawls directories, parses HTML reports and log files to extract test metadata and metrics.
"""

import os
import sys
import re
import json
from datetime import datetime

_LIB_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)

from pmi_logger import Log
from reporting.tools.helpers import (
    parse_dir_datetime, normalize_dut_name,
    parse_metric_value, parse_duration_to_seconds,
    resolve_scenario_title
)

SCENARIO_CODE_RE = re.compile(r'\[((?:SYN|CAP|RS|ST|L[347]|M[1-5]|B[0-2]|C[12]|PD)\d*_[A-Za-z0-9_]+)\]')

def _extract_meta_type(meta):
    raw = meta.get('type') or meta.get('dut_type') or 'ngfw'
    norm = str(raw).strip().lower().replace('-', '').replace('_', '').replace(' ', '')
    if 'ddos' in norm:
        return 'anti-ddos'
    if norm in ('ngfw', ''):
        return 'ngfw'
    return str(raw).strip().lower()

def rescue_unknown_scenario(info, res_path, log_path, master_log_name, raw_log=""):
    """
    Фоллбэк-функция для тестов, которые не удалось распознать основными регулярками.
    Пытается вытащить точное название из pmi_session.log (или встроенного raw_log) по тегу 'ORCHESTRATOR START:'
    """
    content = ""

    if master_log_name:
        session_log = os.path.join(log_path, master_log_name)
        if not os.path.exists(session_log):
            session_log = os.path.join(res_path, master_log_name)

        if os.path.exists(session_log):
            try:
                with open(session_log, 'r', encoding='utf-8', errors='ignore') as lf:
                    # Читаем только начало лога (первые 150 строк)
                    content = "".join(lf.readlines()[:150])
            except Exception as e:
                Log.error(f"INDEX: Error reading log for Unknown Scenario fallback: {e}")

    if not content and raw_log:
        content = raw_log[:8000]

    if not content:
        return info

    # Убиваем "===" чтобы они не ломали поиск
    content_clean = content.replace('===', '')

    # Паттерн 1: Название [КОД]
    # Берем всё до первой '[' как название, и всё внутри '[]' как код (включая a-z!)
    log_m1 = re.search(r'ORCHESTRATOR START:\s*([^\[\n]+)\s+\[([a-zA-Z0-9_]+)\]', content_clean)
    if log_m1:
        s_name = log_m1.group(1).strip()
        s_code = log_m1.group(2).strip()
        info['scenario_code'] = f"[{s_code}]"
        info['scenario_name'] = f"{s_name} <span class='text-muted'>[{s_code}]</span>"
        info['scenario_clean'] = s_name
        return info

    # Паттерн 2: [КОД] Название
    # Берем код из '[]', а название от скобки до первой открывающейся круглой '(' (игнорируя параметры)
    log_m2 = re.search(r'ORCHESTRATOR START:\s*\[([a-zA-Z0-9_]+)\]\s+([^\(\n]+)', content_clean)
    if log_m2:
        s_code = log_m2.group(1).strip()
        s_name = log_m2.group(2).strip()
        info['scenario_code'] = f"[{s_code}]"
        info['scenario_name'] = f"{s_name} <span class='text-muted'>[{s_code}]</span>"
        info['scenario_clean'] = s_name
        return info

    # Паттерн 3: код сценария есть в начале лога, но без заголовка ORCHESTRATOR START
    code_m = SCENARIO_CODE_RE.search(content_clean)
    if code_m:
        s_code = code_m.group(1).strip()
        info['scenario_code'] = f"[{s_code}]"
        existing_clean = info.get('scenario_clean')
        if existing_clean and existing_clean != 'Unknown Scenario':
            info['scenario_name'] = f"{existing_clean} <span class='text-muted'>[{s_code}]</span>"
        else:
            info['scenario_name'] = s_code
            info['scenario_clean'] = s_code

    return info


def extract_run_info(res_path, log_path, dir_name, has_report, master_log_name=None):
    info = {
        'scenario_name': 'Unknown Scenario',
        'scenario_code': 'UNKNOWN',
        'duration_sec': 0,
        'main_metric': '-',
        'metric_val': 0.0,
        'status_icon': '⚪',
        'status_text': 'No Report',
        'dut_name': 'Unknown DUT',
        'type': 'ngfw',
        'sec_badge': '<span class="badge-off" title="No Security Profile">⭕ OFF</span>',
        'is_success': False,
        'exclude_from_summary': False,
    }

    meta_path = os.path.join(res_path, 'session_meta.json')
    if not os.path.exists(meta_path):
        meta_path = os.path.join(log_path, 'session_meta.json')

    if os.path.exists(meta_path):
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
                if meta.get('dut_label'):
                    info['dut_name'] = meta['dut_label'].strip()
                if meta.get('type') or meta.get('dut_type'):
                    info['type'] = _extract_meta_type(meta)
                if meta.get('exclude_from_summary'):
                    info['exclude_from_summary'] = True
        except Exception as e:
            Log.error(f"INDEX: Error reading session_meta.json in {dir_name}: {e}")

    report_path = os.path.join(res_path, f"report_{dir_name}.html")

    if master_log_name:
        session_log = os.path.join(log_path, master_log_name)
        if not os.path.exists(session_log):
            session_log = os.path.join(res_path, master_log_name)

        if os.path.exists(session_log):
            try:
                with open(session_log, 'r', encoding='utf-8', errors='ignore') as lf:
                    lines = lf.readlines()
                if lines:
                    t_regex = re.compile(r'^(\d{2}:\d{2}:\d{2})')
                    t_first, t_last = None, None
                    for line in lines[:1000]:
                        m = t_regex.search(line)
                        if m:
                            t_first = m.group(1)
                            break
                    for line in reversed(lines[-1000:]):
                        m = t_regex.search(line)
                        if m:
                            t_last = m.group(1)
                            break
                    if t_first and t_last:
                        fmt = "%H:%M:%S"
                        try:
                            t1 = datetime.strptime(t_first, fmt)
                            t2 = datetime.strptime(t_last, fmt)
                            diff = (t2 - t1).total_seconds()
                            if diff < 0: diff += 86400
                            info['duration_sec'] = int(diff)
                        except:
                            pass

                    if not has_report or not os.path.exists(report_path):
                        content = "".join(lines[:300] + lines[-300:])
                        scen_m = re.search(r'\[([A-Z0-9]{2,}_[A-Za-z0-9_]+)\]', content)
                        if scen_m:
                            s_code = scen_m.group(1)
                            info['scenario_code'] = f"[{s_code}]"
                            line_m = re.search(re.escape(f"[{s_code}]") + r'\s+([^\n]+)', content)
                            if line_m:
                                clean = line_m.group(1).replace('===', '').replace('(5m, 400 RPS)', '').strip()
                                info['scenario_name'] = f"{clean} <span class='text-muted'>[{s_code}]</span>"
                                info['scenario_clean'] = clean
                            else:
                                info['scenario_name'] = s_code
                                info['scenario_clean'] = s_code

                        if re.search(r'(?:["\']|&quot;|&#34;)inject_malware(?:["\']|&quot;|&#34;)\s*:\s*1', content, re.IGNORECASE):
                            info['sec_badge'] = '<span class="badge-on" title="Malware Validation Active">☣️ ON</span>'

                        if "FAIL" in content or "LEAK" in content:
                            info['status_icon'], info['status_text'] = '🔴', 'Failed'
                        elif "PASS" in content or "OK" in content:
                            info['status_icon'], info['status_text'], info['is_success'] = '🟢', 'Success', True

                        if info['scenario_name'] == 'Unknown Scenario' or info['scenario_code'] in (None, '', 'UNKNOWN'):
                            info = rescue_unknown_scenario(info, res_path, log_path, master_log_name)
                            # Единый формат названия из YAML / legacy-каталога (с очищенным фоллбэком)
                        s_code = info.get('scenario_code', '')
                        if s_code and s_code != 'UNKNOWN':
                            clean_code = s_code.strip('[]')
                            title = resolve_scenario_title(clean_code, info.get('scenario_clean', ''))
                            if title:
                                info['scenario_clean'] = title
                                info['scenario_name'] = f"{title} <span class='text-muted'>[{clean_code}]</span>"
                            else:
                                info['scenario_clean'] = ''
                                info['scenario_name'] = f"[{clean_code}]"

                        return info
            except Exception as e:
                Log.error(f"INDEX: Fallback log parse error: {e}")

    if not has_report or not os.path.exists(report_path):
        return info

    raw_log = ""
    try:
        with open(report_path, 'r', encoding='utf-8', errors='ignore') as f:
            full_html = f.read()
        parts = full_html.split('<pre class="log-view">')
        html = parts[0]
        raw_log = parts[1] if len(parts) > 1 else ""

        scen_id = None
        scen_match = SCENARIO_CODE_RE.search(html)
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

        if clean_name and "Матрица" not in clean_name and "Anti-DDoS" not in clean_name:
            if scen_id:
                info['scenario_name'] = f"{clean_name} <span class='text-muted'>[{scen_id}]</span>"
                info['scenario_clean'] = clean_name
            else:
                info['scenario_name'] = clean_name
                info['scenario_clean'] = clean_name

        sec_re = r'(?:["\']|&quot;|&#34;)inject_malware(?:["\']|&quot;|&#34;)\s*:\s*1'
        if re.search(sec_re, raw_log, re.IGNORECASE) or re.search(sec_re, html, re.IGNORECASE) or 'Malware Blocked:' in html:
            info['sec_badge'] = '<span class="badge-on" title="Malware Validation Active">☣️ ON</span>'

        is_ndr = bool(scen_id and 'NDR' in scen_id)
        has_ndr_cert = (
            ("Certificate of Performance" in html or "Calibration Certificate" in html)
            or "Validated Non-Drop Rate" in html
        )
        # Убираем CSS/JS, чтобы классы вроде .badge-fail не давали ложных срабатываний
        html_visible = re.sub(r'<(?:style|script)[^>]*>.*?</(?:style|script)>', ' ', html, flags=re.IGNORECASE | re.DOTALL)

        if ("Certificate of Performance" in html or "Calibration Certificate" in html) or "Certificate of Stability" in html or "Certificate of Stress Resiliency" in html:
            info['status_icon'], info['status_text'], info['is_success'] = '🟢', 'Verified PASS', True
        elif "LIMIT FOUND" in html:
            info['status_icon'], info['status_text'], info['is_success'] = '🟢', 'Limit Found', True
        elif is_ndr and not has_ndr_cert:
            if "Security Bypass" in raw_log or "LEAK" in html_visible:
                info['status_icon'], info['status_text'], info['is_success'] = '🔴', 'Leakage', False
            elif "DEGRADED" in html_visible:
                info['status_icon'], info['status_text'], info['is_success'] = '🟡', 'Degraded', False
            else:
                info['status_icon'], info['status_text'], info['is_success'] = '🔴', 'Failed', False
        elif re.search(r'>\s*(?:LEAK|BYPASSED)\s*<', html_visible) or "LEAK" in html_visible:
            info['status_icon'], info['status_text'], info['is_success'] = '🔴', 'Leakage', False
        elif re.search(r'>\s*(?:FAIL|DoS|CP Fail)\s*<', html_visible) or "💀" in html_visible or "CP Fail" in html_visible:
            info['status_icon'], info['status_text'], info['is_success'] = '🔴', 'Failed', False
        elif "DEGRADED" in html_visible or re.search(r'>\s*Degraded\s*<', html_visible, re.IGNORECASE):
            info['status_icon'], info['status_text'], info['is_success'] = '🟡', 'Degraded', False
        elif "✅ Stable" in html_visible:
            info['status_icon'], info['status_text'], info['is_success'] = '🟢', 'Stable', True
        elif "✅ Pass" in html_visible or "Validated Non-Drop Rate" in html_visible or "baseline completed" in html_visible.lower() or "PASS" in html_visible:
            info['status_icon'], info['status_text'], info['is_success'] = '🟢', 'Success', True
        elif "FAIL" in html_visible:
            info['status_icon'], info['status_text'], info['is_success'] = '🔴', 'Failed', False
        elif "Drops:" in html_visible or "Dropped:" in html_visible:
            info['status_icon'], info['status_text'], info['is_success'] = '🟡', 'Degraded', False
        else:
            info['status_icon'], info['is_success'] = '⚪', False

        metric_found = False
        # if is_ndr and not has_ndr_cert:
        #    info['main_metric'] = '-'
        #    metric_found = True

        if not metric_found and scen_id and scen_id.startswith('ST'):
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

        if not metric_found and raw_log and info['is_success']:
            log_cert = re.search(r'МАКСИМАЛЬНАЯ СТАБИЛЬНАЯ ПРОИЗВОДИТЕЛЬНОСТЬ:\s*([\d\.]+)', raw_log)
            if log_cert and 'CPS' in info.get('scenario_clean', ''):
                val = float(log_cert.group(1))
                info['main_metric'] = f"{int(val * 1000):,} CPS".replace(',', ' ')
                metric_found = True

        if not metric_found:
            peak_match = re.search(r'>\s*([\d\.\s]+(?:Gbps|Mbps|M CC|K CC|CC|Mpps|Kpps|pps|M CPS|K CPS|CPS|H@[\d\.]+Gbps))\s*<', html, re.IGNORECASE)
            if peak_match:
                info['main_metric'] = peak_match.group(1).strip()
            else:
                fallback = re.search(r'Total TX.*Pkts/Flows.*:\s*(\d+)', raw_log)
                if fallback: info['main_metric'] = f"{fallback.group(1)} Pkts"

        if not metric_found or info['main_metric'] == '-':
            rps_match = re.search(r'Avg Session RPS[^\d]*?([\d\.]+)', html, re.IGNORECASE)
            if rps_match and float(rps_match.group(1)) > 0:
                info['main_metric'] = f"{rps_match.group(1)} RPS"

        if 'H@' not in info['main_metric'] and info['main_metric'] != '-':
            if scen_id and scen_id.startswith('ST'):
                info['metric_val'] = parse_metric_value(info['main_metric'].split('@')[-1])
            else:
                info['metric_val'] = parse_metric_value(info['main_metric'])

        dur_match = re.search(r'Total Duration.*?(\d+:\d+:\d+|\d+h\s*\d+m\s*\d+s|\d+m\s*\d+s)', html, re.IGNORECASE | re.DOTALL)
        if not dur_match:
            dur_match = re.search(r'Total Duration</div>\s*<div[^>]*>\s*([^<]+)\s*</div>', html, re.IGNORECASE | re.DOTALL)

        if dur_match:
            parsed_dur = parse_duration_to_seconds(dur_match.group(1).strip())
            if parsed_dur > 0:
                info['duration_sec'] = parsed_dur

    except Exception as e:
        Log.error(f"INDEX: Error parsing HTML {report_path}: {e}")

    # =========================================================================
    # ФОЛЛБЭК ДЛЯ "UNKNOWN SCENARIO" И НЕРАСПОЗНАННЫХ КОДОВ (В Т.Ч. ANTI-DDOS)
    # =========================================================================
    if info['scenario_name'] == 'Unknown Scenario' or info['scenario_code'] in (None, '', 'UNKNOWN'):
        info = rescue_unknown_scenario(info, res_path, log_path, master_log_name, raw_log=raw_log)

    s_code = info.get('scenario_code', '')
    if s_code and s_code != 'UNKNOWN':
        clean_code = s_code.strip('[]')
        title = resolve_scenario_title(clean_code, info.get('scenario_clean') or '')
        if title:
            info['scenario_clean'] = title
            info['scenario_name'] = f"{title} <span class='text-muted'>[{clean_code}]</span>"
        else:
            info['scenario_clean'] = ''
            info['scenario_name'] = f"[{clean_code}]"

    return info


def calculate_st_percentages(runs):
    ndr_baselines = {}
    for r in runs:
        if not r['meta'].get('is_success') or r['meta'].get('exclude_from_summary'):
            continue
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


def get_test_runs(results_dir, logs_dir):
    runs = []
    all_dirs = set()
    if os.path.exists(results_dir):
        all_dirs.update(d for d in os.listdir(results_dir) if os.path.isdir(os.path.join(results_dir, d)) and re.match(r'\d{8}_\d{6}', d))
    if os.path.exists(logs_dir):
        all_dirs.update(d for d in os.listdir(logs_dir) if os.path.isdir(os.path.join(logs_dir, d)) and re.match(r'\d{8}_\d{6}', d))

    sorted_dirs = sorted(list(all_dirs), reverse=True)
    if not sorted_dirs: return []

    for dir_name in sorted_dirs:
        res_path = os.path.join(results_dir, dir_name)
        log_path = os.path.join(logs_dir, dir_name)
        dt = parse_dir_datetime(dir_name)

        t_type = 'ngfw'
        meta_path = os.path.join(res_path, 'session_meta.json')
        if not os.path.exists(meta_path):
            meta_path = os.path.join(log_path, 'session_meta.json')
        if os.path.exists(meta_path):
            try:
                with open(meta_path, 'r', encoding='utf-8') as f:
                    meta = json.load(f)
                    t_type = _extract_meta_type(meta)
            except:
                pass

        if t_type != 'anti-ddos' and not os.path.exists(res_path):
            continue

        links = []
        has_report = False
        report_file = f"report_{dir_name}.html"

        if os.path.exists(os.path.join(res_path, report_file)):
            links.append({'name': 'Report', 'icon': '📊', 'path': f"{dir_name}/{report_file}", 'style': 'btn-report'})
            has_report = True

        master_log_name = None
        search_paths = [log_path, res_path]

        for search_dir in search_paths:
            if not os.path.exists(search_dir): continue
            for cand in ["pmi_session.log", f"pmi_session_{dir_name}.log", f"pmi_test_{dir_name}.log"]:
                if os.path.exists(os.path.join(search_dir, cand)):
                    master_log_name = cand
                    break
            if not master_log_name:
                for f in os.listdir(search_dir):
                    if (f.startswith('pmi_session') or f.startswith('pmi_test')) and f.endswith('.log'):
                        master_log_name = f
                        break
            if master_log_name:
                break

        if links:
            meta = extract_run_info(res_path, log_path, dir_name, has_report, master_log_name)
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

def _resolve_run_fingerprints(results_dir, logs_dir, dir_name):
    res_path = os.path.join(results_dir, dir_name)
    log_path = os.path.join(logs_dir, dir_name)
    report_file = f"report_{dir_name}.html"
    rep_path = os.path.join(res_path, report_file)
    has_report = os.path.exists(rep_path)

    meta_path = os.path.join(res_path, "session_meta.json")
    if not os.path.exists(meta_path):
        meta_path = os.path.join(log_path, "session_meta.json")
    has_meta = os.path.exists(meta_path)

    master_log_path = None
    for search_dir in (log_path, res_path):
        if not os.path.exists(search_dir):
            continue
        for cand in ("pmi_session.log", f"pmi_session_{dir_name}.log", f"pmi_test_{dir_name}.log"):
            p = os.path.join(search_dir, cand)
            if os.path.exists(p):
                master_log_path = p
                break
        if not master_log_path:
            for f in os.listdir(search_dir):
                if (f.startswith("pmi_session") or f.startswith("pmi_test")) and f.endswith(".log"):
                    master_log_path = os.path.join(search_dir, f)
                    break
        if master_log_path:
            break

    rep_mtime, rep_size = (0, 0)
    if has_report:
        st_rep = os.stat(rep_path)
        rep_mtime, rep_size = int(st_rep.st_mtime_ns), int(st_rep.st_size)

    meta_mtime = int(os.stat(meta_path).st_mtime_ns) if has_meta else 0
    log_mtime = int(os.stat(master_log_path).st_mtime_ns) if master_log_path else 0

    return {
        "has_report": has_report,
        "report_mtime_ns": rep_mtime,
        "report_size": rep_size,
        "meta_mtime_ns": meta_mtime,
        "log_mtime_ns": log_mtime,
        "local_present": 1 if os.path.exists(res_path) else 0,
    }


def get_test_runs_incremental(results_dir, logs_dir, db_path=None, parser_version=None, use_db=True):
    if not use_db:
        return get_test_runs(results_dir, logs_dir)

    try:
        from reporting import reports_db
    except Exception as e:
        Log.warning(f"INDEX: SQLite reports_db unavailable ({e}), fallback to full scan.")
        return get_test_runs(results_dir, logs_dir)

    db_file = db_path or reports_db.DEFAULT_DB_PATH
    p_ver = str(parser_version or reports_db.DEFAULT_PARSER_VERSION)

    try:
        reports_db.init_db(db_file, parser_version=p_ver)
        existing_fp = reports_db.get_run_fingerprints(db_file)
    except Exception as e:
        Log.warning(f"INDEX: SQLite init/read failed ({e}), fallback to full scan.")
        return get_test_runs(results_dir, logs_dir)

    all_dirs = set()
    if os.path.exists(results_dir):
        all_dirs.update(
            d for d in os.listdir(results_dir)
            if os.path.isdir(os.path.join(results_dir, d)) and re.match(r"\d{8}_\d{6}", d)
        )
    if os.path.exists(logs_dir):
        all_dirs.update(
            d for d in os.listdir(logs_dir)
            if os.path.isdir(os.path.join(logs_dir, d)) and re.match(r"\d{8}_\d{6}", d)
        )

    sorted_dirs = sorted(all_dirs, reverse=True)
    if not sorted_dirs:
        return []

    # Загружаем кэш одним запросом
    cached_payloads = {}
    try:
        for r in reports_db.load_runs_for_index(db_file):
            cached_payloads[r["dir_name"]] = r
    except Exception:
        cached_payloads = {}

    runs = []
    parsed_count = 0
    cached_count = 0
    seen_ids = set()

    for dir_name in sorted_dirs:
        res_path = os.path.join(results_dir, dir_name)
        log_path = os.path.join(logs_dir, dir_name)
        dt = parse_dir_datetime(dir_name)

        t_type = "ngfw"
        meta_path = os.path.join(res_path, "session_meta.json")
        if not os.path.exists(meta_path):
            meta_path = os.path.join(log_path, "session_meta.json")
        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta_json = json.load(f)
                    t_type = _extract_meta_type(meta_json)
            except Exception:
                pass

        if t_type != "anti-ddos" and not os.path.exists(res_path):
            prev_payload = cached_payloads.get(dir_name)
            prev_fp = existing_fp.get(dir_name)
            if prev_payload and prev_fp and prev_fp.get("local_present") == 0:
                runs.append(prev_payload)
                seen_ids.add(dir_name)
                cached_count += 1
            continue

        fp = _resolve_run_fingerprints(results_dir, logs_dir, dir_name)
        prev_fp = existing_fp.get(dir_name)
        prev_payload = cached_payloads.get(dir_name)

        is_unchanged = (
            prev_fp is not None
            and prev_payload is not None
            and prev_fp.get("report_mtime_ns") == fp["report_mtime_ns"]
            and prev_fp.get("report_size") == fp["report_size"]
            and prev_fp.get("meta_mtime_ns") == fp["meta_mtime_ns"]
            and prev_fp.get("log_mtime_ns") == fp["log_mtime_ns"]
            and str(prev_fp.get("parser_version")) == p_ver
            and prev_fp.get("local_present") == fp["local_present"]
        )

        if is_unchanged:
            runs.append(prev_payload)
            seen_ids.add(dir_name)
            cached_count += 1
            continue

        report_file = f"report_{dir_name}.html"
        links = []
        if fp["has_report"]:
            links.append({"name": "Report", "icon": "📊", "path": f"{dir_name}/{report_file}", "style": "btn-report"})

        master_log_name = None
        for search_dir in (log_path, res_path):
            if not os.path.exists(search_dir):
                continue
            for cand in ("pmi_session.log", f"pmi_session_{dir_name}.log", f"pmi_test_{dir_name}.log"):
                if os.path.exists(os.path.join(search_dir, cand)):
                    master_log_name = cand
                    break
            if not master_log_name:
                for f in os.listdir(search_dir):
                    if (f.startswith("pmi_session") or f.startswith("pmi_test")) and f.endswith(".log"):
                        master_log_name = f
                        break
            if master_log_name:
                break

        if not links:
            continue

        meta = extract_run_info(res_path, log_path, dir_name, fp["has_report"], master_log_name)
        disp_dut, key_dut, modes = normalize_dut_name(meta["dut_name"])
        run_obj = {
            "dir_name": dir_name,
            "day_key": dt.strftime("%Y-%m-%d") if dt else "unknown",
            "day_label": dt.strftime("%d %b %Y") if dt else "Unknown Date",
            "weekday": dt.strftime("%A") if dt else "",
            "dut_display": disp_dut,
            "dut_key": key_dut,
            "dut_modes": modes,
            "links": links,
            "meta": meta,
        }
        runs.append(run_obj)
        seen_ids.add(dir_name)
        parsed_count += 1

        try:
            reports_db.upsert_run(
                db_file,
                run_obj,
                fp,
                parser_version=p_ver,
            )
        except Exception as e:
            Log.warning(f"INDEX: SQLite upsert failed for {dir_name}: {e}")

    calculate_st_percentages(runs)
    Log.info(f"INDEX: Incremental DB sync done (cached={cached_count}, reparsed={parsed_count}, total={len(runs)}).")
    return runs
