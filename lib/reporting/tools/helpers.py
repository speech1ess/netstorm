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

# ─────────────────────────────────────────────────────────────
# DEPENDENCIES (Safe Imports)
# ─────────────────────────────────────────────────────────────
# Так как мы теперь в подпапке tools/, нужно добавить родительскую директорию (lib/) в sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

try:
    from shared import SharedConfig
    from pmi_logger import Log
except ImportError:
    SharedConfig = None
    Log = None

def log_info(msg):
    if Log: Log.info(f"INDEX: {msg}")
    else: print(f"INDEX: {msg}")

def log_error(msg):
    if Log: Log.error(f"INDEX: {msg}")
    else: print(f"INDEX ERROR: {msg}")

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