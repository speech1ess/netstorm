#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import re
import os
import shutil
import json
import sys
from datetime import datetime, timedelta

# Гарантируем, что пакет tools доступен для импорта
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pmi_logger import Log
from reporting.strategies.base_strategy import BaseReportStrategy
from jinja2 import Environment, FileSystemLoader

# Импортируем вынесенные парсеры
from tools.log_parser import parse_trex_log, parse_jmeter_log

# Отрезаем всё, начиная с первой "пробел-скобки" до конца строки
META_TAG_PATTERN = re.compile(r'\s*\(.*$')

class NGFWReportStrategy(BaseReportStrategy):
    """
    Стратегия для отчетов NGFW (Jinja2 Driven, Modular).
    """

    def parse_logs(self):
        data = super().parse_logs()

        malware_logs = set()
        mult_map = {}
        dur_map = {}
        jmeter_map = {}
        hc_map = {}         
        active_log = None   
        tunables_map = {}

        if os.path.exists(self.session_log_path):
            with open(self.session_log_path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    if '-JTARGET_RPS=' in line and '-Jrun_id=' in line:
                        m_rps = re.search(r'-JTARGET_RPS=(\d+)', line)
                        m_id = re.search(r'-Jrun_id=([^\s]+)', line)
                        m_dur = re.search(r'-JDURATION_SEC=(\d+)', line)
                        if m_rps and m_id:
                            j_log = m_id.group(1) + '.log'
                            jmeter_map[j_log] = m_rps.group(1)
                            if m_dur:
                                dur_map[j_log] = int(m_dur.group(1))

                    if 'TRex command generated:' in line:
                        m_cmd = re.search(r'\.py\s+([\d\.]+)\s+(\d+)\s+([^\s{]+)', line)
                        if m_cmd:
                            mult_val = m_cmd.group(1)
                            dur_val = int(m_cmd.group(2))
                            log_base = m_cmd.group(3) + '.log'
                            
                            active_log = log_base
                            mult_map[active_log] = mult_val
                            dur_map[active_log] = dur_val
                            
                            try:
                                json_str_match = re.search(r'(\{.*\})\s*$', line)
                                if json_str_match:
                                    tunables_map[active_log] = json.loads(json_str_match.group(1))
                            except Exception:
                                pass
                            
                            hc_map[active_log] = '<span title="CP & DP OK">✅ Pass</span>'
                            
                            if '"inject_malware": 1' in line and m_cmd:
                                malware_logs.add(active_log)

                    if active_log:
                        if 'WARN_LIMIT' in line and 'Превышен' in line:
                            if 'CP Fail' not in hc_map[active_log] and 'DP Fatal' not in hc_map[active_log]:
                                hc_map[active_log] = '<span title="Data Plane Degraded" style="color:#f39c12; font-weight:bold;">⚠️ Degraded</span>'
                        
                        elif 'Health Check Failed' in line or 'Health Check Error' in line or ('Ping DUT' in line and 'FAILED' in line):
                            hc_map[active_log] = '<span title="Control Plane Dead" style="color:#c0392b; font-weight:bold;">❌ CP Fail</span>'
                        
                        elif 'FATAL:' in line and 'DUT is overwhelmed' in line:
                            hc_map[active_log] = '<span title="Data Plane Overwhelmed" style="color:#e74c3c; font-weight:bold;">💀 DP Fatal</span>'

        for i, it in enumerate(data.get('iterations', [])):
            for a in it.get('actors', []):
                a['is_ips'] = (a['log'] in malware_logs)
                if a['log'] in mult_map:
                    a['mult'] = mult_map[a['log']]
                
                if a['log'] in tunables_map:
                    a['tunables'] = tunables_map[a['log']]
                
                if a['log'] in jmeter_map:
                    a['load'] = jmeter_map[a['log']]
                a['hc_icon'] = hc_map.get(a['log'], '') 
                a['global_label'] = data.get('label', '')
                if a['log'] in dur_map:
                    a['duration'] = dur_map[a['log']]

        return data

    def _load_session_meta(self):
        if hasattr(self, 'session_meta'):
            return self.session_meta

        meta_path = os.path.join(self.logs_root, self.session_id, 'session_meta.json')
        
        self.session_meta = {
            "description": "",
            "dut_label": "Unknown DUT",
            "dut_type": "Unknown",
            "thresholds": {'warn': 0.05, 'fatal': 0.1, 'pdr_stateless': 1.0, 'pdr_stress': 5.0}
        }

        if os.path.exists(meta_path):
            try:
                with open(meta_path, 'r', encoding='utf-8') as f:
                    loaded_meta = json.load(f)
                    self.session_meta.update(loaded_meta)
            except Exception as e:
                Log.error(f"[{self.__class__.__name__}] Failed to parse session_meta.json: {e}")

        return self.session_meta

    def evaluate_metrics(self, data):
        Log.info(f"[{self.__class__.__name__}] Evaluating metrics and copying artifacts...")
        data['eval_meta'] = {'total_rps_accum': 0, 'valid_rps_count': 0, 'total_tests': 0}

        for it in data.get('iterations', []):
            for a in it.get('actors', []):
                data['eval_meta']['total_tests'] += 1
                
                src_log = os.path.join(self.logs_root, self.session_id, a['log'])
                dst_log = os.path.join(self.out_dir, a['log'])
                if os.path.exists(src_log): 
                    shutil.copy2(src_log, dst_log)
                
                if a['tool'] == 'JMETER':
                    base = a['log'].replace('.log', '')
                    for ext in ['.jtl', '_report']:
                        src = os.path.join(self.logs_root, self.session_id, base + ext)
                        dst = os.path.join(self.out_dir, base + ext)
                        if os.path.exists(src):
                            shutil.copy2(src, dst) if os.path.isfile(src) else shutil.copytree(src, dst, dirs_exist_ok=True)

                    stats = parse_jmeter_log(dst_log)
                elif a['tool'] == 'TREX':
                    stats = parse_trex_log(dst_log, self.session_id, self.logs_root, self.out_dir)
                else:
                    stats = {}
                    
                actual_rps = stats.get('rps', 0)
                errors = stats.get('errors', 0)
                total = stats.get('total', 0)
                
                eval_data = self._calculate_status(a, stats, actual_rps, errors, total)
                a['eval'] = eval_data
                a['stats'] = stats

        return data

    def _calculate_status(self, actor, stats, actual_rps, errors, total):
        ev = {'status_txt': 'UNKNOWN', 'status_cls': 'status-fail', 'err_style': 'color:#ccc;'}
        p_name = actor.get('profile', 'unknown')
        global_label = actor.get('global_label', '').upper()
        
        is_baseline = 'BASELINE' in p_name.upper()
        is_ips = actor.get('is_ips', False)
        is_rs_test = '[RS' in global_label

        if is_ips:
            ev['display_name'] = f"{p_name}☣️"
            ev['row_style'] = 'background-color: #fcf3cf;' 
        elif is_baseline:
            ev['display_name'] = f"⭐ <b>{p_name.upper()}</b>"
            ev['row_style'] = 'border-bottom: 3px solid #7f8c8d; background-color: #f8f9fa;'
        else:
            ev['display_name'] = f"{p_name}"
            ev['row_style'] = ""

        meta = self._load_session_meta()
        thresholds = meta.get('thresholds', {})
        warn_limit = float(thresholds.get('warn', 0.05))
        fatal_limit = float(thresholds.get('fatal', 0.1))
        
        pdr_stateless = float(thresholds.get('pdr_stateless', 1.0))
        pdr_stress = float(thresholds.get('pdr_stress', 5.0))
        pdr_stateful = float(thresholds.get('pdr_stateful', 0.01)) 

        ev['hc_icon'] = actor.get('hc_icon', '-')

        def format_pct(pct):
            if pct > 0 and pct < 0.01: return f"{pct:.5f}"
            return f"{pct:.2f}"

        if actor['tool'] == 'JMETER':
            target_load = actor.get('load', '?')
            ev['load_config'] = f"<b>JMETER</b>: {target_load} RPS"
            
            if str(target_load) != '?':
                ev['rps_display'] = f"{actual_rps:,.1f} / {target_load}"
            else:
                ev['rps_display'] = f"{actual_rps:,.1f}"
            
            error_pct = (errors / total * 100.0) if total > 0 else (100.0 if errors > 0 else 0.0)

            if is_rs_test:
                curr_fatal = pdr_stress
                curr_warn = pdr_stress * 0.5
            else:
                curr_fatal = fatal_limit
                curr_warn = warn_limit

            if error_pct >= curr_fatal:
                ev['status_txt'], ev['status_cls'] = "FAIL", "status-fail"
                ev['err_style'], ev['err_display'] = "color:#e74c3c; font-weight:bold;", f"{errors} err ({error_pct:.2f}%)"
                ev['hc_icon'] = '<span title="Background SLA Breached" style="color:#e74c3c; font-weight:bold;">❌ Fail</span>'
            elif error_pct >= curr_warn:
                ev['status_txt'], ev['status_cls'] = "DEGRADED", "status-warning"
                ev['err_style'], ev['err_display'] = "color:#f39c12; font-weight:bold;", f"{errors} err ({error_pct:.2f}%)"
                ev['hc_icon'] = '<span title="Background Degraded" style="color:#f39c12; font-weight:bold;">⚠️ Degraded</span>'
            else:
                ev['status_txt'], ev['status_cls'] = "PASS", "status-pass"
                ev['err_style'], ev['err_display'] = "color:#27ae60; font-weight:bold;", f"{errors} err ({error_pct:.2f}%)"
                ev['hc_icon'] = '<span title="Background Service OK">✅ Pass</span>'

        elif actor['tool'] == 'TREX':
            mult = actor.get('mult', '?')
            is_pps_test = any(k in p_name.lower() for k in ['pps', 'stl', 'flood'])
            unit = "pps" if is_pps_test else "cps"
            
            t_data = actor.get('tunables', {})
            if 'burst_size' in t_data:
                ev['load_config'] = f"TREX: Burst {t_data.get('burst_size')} pkts, Gap {t_data.get('gap_usec')} µs"
            elif 'pps_total' in t_data:
                try:
                    pps_tot = float(t_data['pps_total'])
                    pps_lbl = f"{pps_tot/1e6:g} Mpps" if pps_tot >= 1e6 else f"{pps_tot/1e3:g} Kpps" if pps_tot >= 1e3 else f"{pps_tot:g} pps"
                except (ValueError, TypeError):
                    pps_lbl = str(t_data['pps_total'])
                ev['load_config'] = f"TREX: {pps_lbl} (Wave)"
            else:
                ev['load_config'] = f"TREX: {mult}x1000 {unit}"
            
            is_pfr_test = 'PFR' in global_label or 'PEAK FORWARDING RATE' in global_label
            is_syn_pps_test = ('SYN4_UDP_PPS' in global_label) or ('UDP PPS' in global_label)
            is_attack_profile = (
                ('FLOOD' in p_name.upper() or 'DOS' in p_name.upper() or is_rs_test)
                and not is_pfr_test
                and not is_syn_pps_test
            )

            tx_bw = stats.get('max_tx_bw', '0 bps')
            pps = stats.get('pps', 0)
            rx_pps = stats.get('rx_pps', 0)
            drops = stats.get('astf_drops', 0)
            drop_pct = stats.get('drop_pct', 0.0)
            malware_drops = stats.get('malware_drops', 0)
            malware_tx = stats.get('malware_tx', 0)
            
            if is_pfr_test and rx_pps > 0:
                rx_str = f"{rx_pps/1e6:.2f} Mpps" if rx_pps >= 1e6 else f"{rx_pps/1e3:.2f} Kpps"
                tx_str = f"{pps/1e6:.2f} Mpps" if pps >= 1e6 else f"{pps/1e3:.2f} Kpps"
                ev['rps_display'] = f"RX: {rx_str} (TX: {tx_str})"
            elif is_pps_test:
                pps_str = f"{pps/1e6:.2f} Mpps" if pps >= 1e6 else f"{pps/1e3:.2f} Kpps"
                ev['rps_display'] = pps_str
            else:
                ev['rps_display'] = f"Max TX: {tx_bw}"
            
            lat_ms = stats.get('latency_ms', 0.0)
            ev['response_time'] = f"{lat_ms:.2f} ms" if lat_ms > 0 else "N/A"
            
            if stats.get('max_tx_bps_raw', 0) == 0 and pps == 0 and 'max_cc' not in p_name.lower():
                ev['status_txt'], ev['status_cls'] = "FAIL", "status-fail"
                ev['err_style'] = "color:#e74c3c; font-weight:bold;"
                ev['err_display'] = "No Traffic Generated"
                ev['hc_icon'] = '<span title="Telemetry Missing or TRex Crash">💥 CRASH</span>'
                return ev

            is_stateful_udp = 'astf' in p_name.lower() and 'udp' in p_name.lower()

            if is_pps_test:
                current_fatal_limit = pdr_stress if is_attack_profile else pdr_stateless
                current_warn_limit = current_fatal_limit * 0.5
            elif is_stateful_udp:
                current_fatal_limit = pdr_stateful
                current_warn_limit = current_fatal_limit * 0.5
            else:
                current_fatal_limit = fatal_limit
                current_warn_limit = warn_limit

            if is_attack_profile:
                ev['status_txt'], ev['status_cls'] = "STORM", "status-blocked"
                ev['err_style'] = "color:#8e44ad; font-weight:bold;"
                ev['err_display'] = f"Dropped: {drops} ({format_pct(drop_pct)}%)"
                ev['hc_icon'] = '<span title="Attack / Stress Generator">🗡️ Attacker</span>'
                
            elif 'max_cc' in p_name.lower():
                ts_flows = stats.get('time_series', {}).get('active_flows', [])
                ts_drops = stats.get('time_series', {}).get('drops', [])
                
                real_max_cc = 0
                break_drops = 0
                limit_hit = False
                
                for i in range(len(ts_flows)):
                    c_flows = ts_flows[i]
                    c_drops = ts_drops[i]
                    
                    allowed_drops = max(10, c_flows * (current_fatal_limit / 100.0))
                    if c_drops > allowed_drops:
                        limit_hit = True
                        break_drops = c_drops
                        break
                    
                    if c_flows > real_max_cc: real_max_cc = c_flows
                
                if not limit_hit and ts_drops: break_drops = max(ts_drops)

                cc_formatted = f"{real_max_cc/1e6:.2f}M" if real_max_cc >= 1e6 else f"{real_max_cc:,.0f}".replace(',', ' ')
                ev['real_max_cc'] = real_max_cc
                
                if limit_hit or (real_max_cc == 0):
                    ev['status_txt'], ev['status_cls'] = "LIMIT FOUND", "status-warning" 
                    ev['err_style'] = "color:#8e44ad; font-weight:bold;" 
                    ev['err_display'] = f"Capped at ~{cc_formatted} CC<br><span style='font-size:0.8em; color:#e74c3c;'>Broke at {break_drops} drops</span>"
                    ev['hc_icon'] = '<span title="State Table Exhausted" style="color:#8e44ad; font-weight:bold; font-size:1.1em;">🚧 Exhausted</span>'
                else:
                    ev['status_txt'], ev['status_cls'] = "NOT REACHED", "status-pass" 
                    ev['err_style'] = "color:#27ae60; font-weight:bold;"
                    ev['err_display'] = f"Peak: {cc_formatted} CC<br><span style='font-size:0.8em; color:#7f8c8d;'>Steady State: {break_drops} drops</span>"
                    ev['hc_icon'] = '<span title="Capacity Not Reached" style="color:#27ae60; font-weight:bold; font-size:1.1em;">✅ Stable</span>'
                    
            elif is_pfr_test:
                ev['err_display'] = f"Drops: {drops} ({format_pct(drop_pct)}%)"
                ev['status_txt'], ev['status_cls'] = "LIMIT FOUND", "status-warning"
                ev['err_style'] = "color:#8e44ad; font-weight:bold;"
                ev['hc_icon'] = '<span title="Hardware Limit Reached" style="color:#8e44ad; font-weight:bold;">🚧 Limit Reached</span>'
                
            else:
                if is_ips:
                    malware_pct = (malware_drops / malware_tx * 100.0) if malware_tx > 0 else 0.0
                    ev['err_display'] = (
                        f"Legit Drops: {drops} ({format_pct(drop_pct)}%)<br>"
                        f"<span style='color:#696969; font-size:0.8em; font-style:italic;'>"
                        f"Malware Blocked: {malware_drops} ({malware_pct:.1f}%)</span>"
                    )
                else:
                    ev['err_display'] = f"Drops: {drops} ({format_pct(drop_pct)}%)" 
                
                hc_str = str(ev.get('hc_icon', ''))
                hc_is_fatal = any(k in hc_str for k in ('💀', 'Fatal', 'CP Fail', 'CRASH'))
                hc_is_degraded = ('Degraded' in hc_str or '⚠️' in hc_str)

                if drop_pct >= current_fatal_limit or hc_is_fatal:
                    ev['status_txt'], ev['status_cls'] = ("DoS", "status-fail") if is_pps_test else ("FAIL", "status-fail")
                    ev['err_style'] = "color:#e74c3c; font-weight:bold;"
                    if not hc_is_fatal:
                        ev['hc_icon'] = '<span title="Data Plane Overwhelmed" style="color:#e74c3c; font-weight:bold;">💀 DP Fatal</span>'
                    
                elif drop_pct >= current_warn_limit or hc_is_degraded:
                    ev['status_txt'], ev['status_cls'] = "DEGRADED", "status-warning"
                    ev['err_style'] = "color:#f39c12; font-weight:bold;"
                    if 'Pass' in hc_str: 
                        ev['hc_icon'] = '<span title="Data Plane Degraded" style="color:#f39c12; font-weight:bold;">⚠️ Degraded</span>'                        
                else:
                    if is_ips:
                        if malware_drops > 0:
                            ev['status_txt'], ev['status_cls'] = "SECURED", "status-blocked"
                            ev['err_style'] = "color:#2980b9; font-weight:bold;"
                        else:
                            ev['status_txt'], ev['status_cls'] = "BYPASSED", "status-fail"
                            ev['err_style'] = "color:#e74c3c; font-weight:bold;"
                            ev['hc_icon'] = '<span title="Security Bypass" style="color:#e74c3c; font-weight:bold;">❌ Bypass</span>'
                    else:
                        ev['status_txt'], ev['status_cls'] = "PASS", "status-pass"
                        ev['err_style'] = "color:#27ae60; font-weight:bold;"
                        
        return ev

    def build_render_context(self, data, skip_dut_health=False):
        Log.info(f"[{self.__class__.__name__}] Generating HTML via Jinja2 Template...")

        base_title, base_subtitle = self._format_session_label(data.get('label', ''), data)
        
        is_cc_test = '[SYN6' in str(base_title)
        is_dos_test = 'DOS' in str(base_title).upper() or 'FLOOD' in str(base_title).upper()
        is_stl_test = 'UDP_PPS' in str(base_title) or 'STL' in str(base_title) or is_dos_test
        is_soak_test = '[ST' in str(base_title) or 'Stability' in str(base_title)
        is_pfr_test = 'PFR' in str(base_title).upper() or 'PEAK FORWARDING RATE' in str(data.get('label', '')).upper()
        is_rs_test = '[RS' in str(base_title)
        is_cps_test = '[SYN' in str(base_title) and not is_cc_test and not is_stl_test and not is_soak_test and not is_pfr_test

        if is_cc_test: primary_metric_label = "Max Concurrent Connections"
        elif is_rs_test: primary_metric_label = "Peak Storm Load"
        elif is_pfr_test: primary_metric_label = "Peak Forwarding Rate (RX)"
        elif is_cps_test: primary_metric_label = "Peak Connection Rate"
        elif is_stl_test: primary_metric_label = "Peak Forwarding Rate"
        elif is_soak_test: primary_metric_label = "Average Throughput"
        else: primary_metric_label = "Peak Throughput"

        behavior = data.get('behavior', 'single')
        if len(data.get('iterations', [])) <= 1: behavior = 'single'

        peak_val, soak_total_duration, soak_total_drops, soak_avg_bps, soak_total_flows = 0, 0, 0, 0, 0
        overview_rows, artifacts_data = [], []
        best_pass_row, max_load_found = None, -1
        
        trend_x_target, trend_y_main, trend_y_drops = [], [], []
        matrix_x_iters, matrix_y_bps, matrix_y_drops = [], [], []
        baseline_survived = True
        stress_actor, stress_actor_st = None, {}
        max_pass_val, max_tx_pps, max_pass_bps, max_pass_mult = 0, 0, 0, "N/A"

        for i, it in enumerate(data.get('iterations', [])):
            try:
                duration = int(float(it.get('duration', 60)))
            except (ValueError, TypeError):
                duration = 0
            soak_total_duration += duration
            iter_actors = []
            
            if behavior == 'matrix':
                trex_actor = next((a for a in it.get('actors', []) if a['tool'] == 'TREX'), None)
                if trex_actor:
                    matrix_x_iters.append(f"Config {it['id']}")
                    matrix_y_bps.append(round(trex_actor.get('stats', {}).get('max_tx_bps_raw', 0) / 1e6, 2))
                    matrix_y_drops.append(trex_actor.get('stats', {}).get('astf_drops', 0))

            for j, a in enumerate(it.get('actors', [])):
                st = a.get('stats', {})
                ev = a.get('eval', {})
                status_txt = ev.get('status_txt', '').upper()
                
                # RS: агрессор — TRex, фон (baseline) может быть и JMeter
                if is_rs_test:
                    if a['tool'] == 'TREX' and 'baseline' not in a['profile'].lower():
                        if stress_actor is None or st.get('max_tx_bps_raw', 0) >= stress_actor_st.get('max_tx_bps_raw', 0):
                            stress_actor, stress_actor_st = a, st
                    elif 'baseline' in a['profile'].lower() and status_txt in ['FAIL', 'DEGRADED', 'FATAL']:
                        baseline_survived = False

                if a['tool'] == 'TREX':
                    if is_rs_test: val = st.get('max_tx_bps_raw', 0)
                    elif is_pfr_test: val = st.get('rx_pps', 0) or st.get('pps', 0)
                    elif is_cps_test:
                        try: val = float(a.get('mult', 0)) * 1000
                        except (ValueError, TypeError): val = 0
                    elif is_cc_test: val = ev.get('real_max_cc', 0) or (max(st.get('time_series', {}).get('active_flows', [])) if st.get('time_series', {}).get('active_flows', []) else 0)
                    elif is_stl_test: val = st.get('pps', 0)
                    else: val = st.get('max_tx_bps_raw', 0)
                        
                    if val > peak_val: peak_val = val
                    
                    soak_total_drops += st.get('astf_drops', 0)
                    soak_avg_bps = st.get('max_tx_bps_raw', 0)
                    soak_total_flows += st.get('tx_pkts', 0)

                    # Данные для графика Stepper (Knee Curve)
                    if behavior == 'stepper' and not is_stl_test and not is_soak_test:
                        mult_str = str(a.get('mult', ''))
                        mult = float(mult_str) if mult_str.replace('.', '', 1).isdigit() else 0
                        if is_cps_test or is_cc_test:
                            target_load = int(mult * 1000)
                            trend_x_target.append(f"{target_load} {'CPS' if is_cps_test else 'CC'}")
                        else:
                            target_load = mult
                            trend_x_target.append(f"Mult {target_load}x")

                        drops = st.get('astf_drops', 0)
                        trend_y_drops.append(drops)
                        if is_cps_test:
                            trend_y_main.append(round(max(0, st.get('tx_pkts', 0) - drops) / duration) if duration > 0 else 0)
                        elif is_cc_test:
                            trend_y_main.append(max(0, target_load - drops))
                        else:
                            trend_y_main.append(round(st.get('max_tx_bps_raw', 0) / 1e6, 2))

                    # Данные для Certificate of Performance
                    if not is_rs_test and not is_soak_test and status_txt in ['PASS', 'SECURED', 'LIMIT FOUND', 'NOT REACHED']:
                        if is_pfr_test:
                            v = st.get('rx_pps', 0) or st.get('pps', 0)
                        elif is_stl_test:
                            tx_pkts = st.get('tx_pkts', 0)
                            v = (tx_pkts / duration) if duration > 0 else 0
                        elif is_cps_test or is_cc_test:
                            try: v = float(a.get('mult', 0)) * 1000
                            except (ValueError, TypeError): v = 0
                        else:
                            v = st.get('max_tx_bps_raw', 0)

                        if is_cc_test and ev.get('real_max_cc', 0) > 0:
                            v = ev.get('real_max_cc', 0)

                        if v >= max_pass_val:
                            max_pass_val = v
                            max_pass_mult = str(a.get('mult', '?'))
                            max_tx_pps = v if (is_pfr_test or is_stl_test) else st.get('pps', 0)
                            max_pass_bps = (st.get('rx_bps', 0) or st.get('max_tx_bps_raw', 0)) if is_pfr_test else st.get('max_tx_bps_raw', 0)
                
                row_class = ''
                if status_txt == 'LIMIT FOUND': row_class = 'row-warning'
                elif status_txt in ['FAIL', 'DOS', 'DEGRADED', 'BYPASSED']: row_class = 'row-fail'
                
                rt_display = ev.get('response_time', '-')
                if a['tool'] == 'JMETER' and st.get('avg_rt') != '-':
                    rt_display = f"{st['avg_rt']} ms<br><span style='font-size:0.85em; color:#888;'>(Max: {st['max_rt']})</span>"

                chart_type, chart_x, chart_y1, chart_y2 = None, [], [], []
                lat_avg, jitter, total_drops, max_flows = 0, 0, 0, 0

                if behavior == 'single' and a['tool'] == 'TREX' and not is_soak_test:
                    if st.get('time_series') and len(st['time_series']['time_s']) > 0:
                        chart_type, chart_x, chart_y1, chart_y2 = 'flows', st['time_series']['time_s'], st['time_series']['active_flows'], st['time_series']['drops']
                        max_flows, total_drops = max(chart_y1) if chart_y1 else 0, st.get('astf_drops', 0)
                    elif st.get('chart_data') and st['chart_data'].get('x_usec'):
                        chart_type, chart_x, chart_y1 = 'latency', st['chart_data']['x_usec'], st['chart_data']['y_count']
                        lat_avg, jitter, total_drops = st.get('latency_avg', 0), st.get('jitter', 0), st.get('astf_drops', 0)

                actor_row = {
                    'display_name': ev.get('display_name', ''), 'start_time': a.get('start', it.get('start', '')),
                    'duration': a.get('duration', duration), 'load_config': ev.get('load_config', ''), 'rps_display': ev.get('rps_display', ''),
                    'response_time': rt_display, 'err_style': ev.get('err_style', ''), 'err_display': ev.get('err_display', ''),
                    'status_cls': ev.get('status_cls', ''), 'status_txt': status_txt, 'hc_icon': ev.get('hc_icon', '-'),
                    'row_class': row_class, 'row_style': ev.get('row_style', ''), 'tool': a['tool'], 'log': a['log'],
                    'links': a.get('artifacts', []), 'chart_type': chart_type, 'chart_x': chart_x, 'chart_y1': chart_y1,
                    'chart_y2': chart_y2, 'max_flows': max_flows, 'total_drops': total_drops, 'lat_avg': lat_avg,
                    'jitter': jitter, 'chart_id': a['log'].replace('.log', '')
                }

                # Поиск лучшего PASS напрямую по ссылке на строку (не ломается при >1 акторе в итерации)
                if status_txt in ['PASS', 'SECURED', 'LIMIT FOUND', 'NOT REACHED']:
                    try: current_load = float(a.get('mult') or a.get('load') or 0)
                    except (ValueError, TypeError): current_load = 0
                    if current_load > max_load_found:
                        max_load_found = current_load
                        best_pass_row = actor_row

                iter_actors.append(actor_row)

            artifacts_data.append({'id': it['id'], 'actors': iter_actors})
            overview_rows.extend(iter_actors)

        if best_pass_row is not None and best_pass_row['status_txt'] != 'LIMIT FOUND':
            best_pass_row['row_class'] = 'row-pass'

        if is_rs_test: peak_str = f"{peak_val/1e9:.2f} Gbps" if peak_val >= 1e9 else f"{peak_val/1e6:.2f} Mbps" if peak_val >= 1e6 else f"{peak_val/1e3:.2f} Kbps" if peak_val >= 1e3 else "0 bps"
        elif is_pfr_test: peak_str = f"{peak_val/1e6:.2f} Mpps" if peak_val >= 1e6 else f"{peak_val/1e3:.2f} Kpps"
        elif is_cps_test: peak_str = f"{peak_val:,.0f} CPS".replace(',', ' ')
        elif is_cc_test: peak_str = f"{peak_val:,.0f} CC".replace(',', ' ')
        elif is_stl_test: peak_str = f"{peak_val/1e6:.2f} Mpps" if peak_val >= 1e6 else f"{peak_val/1e3:.2f} Kpps"
        else: peak_str = f"{peak_val/1e9:.2f} Gbps" if peak_val >= 1e9 else f"{peak_val/1e6:.2f} Mbps" if peak_val >= 1e6 else f"{peak_val/1e3:.2f} Kbps" if peak_val >= 1e3 else "0 bps"
        
        if is_rs_test and stress_actor_st.get('pps', 0) > 0:
            rs_pps = stress_actor_st['pps']
            rs_pps_fmt = (
                f"{rs_pps/1e6:.2f} Mpps" if rs_pps >= 1e6
                else f"{rs_pps/1e3:.2f} Kpps" if rs_pps >= 1e3
                else f"{rs_pps:.0f} pps"
            )
            peak_html = (
                f'<span style="color: #333333; font-weight: 800;">{peak_str}</span> '
                f'<span style="font-size: 0.65em; color: #7f8c8d; font-weight: 600; white-space: nowrap;">/ {rs_pps_fmt}</span>'
            )
        else:
            peak_html = f'<span style="color: #333333; font-weight: 800;">{peak_str}</span>'

        all_failed = bool(overview_rows) and best_pass_row is None and any(
            r['status_txt'] in ['FAIL', 'DOS', 'FATAL', 'BYPASSED', 'LEAK'] for r in overview_rows
        )
        all_degraded = bool(overview_rows) and best_pass_row is None and not all_failed and any(
            r['status_txt'] == 'DEGRADED' for r in overview_rows
        )
        peak_color = '#c0392b' if all_failed else ('#b7791f' if all_degraded else '#333333')
        if all_failed:
            primary_metric_label = f"{primary_metric_label} (Fail)"
        elif all_degraded:
            primary_metric_label = f"{primary_metric_label} (Degraded)"

        if is_rs_test and stress_actor_st.get('pps', 0) > 0:
            rs_pps = stress_actor_st['pps']
            rs_pps_fmt = (
                f"{rs_pps/1e6:.2f} Mpps" if rs_pps >= 1e6
                else f"{rs_pps/1e3:.2f} Kpps" if rs_pps >= 1e3
                else f"{rs_pps:.0f} pps"
            )
            peak_html = (
                f'<span style="color: {peak_color}; font-weight: 800;">{peak_str}</span> '
                f'<span style="font-size: 0.65em; color: #7f8c8d; font-weight: 600; white-space: nowrap;">/ {rs_pps_fmt}</span>'
            )
        else:
            peak_html = f'<span style="color: {peak_color}; font-weight: 800;">{peak_str}</span>'
            
        target_health_html = ""
        try:
            from reporting.chart_builder import ChartDataBuilder
            monitor_node = getattr(self, 'config', {}).get('nodes', {}).get('monitor', {})
            vm_ip = monitor_node.get('net', {}).get('ip', '10.207.129.23') 
            vm_url = f"http://{vm_ip}:{monitor_node.get('services', {}).get('victoria_api', {}).get('port', 8428)}"
            zb_url, zb_token, zb_tag = "http://10.207.87.13/", "ba77f0cfabc7f48fc51d354dce3f763a281673a8293f57a9c39ab5a88bcc9c79", "ActiveDUT"

            start_dt = datetime.strptime(f"{self.session_id.split('_')[0]} {data['start']}", "%Y%m%d %H:%M:%S")
            start_ts = int(start_dt.timestamp()) - 30
            days_added = 0
            if hasattr(self, 'session_log_path') and os.path.exists(self.session_log_path):
                with open(self.session_log_path, 'r', encoding='utf-8', errors='ignore') as f:
                    last_t = data['start']
                    for line in f:
                        if len(line) > 8 and line[2] == ':' and line[5] == ':':
                            curr_t = line[:8]
                            if curr_t < last_t and last_t.startswith('23') and curr_t.startswith('00'): days_added += 1
                            last_t = curr_t
            end_ts = int((datetime.strptime(f"{self.session_id.split('_')[0]} {data['end']}", "%Y%m%d %H:%M:%S") + timedelta(days=days_added)).timestamp()) + 30

            builder = ChartDataBuilder(vm_url=vm_url, zabbix_url=zb_url, zabbix_token=zb_token)
            tp_data = builder.build_throughput_chart(self.session_id, start_ts, end_ts)
            fs_data = builder.build_flow_state_chart(self.session_id, start_ts, end_ts)
            zb_data = {} if skip_dut_health else builder.build_target_health_chart(zb_tag, "system.cpu.util", "system.ram.util", start_ts, end_ts)
            
            chart_html = []
            if tp_data["time"] or fs_data["time"]:
                chart_html.append('<div class="iter-card" style="border-top: 4px solid #2980b9;"><div class="iter-header" style="background: #ebf5fb;"><span class="iter-title" style="color: #2980b9;">📊 Traffic & State Dynamics (VictoriaMetrics)</span></div><div class="iter-body" style="display: flex; gap: 20px; flex-wrap: wrap; padding: 20px;">')
                if tp_data["time"]: chart_html.append(f'<div style="flex: 1; min-width: 450px; background: #fff; padding: 15px; border: 1px solid #eee; border-radius: 8px;"><h4 style="text-align: center; color: #34495e; margin: 0 0 10px 0; font-size: 14px;">L2 Throughput Profile</h4><div id="vm-throughput-chart" style="width: 100%; height: 320px;"></div></div>')
                if fs_data["time"]: chart_html.append(f'<div style="flex: 1; min-width: 450px; background: #fff; padding: 15px; border: 1px solid #eee; border-radius: 8px;"><h4 style="text-align: center; color: #34495e; margin: 0 0 10px 0; font-size: 14px;">TCP Flow State Machine</h4><div id="vm-flow-chart" style="width: 100%; height: 320px;"></div></div>')
                chart_html.append("</div></div>")

            zb_series, zb_legend = [], []
            if zb_data.get("time"):
                colors_cpu, colors_ram = ['#e74c3c', '#e67e22', '#f1c40f'], ['#9b59b6', '#3498db', '#2ecc71']
                for idx, (hostname, metrics) in enumerate(zb_data["hosts"].items()):
                    zb_legend.extend([f'{hostname} CPU', f'{hostname} RAM'])
                    zb_series.append({"name": f'{hostname} CPU', "type": "line", "showSymbol": False, "itemStyle": {"color": colors_cpu[idx % len(colors_cpu)]}, "data": metrics["cpu"]})
                    zb_series.append({"name": f'{hostname} RAM', "type": "line", "yAxisIndex": 1, "showSymbol": False, "lineStyle": {"type": "dashed"}, "itemStyle": {"color": colors_ram[idx % len(colors_ram)]}, "data": metrics["ram"]})
                chart_html.append(f'<div class="iter-card" style="border-top: 4px solid #8e44ad; margin-top: 30px;"><div class="iter-header" style="background: #f4ecf7;"><span class="iter-title" style="color: #8e44ad;">🏥 Infrastructure Health (Zabbix: {zb_tag})</span></div><div class="iter-body" style="padding: 20px;"><div id="zb-health-chart" style="width: 100%; height: 320px;"></div></div></div>')

            if chart_html:
                chart_html.append('<script>document.addEventListener("DOMContentLoaded", function() {')
                if tp_data.get("time"): chart_html.append(f"var tpElem = document.getElementById('vm-throughput-chart'); if(tpElem) {{ echarts.init(tpElem).setOption({{ tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'cross' }} }}, legend: {{ data: ['TX (Gbps)', 'RX (Gbps)'], bottom: 5 }}, grid: {{ top: 40, left: 50, right: 20, bottom: 60 }}, xAxis: {{ type: 'category', data: {json.dumps(tp_data['time'])}, axisLabel: {{ formatter: function (v) {{ let d = new Date(parseInt(v)); return d.getHours().toString().padStart(2,'0') + ':' + d.getMinutes().toString().padStart(2,'0'); }} }} }}, yAxis: {{ type: 'value', name: 'Gbps', nameGap: 15 }}, series: [ {{ name: 'TX (Gbps)', type: 'line', showSymbol: false, itemStyle: {{color: '#2ecc71'}}, areaStyle: {{opacity: 0.1}}, data: {json.dumps(tp_data['tx'])} }}, {{ name: 'RX (Gbps)', type: 'line', showSymbol: false, itemStyle: {{color: '#27ae60'}}, data: {json.dumps(tp_data['rx'])} }} ] }}); }}")
                if fs_data.get("time"): chart_html.append(f"var fsElem = document.getElementById('vm-flow-chart'); if(fsElem) {{ echarts.init(fsElem).setOption({{ tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'cross' }} }}, legend: {{ data: ['Active Flows', 'CPS'], bottom: 5 }}, grid: {{ top: 40, left: 75, right: 75, bottom: 60 }}, xAxis: {{ type: 'category', data: {json.dumps(fs_data['time'])}, axisLabel: {{ formatter: function (v) {{ let d = new Date(parseInt(v)); return d.getHours().toString().padStart(2,'0') + ':' + d.getMinutes().toString().padStart(2,'0'); }} }} }}, yAxis: [ {{ type: 'value', name: 'Flows', nameGap: 15, position: 'left', alignTicks: true, axisLine: {{show: true, lineStyle: {{color: '#3498db'}}}} }}, {{ type: 'value', name: 'CPS', nameGap: 15, position: 'right', alignTicks: true, splitLine: {{show: false}}, axisLine: {{show: true, lineStyle: {{color: '#e67e22'}}}} }} ], series: [ {{ name: 'Active Flows', type: 'line', showSymbol: false, itemStyle: {{color: '#3498db'}}, data: {json.dumps(fs_data['active_flows'])} }}, {{ name: 'CPS', type: 'line', yAxisIndex: 1, showSymbol: false, itemStyle: {{color: '#e67e22'}}, data: {json.dumps(fs_data['cps'])} }} ] }}); }}")
                if zb_data.get("time"): chart_html.append(f"var zbElem = document.getElementById('zb-health-chart'); if(zbElem) {{ echarts.init(zbElem).setOption({{ tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'cross' }} }}, legend: {{ data: {json.dumps(zb_legend)}, bottom: 5 }}, grid: {{ top: 40, left: 50, right: 50, bottom: 60 }}, xAxis: {{ type: 'category', data: {json.dumps(zb_data['time'])}, axisLabel: {{ formatter: function (v) {{ let d = new Date(parseInt(v)); return d.getHours().toString().padStart(2,'0') + ':' + d.getMinutes().toString().padStart(2,'0'); }} }} }}, yAxis: [ {{ type: 'value', name: 'CPU %', nameGap: 15, position: 'left', max: 100, axisLine: {{show: true, lineStyle: {{color: '#e74c3c'}}}} }}, {{ type: 'value', name: 'RAM %', nameGap: 15, position: 'right', max: 100, splitLine: {{show: false}}, axisLine: {{show: true, lineStyle: {{color: '#9b59b6'}}}} }} ], series: {json.dumps(zb_series)} }}); }}")
                chart_html.append("});</script>")
                target_health_html = "".join(chart_html)
        except Exception as e:
            Log.error(f"[{self.__class__.__name__}] Не удалось сгенерировать графики: {e}")

        meta = self._load_session_meta()
        thresholds = meta.get('thresholds', {})
        pdr_stress = float(thresholds.get('pdr_stress', 5.0))
        is_stateful_udp_test = 'UDP' in str(base_title).upper() and is_cps_test

        if is_rs_test: warn_val, fatal_val = f"Tolerance (Background): {pdr_stress}%", "(Stress Test)"
        elif is_cc_test: warn_val, fatal_val = "N/A", "(Stress to Failure)"
        elif is_stl_test: warn_val, fatal_val = str(float(thresholds.get('pdr_stateless', 1.0)) * 0.5), str(float(thresholds.get('pdr_stateless', 1.0)))
        elif is_stateful_udp_test: warn_val, fatal_val = str(float(thresholds.get('pdr_stateful', 0.01)) * 0.5), str(float(thresholds.get('pdr_stateful', 0.01)))
        else: warn_val, fatal_val = str(float(thresholds.get('warn', 0.05))), str(float(thresholds.get('fatal', 0.1)))

        total_duration_str = "~"
        try:
            start_dt = datetime.strptime(self.session_id, "%Y%m%d_%H%M%S")
            days_added = 0
            last_t = start_dt.strftime("%H:%M:%S")
            if hasattr(self, 'session_log_path') and os.path.exists(self.session_log_path):
                with open(self.session_log_path, 'r', encoding='utf-8', errors='ignore') as f:
                    for line in f:
                        if len(line) > 8 and line[2] == ':' and line[5] == ':':
                            curr_t = line[:8]
                            if curr_t < last_t and last_t.startswith('23') and curr_t.startswith('00'): days_added += 1
                            last_t = curr_t
            
            end_time = datetime.strptime(data['end'], "%H:%M:%S").time()
            end_dt = datetime.combine(start_dt.date() + timedelta(days=days_added), end_time)
            delta = end_dt - start_dt
            
            hours, remainder = divmod(delta.total_seconds(), 3600)
            minutes, seconds = divmod(remainder, 60)
            if hours > 0: total_duration_str = f"{int(hours)}h {int(minutes)}m {int(seconds)}s"
            elif minutes > 0: total_duration_str = f"{int(minutes)}m {int(seconds)}s"
            else: total_duration_str = f"{int(seconds)}s"
        except Exception: pass
        
        dut_label = meta.get('dut_label')
        description = meta.get('description')
        clean_title = META_TAG_PATTERN.sub('', str(base_title)).strip()
        clean_subtitle = META_TAG_PATTERN.sub('', str(base_subtitle)).strip()

        fancy_title = f"{dut_label} <span style='font-size:0.75em; color:#7f8c8d; font-weight:normal;'>| {clean_subtitle}</span>" if dut_label and dut_label != "Unknown DUT" else clean_title
        fancy_subtitle = f"{clean_title}<br><span style='font-size:0.95em; color:#7f8c8d; margin-top:5px; display:inline-block;'>{description}</span>" if description else clean_title

        rs_storm_details = ""
        rs_pps_str, rs_bps_str, rs_profile_name = "", "", ""
        if is_rs_test and stress_actor:
            rs_profile_name = stress_actor['profile']
            rs_storm_details = "Hardware Buffer Micro-Bursts" if 'microburst' in rs_profile_name.lower() else "Interrupts & Queue Overload Waves" if 'macroburst' in rs_profile_name.lower() else "Volumetric L4 Flood Attack" if 'flood' in rs_profile_name.lower() or 'dos' in rs_profile_name.lower() else "Control Plane Chaos / State Sync" if 'emix' in rs_profile_name.lower() else "Hybrid Stress Test"
            st_pps = stress_actor_st.get('pps', 0)
            st_bps = stress_actor_st.get('max_tx_bps_raw', 0)
            rs_pps_str = f"{st_pps/1e6:.2f} Mpps" if st_pps >= 1e6 else f"{st_pps/1e3:.2f} Kpps"
            rs_bps_str = f"{st_bps/1e9:.2f} Gbps" if st_bps >= 1e9 else f"{st_bps/1e6:.2f} Mbps"

        ndr_title, ndr_primary, ndr_secondary = "", "", ""
        if not is_rs_test and not is_soak_test and max_pass_val > 0:
            if is_pfr_test:
                ndr_title = "Peak Forwarding Rate (RX)"
                ndr_primary = f"{max_tx_pps/1e6:.2f} Mpps" if max_tx_pps >= 1e6 else f"{max_tx_pps/1e3:.2f} Kpps"
                ndr_secondary = f"{max_pass_bps/1e9:.2f} Gbps" if max_pass_bps >= 1e9 else f"{max_pass_bps/1e6:.2f} Mbps"
            elif is_stl_test: ndr_title, ndr_primary, ndr_secondary = "Max Forwarding Rate (PPS)", f"{max_tx_pps/1e6:.2f} Mpps" if max_tx_pps >= 1e6 else f"{max_tx_pps/1e3:.2f} Kpps", f"{max_pass_bps/1e9:.2f} Gbps" if max_pass_bps >= 1e9 else f"{max_pass_bps/1e6:.2f} Mbps"
            elif is_cps_test: ndr_title, ndr_primary, ndr_secondary = "Max Stable Connection Rate", f"{max_pass_val:,.0f} CPS".replace(',', ' '), f"{max_pass_bps/1e6:.2f} Mbps | {max_tx_pps/1e3:.2f} Kpps"
            elif is_cc_test: ndr_title, ndr_primary, ndr_secondary = "Max Concurrent Connections", f"{max_pass_val:,.0f} CC".replace(',', ' '), f"{max_pass_bps/1e6:.2f} Mbps | {max_tx_pps/1e3:.2f} Kpps"
            else: ndr_title, ndr_primary, ndr_secondary = "Validated Non-Drop Rate (NDR)", f"{max_pass_val/1e9:.2f} Gbps" if max_pass_val >= 1e9 else f"{max_pass_val/1e6:.2f} Mbps" if max_pass_val >= 1e6 else "0 bps", f"{max_tx_pps/1e6:.2f} Mpps" if max_tx_pps >= 1e6 else f"{max_tx_pps/1e3:.2f} Kpps" if max_tx_pps >= 1e3 else "0 pps"

        if trend_y_main:
            max_y_idx = trend_y_main.index(max(trend_y_main))
            knee_x = trend_x_target[max_y_idx]
            peak_val_str = f"{max(trend_y_main):,.0f}".replace(',', ' ') if (is_cps_test or is_cc_test) else f"{max(trend_y_main)}"
        else:
            knee_x = ""
            peak_val_str = ""

        ctx = dict(
            session_id=self.session_id, 
            title_html=fancy_title, 
            subtitle_html=fancy_subtitle,
            start_time=data['start'], 
            total_duration=total_duration_str,
            run_count=len(data.get('iterations', [])), 
            total_tests=data.get('eval_meta', {}).get('total_tests', 0),
            peak_label=primary_metric_label,
            peak_bw=peak_html, 
            warn_limit=warn_val, 
            fatal_limit=fatal_val,
            
            behavior=behavior,
            is_soak_test=is_soak_test,
            is_stl_test=is_stl_test,
            is_rs_test=is_rs_test,
            session_has_dos=any(r['status_txt'] in ['DOS', 'FATAL', 'FAIL'] for r in overview_rows),
            
            uptime_str=f"{soak_total_duration // 3600}h {(soak_total_duration % 3600) // 60}m" if soak_total_duration >= 3600 else f"{(soak_total_duration % 3600) // 60}m",
            throughput_str=f"{soak_avg_bps/1e9:.2f} Gbps" if soak_avg_bps >= 1e9 else f"{soak_avg_bps/1e6:.2f} Mbps",
            soak_total_drops=soak_total_drops,
            soak_total_flows=soak_total_flows,

            stepper_chart_title="📈 График деградации (Connection Rate)" if is_cps_test else "📈 График деградации (Concurrent Connections)" if is_cc_test else "📈 График деградации пропускной способности (Knee Curve)",
            stepper_y1_name="CPS" if is_cps_test else "CC" if is_cc_test else "Mbps",
            stepper_y1_series="Achieved CPS" if is_cps_test else "Active Conns" if is_cc_test else "Throughput (Mbps)",
            stepper_x_data=trend_x_target,
            stepper_y_main=trend_y_main,
            stepper_y_drops=trend_y_drops,
            stepper_knee_x=knee_x,
            stepper_peak_val=peak_val_str,

            baseline_survived=baseline_survived,
            rs_storm_details=rs_storm_details,
            rs_bps_str=rs_bps_str,
            rs_pps_str=rs_pps_str,
            rs_profile_name=rs_profile_name,

            max_pass_val=max_pass_val,
            search_type="Continuous Sweep (PFR)" if is_pfr_test else "Smart-Stepper Search" if behavior == 'stepper' else "RFC 2544 / Binary Search",
            ndr_title=ndr_title,
            ndr_primary=ndr_primary,
            ndr_secondary=ndr_secondary,
            max_pass_mult=max_pass_mult,

            matrix_x_iters=matrix_x_iters,
            matrix_y_bps=matrix_y_bps,
            matrix_y_drops=matrix_y_drops,
            
            overview_rows=overview_rows,
            artifacts=artifacts_data,
            chart_html=target_health_html,
            log_content=self._read_and_clean_session_log(self.session_log_path),
            
            gen_date=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )
        ctx.update({
            'is_cc_test': is_cc_test,
            'is_cps_test': is_cps_test,
            'is_pfr_test': is_pfr_test,
            'clean_title': clean_title,
            'clean_subtitle': clean_subtitle,
            'peak_str': peak_str,
            'max_pass_bps': max_pass_bps,
            'max_tx_pps': max_tx_pps,
            'strategy_kind': 'NGFW',
        })
        return ctx

    def render_html(self, data):
        ctx = self.build_render_context(data, skip_dut_health=False)
        template_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates')
        env = Environment(loader=FileSystemLoader(template_dir))
        template = env.get_template('ngfw_report.html')
        return template.render(**ctx)
