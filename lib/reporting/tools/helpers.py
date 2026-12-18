#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Helper utilities for PMI Reporting.
Contains string parsing, formatting, and path resolution functions.
"""

import os
import re
import sys
from datetime import datetime
from pathlib import Path
try:
    import yaml
except ImportError:
    yaml = None

# ─────────────────────────────────────────────────────────────
# DEPENDENCIES (Safe Imports)
# ─────────────────────────────────────────────────────────────
# Так как мы теперь в подпапке tools/, нужно добавить родительскую директорию (lib/) в sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

try:
    from shared import SharedConfig
except ImportError:
    SharedConfig = None

# ─────────────────────────────────────────────────────────────
# PATHS
# ─────────────────────────────────────────────────────────────
def get_results_dir():
    if SharedConfig: return SharedConfig.get('paths.results', "/opt/pmi/results")
    return "/opt/pmi/results"

def get_logs_dir():
    if SharedConfig: return SharedConfig.get('paths.logs', "/opt/pmi/logs")
    return "/opt/pmi/logs"

# ─────────────────────────────────────────────────────────────
# PARSERS & FORMATTERS
# ─────────────────────────────────────────────────────────────
def parse_dir_datetime(dir_name):
    m = re.match(r'(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})', dir_name)
    if not m: return None
    year, month, day, hour, minute, second = map(int, m.groups())
    return datetime(year, month, day, hour, minute, second)

def normalize_dut_name(raw_name):
    if not raw_name: return None, None, None
    if 'Calibration run' in raw_name:
        m_cal = re.search(r'\[(.+?)\]\s*$', raw_name.strip())
        cal_mode = m_cal.group(1).strip() if m_cal else 'trex100_jm'
        return '--=Calibration run=--', 'calibration', cal_mode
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

# ─────────────────────────────────────────────────────────────
# SCENARIO CATALOG (YAML Source of Truth + Legacy Fallback)
# ─────────────────────────────────────────────────────────────
_SCEN_ID_RE = re.compile(r'^(?:SYN|CAP|RS|ST|L[347]|M[1-5]|B[0-2]|C[12]|PD)\d*_[A-Za-z0-9_]+$')
_SCEN_BRACKET_RE = re.compile(r'\[((?:SYN|CAP|RS|ST|L[347]|M[1-5]|B[0-2]|C[12]|PD)\d*_[A-Za-z0-9_]+)\]')
_HINT_PARENS_RE = re.compile(
    r'\s*\([^()]*?(?:'
    r'\b\d+[kKmM]?\s*(?:->|[-–])\s*\d+[kKmM]?\s*(?:CPS|RPS|Mpps|Kpps|PPS|H|h|m|min)\b'
    r'|\b\d+[kKmM]?\s*(?:CPS|RPS|Mpps|Kpps)\b'
    r'|\b\d+m,\s*\d+\s*RPS\b'
    r')[^()]*\)',
    re.IGNORECASE,
)
_TRAILING_DUR_RE = re.compile(r'\s*:\s*\d+\s*[-–]\s*\d+\s*min\s*$', re.IGNORECASE)

LEGACY_SCENARIO_NAMES = {
    'SYN4_UDP_PPS_STEP': 'UDP PPS Capacity Smart-Stepper Search',
    'SYN4_TCP_BIN':      'TCP CPS Limit Binary Search',
    'CAP3_PD1_NS':       'North-South Degradation Matrix (Perimeter Mix)',
    'CAP4_PD2_WE':       'West-East Degradation Matrix (DataCenter Mix)',
    'PD_NS':             'North-South Degradation Matrix (Perimeter Mix)',
    'C1_UDP_AUTO':       'UDP CPS Capacity Auto Search',
    'C1_TCP_AUTO':       'TCP CPS Capacity Auto Search',
    'C1_UDP_STEP':       'UDP CPS Capacity Stepper Search',
    'C1_BINARY':         'Binary Capacity Search',
    'C2_Max_CC':         'Max Concurrent Connections Limit Search',
    'M5_UDPM_POST_URI':  'Full Stress (Random URI + Resource Exhaustion + Max Bandwidth) + Baseline',
}

_SCENARIO_CATALOG_CACHE = None


def clean_scenario_title(raw_title, code=""):
    if not raw_title:
        return ""
    s = str(raw_title).strip()
    if code:
        c = code.strip('[]')
        s = re.sub(r'\[\s*' + re.escape(c) + r'\s*\]', '', s, flags=re.IGNORECASE)
        s = re.sub(r'^' + re.escape(c) + r'\s*[:\-|]*\s*', '', s, flags=re.IGNORECASE)
    s = s.replace('===', '').strip(' -|:\t\n')
    s = re.sub(r'^[^\wА-Яа-яЁё(]+', '', s).strip()
    while s.endswith(')') and s.count('(') < s.count(')'):
        s = s[:-1].rstrip()
    s = re.sub(r'\(\s*\d+\s*[-–]\s*\d+H\s+([^)]+)\)', r'(\1)', s, flags=re.IGNORECASE)
    s = _HINT_PARENS_RE.sub('', s)
    s = _TRAILING_DUR_RE.sub('', s)
    return re.sub(r'\s+', ' ', s).strip()


def _walk_yaml_scenarios(obj, out):
    if isinstance(obj, dict):
        cid = obj.get('id') or obj.get('code') or obj.get('scenario_id')
        cname = obj.get('name') or obj.get('title') or obj.get('label')
        if isinstance(cid, str) and _SCEN_ID_RE.match(cid.strip()) and isinstance(cname, str):
            t = clean_scenario_title(cname, cid.strip())
            if t:
                out.setdefault(cid.strip(), t)
        elif isinstance(cname, str):
            m = _SCEN_BRACKET_RE.search(cname)
            if m:
                t = clean_scenario_title(cname, m.group(1))
                if t:
                    out.setdefault(m.group(1), t)
        for k, v in obj.items():
            if isinstance(k, str) and _SCEN_ID_RE.match(k.strip()) and isinstance(v, dict):
                vn = v.get('name') or v.get('title') or v.get('label')
                if isinstance(vn, str):
                    t = clean_scenario_title(vn, k.strip())
                    if t:
                        out.setdefault(k.strip(), t)
            _walk_yaml_scenarios(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _walk_yaml_scenarios(item, out)


def get_scenario_catalog():
    global _SCENARIO_CATALOG_CACHE
    if _SCENARIO_CATALOG_CACHE is not None:
        return _SCENARIO_CATALOG_CACHE

    catalog = {}
    if yaml is not None:
        # helpers.py -> tools/ -> reporting/ -> lib/ -> <PMI_ROOT>
        pmi_root = Path(__file__).resolve().parents[3]
        for sub in ('scenarios', 'config', 'configs'):
            root = pmi_root / sub
            if not root.exists():
                continue
            for yp in sorted(root.rglob('*.y*ml')):
                try:
                    data = yaml.safe_load(yp.read_text(encoding='utf-8', errors='ignore'))
                    _walk_yaml_scenarios(data, catalog)
                except Exception:
                    pass

    for code, title in LEGACY_SCENARIO_NAMES.items():
        catalog.setdefault(code, title)

    _SCENARIO_CATALOG_CACHE = catalog
    return catalog


def resolve_scenario_title(scen_code, fallback_clean=""):
    """Возвращает чистое человеческое название сценария по коду (YAML -> Legacy -> очищенный fallback)."""
    code = (scen_code or '').strip('[]')
    if code and code != 'UNKNOWN':
        catalog = get_scenario_catalog()
        if code in catalog:
            return catalog[code]
        # Регистронезависимый поиск на случай разного написания в старых логах
        code_low = code.lower()
        for k, v in catalog.items():
            if k.lower() == code_low:
                return v
    return clean_scenario_title(fallback_clean, code)


def detect_metric_unit(metric_str):
    if not metric_str or metric_str == '-':
        return None
    target = str(metric_str).split('@')[-1].strip().upper()
    if re.search(r'\b(?:GBPS|MBPS|KBPS)\b', target):
        return 'bps'
    if re.search(r'\b(?:MPPS|KPPS|PPS)\b', target):
        return 'pps'
    if re.search(r'\b(?:M\s+CPS|K\s+CPS|CPS)\b', target):
        return 'cps'
    if re.search(r'\b(?:M\s+CC|K\s+CC|CC)\b', target):
        return 'cc'
    if re.search(r'\bRPS\b', target):
        return 'rps'
    if re.search(r'\bPKTS\b', target):
        return 'pkts'
    return None


def get_expected_metric_unit(scen_code):
    c = (scen_code or '').strip('[]').upper()
    if c.startswith(('SYN1_', 'SYN2_', 'SYN3_', 'SYN5_', 'SYN4_TCP_', 'C1_UDP_', 'C1_TCP_')):
        return 'cps'
    if c.startswith('SYN4_UDP_PPS'):
        return 'pps'
    if c in ('SYN6_MAX_CC', 'C2_MAX_CC'):
        return 'cc'
    if c.startswith(('CAP1_', 'CAP2_', 'CAP3_', 'CAP4_', 'PD_', 'ST1_', 'ST2_')):
        return 'bps'
    return None