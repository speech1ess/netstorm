#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Утилиты для низкоуровневого парсинга логов тестирования (JMeter, TRex).
"""

import re
import os
import shutil
from pathlib import Path

# Пытаемся импортировать логгер, если он доступен в контексте
try:
    from pmi_logger import Log
except ImportError:
    import logging
    Log = logging.getLogger('PMI_PARSER')

def parse_trex_log(log_path, session_id, logs_root, out_dir):
    """
    Парсит логи TRex, включая извлечение данных из JSON-отчета анализатора 
    и прямой поиск пикового PPS в текстовом логе.
    """
    from reporting.analyzers.trex_analyzer import TRexRunAnalyzer
    
    stats = {
        'max_tx_bps_raw': 0, 'max_tx_bw': "0 bps", 'pps': 0,
        'rx_pps': 0, 'rx_bps': 0,
        'tx_pkts': 0, 'astf_drops': 0, 'drop_pct': 0.0,
        'malware_tx': 0, 'malware_drops': 0,
        'chart_data': {"x_usec": [], "y_count": []},
        'latency_avg': 0, 'latency_ms': 0, 'jitter': 0,
        'time_series': {'time_s': [], 'active_flows': [], 'drops': []}
    }
    
    log_p = Path(log_path)
    json_name = f"stats_{log_p.stem}.json"
    
    source_json = Path(logs_root) / session_id / json_name
    target_json = Path(out_dir) / json_name

    analyzer = TRexRunAnalyzer(str(source_json))
    
    if analyzer.is_valid:
        try:
            if not target_json.exists():
                shutil.copy2(source_json, target_json)
        except Exception as e:
            Log.warning(f"[LogParser] Failed to copy JSON: {e}")

        kpi = analyzer.get_kpi_summary()
        
        raw_bps = kpi.get('max_tx_bps', 0)
        stats['max_tx_bps_raw'] = raw_bps 
        stats['max_tx_bw'] = f"{raw_bps / 1e9:.2f} Gbps" if raw_bps >= 1e9 else f"{raw_bps / 1e6:.2f} Mbps"
        
        # Ищем пиковые TX и RX прямо в лог-файле TRex (для RS нужен TX, для PFR — RX)
        true_peak_pps = 0.0
        true_peak_rx_pps = 0.0
        true_peak_rx_bps = 0.0
        unit_mult = {'G': 1e9, 'M': 1e6, 'K': 1e3, '': 1.0}
        stl_pattern = re.compile(
            r'STL TRAFFIC\s*\|\s*'
            r'TX:\s*(?P<tx_bw>[\d\.]+)(?P<tx_bw_u>[GMK]?)bps\s*\((?P<tx_p>[\d\.]+)(?P<tx_p_u>[MK]?)pps\)\s*\|\s*'
            r'RX:\s*(?P<rx_bw>[\d\.]+)(?P<rx_bw_u>[GMK]?)bps\s*\((?P<rx_p>[\d\.]+)(?P<rx_p_u>[MK]?)pps\)'
        )
        try:
            with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    if 'STL TRAFFIC' in line:
                        m = stl_pattern.search(line)
                        if m:
                            tx_p = float(m.group('tx_p')) * unit_mult[m.group('tx_p_u')]
                            rx_p = float(m.group('rx_p')) * unit_mult[m.group('rx_p_u')]
                            rx_b = float(m.group('rx_bw')) * unit_mult[m.group('rx_bw_u')]
                            if tx_p > true_peak_pps:
                                true_peak_pps = tx_p
                            if rx_p > true_peak_rx_pps:
                                true_peak_rx_pps = rx_p
                                true_peak_rx_bps = rx_b
        except Exception:
            pass

        stats['pps'] = true_peak_pps if true_peak_pps > 0 else kpi.get('max_tx_pps', 0)
        stats['rx_pps'] = true_peak_rx_pps
        stats['rx_bps'] = true_peak_rx_bps
        
        if getattr(analyzer, 'is_astf', False):
            l2_drop_pct = kpi.get('l2_drop_pct', 0.0)
            l7_drop_pct = kpi.get('l7_drop_pct', 0.0)
            L2_TOLERANCE = 1.0
            
            if l2_drop_pct >= L2_TOLERANCE:
                stats['tx_pkts'] = kpi.get('l2_tx_frames', 0)
                stats['astf_drops'] = kpi.get('l2_drops', 0)
                stats['drop_pct'] = l2_drop_pct
            else:
                stats['tx_pkts'] = kpi.get('l7_tx_flows', 0)
                stats['astf_drops'] = kpi.get('l7_drops', 0)
                stats['drop_pct'] = l7_drop_pct
        else:
            stats['tx_pkts'] = kpi.get('l2_tx_frames', 0)
            stats['astf_drops'] = kpi.get('l2_drops', 0)
            stats['drop_pct'] = kpi.get('l2_drop_pct', 0.0)

        stats['malware_tx'] = kpi.get('malware_sent', 0)
        stats['malware_drops'] = kpi.get('ips_blocks', 0)

        stats['chart_data'] = analyzer.get_latency_series()
        stats['latency_avg'] = kpi.get('avg_latency_ms', 0)
        stats['latency_ms'] = kpi.get('avg_latency_ms', 0) 
        stats['jitter'] = kpi.get('jitter_usec', 0)
        
        if 'max_cc' in str(log_path).lower():
            try:
                with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
                    for line in f:
                        if 'Active Flows:' in line:
                            m = re.search(r'\[\s*(\d+)s\].*?Active Flows:\s*(\d+).*?(?:Total|TCP) Drops:\s*(\d+)', line)
                            if m:
                                stats['time_series']['time_s'].append(int(m.group(1)))
                                stats['time_series']['active_flows'].append(int(m.group(2)))
                                stats['time_series']['drops'].append(int(m.group(3)))
            except Exception:
                pass

    return stats


def parse_jmeter_log(log_path):
    """
    Парсит лог JMeter, извлекая итоговый summary с RPS, задержками и ошибками.
    """
    stats = {'rps': 0.0, 'errors': 0, 'total': 0, 'raw_summary': '-', 'avg_rt': '-', 'max_rt': '-'}
    
    if not os.path.exists(log_path): 
        return stats
        
    try:
        with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                if 'summary =' in line:
                    parts = line.split('summary =')
                    if len(parts) > 1:
                        raw = "summary =" + parts[1]
                        stats['raw_summary'] = raw
                        m = re.search(r'=\s+(?P<rate>[\d\.]+)/s.*Avg:\s+(?P<avg>\d+).*Max:\s+(?P<max>\d+).*Err:\s+(?P<err>\d+)', raw)
                        if m:
                            stats.update({
                                'rps': float(m.group('rate')), 
                                'avg_rt': m.group('avg'), 
                                'max_rt': m.group('max'), 
                                'errors': int(m.group('err'))
                            })
                            try: 
                                stats['total'] = int(parts[1].strip().split()[0])
                            except ValueError: 
                                pass
    except Exception as e:
        Log.warning(f"[LogParser] Failed to parse JMeter log {log_path}: {e}")
        
    return stats