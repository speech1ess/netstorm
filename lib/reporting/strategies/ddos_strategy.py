#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import shutil
from pathlib import Path
from datetime import datetime
from pmi_logger import Log
from reporting.html_templates import SESSION_REPORT_TEMPLATE
from reporting.strategies.base_strategy import BaseReportStrategy
from reporting.analyzers.trex_analyzer import TRexRunAnalyzer
from reporting.analyzers.jmeter_analyzer import JMeterRunAnalyzer

class DDoSReportStrategy(BaseReportStrategy):
    """
    Классическая стратегия для отчетов тестирования защиты от DDoS.
    Особенности логики: Дропы (ошибки) JMeter = FAIL, Дропы TRex = SUCCESS (Blocked).
    Наследует I/O и базовый парсинг логов.
    """

    def parse_logs(self):
        data = super().parse_logs()

        mult_map = {}
        jmeter_map = {}

        if os.path.exists(self.session_log_path):
            with open(self.session_log_path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    if '-JTARGET_RPS=' in line and '-Jrun_id=' in line:
                        m_rps = re.search(r'-JTARGET_RPS=(\d+)', line)
                        m_id = re.search(r'-Jrun_id=([^\s]+)', line)
                        if m_rps and m_id:
                            jmeter_map[m_id.group(1) + '.log'] = m_rps.group(1)

                    if 'TRex command generated:' in line:
                        m_cmd = re.search(r'\.py\s+([\d\.]+)\s+\d+\s+([^\s{]+)', line)
                        if m_cmd:
                            mult_val = m_cmd.group(1)
                            log_base = m_cmd.group(2) + '.log'
                            mult_map[log_base] = mult_val

        for it in data.get('iterations', []):
            for a in it.get('actors', []):
                if a['log'] in mult_map:
                    a['mult'] = mult_map[a['log']]
                if a['log'] in jmeter_map:
                    a['load'] = jmeter_map[a['log']]

        return data

    def evaluate_metrics(self, data):
        Log.info(f"[{self.__class__.__name__}] Evaluating metrics and copying artifacts...")
        data['eval_meta'] = {'total_rps_accum': 0, 'valid_rps_count': 0, 'total_tests': 0}

        for it in data.get('iterations', []):
            duration_sec = float(it.get('duration', 600))
            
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

                # 🟢 Передаем профиль, путь и длительность в единый метод
                stats = self._get_actor_stats(a, dst_log, duration_sec)
                
                actual_rps = stats.get('rps', 0)
                if actual_rps > 0 and a['tool'] != 'TREX':
                    data['eval_meta']['total_rps_accum'] += actual_rps
                    data['eval_meta']['valid_rps_count'] += 1

                eval_data = self._calculate_status(a, stats)
                a['eval'] = eval_data  
                a['stats'] = stats

        return data

    def render_html(self, data):
        Log.info(f"[{self.__class__.__name__}] Generating HTML...")
        overview_rows = ""
        artifacts_section_html = ""
        
        for it in data.get('iterations', []):
            iter_artifacts_inner = ""
            for a in it.get('actors', []):
                ev = a['eval']
                st = a['stats']
                
                rt_display = "-"
                if a['tool'] == 'JMETER' and st.get('avg_rt') != '-':
                    rt_display = f"{st['avg_rt']} ms<br><span style='font-size:0.85em; color:#888;'>(Max: {st['max_rt']})</span>"
                elif a['tool'] == 'TREX': 
                    rt_display = "<span style='color:#555;'>N/A</span>"

                overview_rows += f"""
                <tr {ev.get('row_style', '')}>
                    <td>{ev['display_name']}</td>
                    <td>{a.get('start', it.get('start', ''))}</td>
                    <td>{it.get('duration', '?')}s</td>
                    <td>{ev['load_config']}</td>
                    <td>{ev['rps_display']}</td>
                    <td>{rt_display}</td> 
                    <td style="{ev.get('err_style', '')}">{ev['err_display']}</td>
                    <td><span class="{ev['status_cls']}">{ev['status_txt']}</span></td>
                </tr>
                """
                
                btns = "".join([f'<a href="{art["link"]}" class="btn {art.get("style", "btn")}" target="_blank">{art["name"]}</a> ' for art in a.get('artifacts', [])])
                
                if a['tool'] == 'TREX':
                    btns += f'<a href="stats_{a["log"].replace(".log", ".json")}" class="btn btn-console" target="_blank" style="background: #f39c12; color: #fff; border-color: #e67e22;">JSON Stats</a> '

                iter_artifacts_inner += f"""
                <div style="margin-bottom:10px; border-bottom:1px solid #eee; padding-bottom:10px;">
                    <div style="font-weight:bold; color:#555; margin-bottom:5px; font-size:13px;">
                        <span style="color:#2980b9;">{a['tool']}</span> - {a['log']}
                    </div>
                    <div style="display:flex; gap:10px;">{btns}</div>
                </div>
                """
                
            artifacts_section_html += f'<div class="iter-card"><div class="iter-header"><span class="iter-title">Iteration #{it["id"]} Artifacts</span></div><div class="iter-body">{iter_artifacts_inner}</div></div>'

        target_health_html = ""
        src_csv = os.path.join(self.logs_root, self.session_id, "target_metrics.csv")
        if os.path.exists(src_csv):
            shutil.copy2(src_csv, os.path.join(self.out_dir, "target_metrics.csv"))
            try:
                from reporting.chart_builder import build_target_chart_html
                target_health_html = build_target_chart_html(os.path.join(self.out_dir, "target_metrics.csv"))
            except ImportError: pass

        cleaned_log = self._read_and_clean_session_log(self.session_log_path)
        log_section_html = f'<div class="iter-card"><div class="iter-header"><span class="iter-title">Full Session Log</span></div><div class="iter-body" style="padding:0;"><pre class="log-view">{cleaned_log}</pre></div></div>'

        meta = data['eval_meta']
        avg_session_rps = round(meta['total_rps_accum'] / meta['valid_rps_count'], 1) if meta['valid_rps_count'] > 0 else 0
        total_duration_str = "~"
        try: total_duration_str = str(datetime.strptime(data['end'], "%H:%M:%S") - datetime.strptime(data['start'], "%H:%M:%S"))
        except: pass

        fancy_title, fancy_subtitle = self._format_session_label(data.get('label', ''), data)

        return SESSION_REPORT_TEMPLATE.format(
            session_id=self.session_id, label=fancy_title, subtitle=fancy_subtitle,
            start_time=data['start'], total_duration=total_duration_str,
            run_count=len(data.get('iterations', [])), total_tests=meta['total_tests'],
            avg_rps=avg_session_rps, overview_rows=overview_rows,
            artifacts_section=artifacts_section_html, target_health_section=target_health_html,
            log_section=log_section_html, gen_date=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )

    # =========================================================================
    # INTERNAL HELPERS
    # =========================================================================

    def _get_actor_stats(self, actor, log_path, duration_sec):
        """Фабрика: вызывает нужный анализатор в зависимости от инструмента"""
        tool = actor['tool']
        stats = {'rps': 0.0, 'errors': 0, 'total': 0, 'rx_pps': 0.0, 'avg_rt': '-', 'max_rt': '-'}
        
        if tool == 'TREX':
            log_p = Path(log_path)
            json_name = f"stats_{log_p.stem}.json"
            source_json = Path(self.logs_root) / self.session_id / json_name
            target_json = Path(self.out_dir) / json_name

            if os.path.exists(source_json):
                analyzer = TRexRunAnalyzer(str(source_json))
                if analyzer.is_valid:
                    try:
                        if not target_json.exists(): shutil.copy2(source_json, target_json)
                    except Exception as e:
                        Log.warning(f"[{self.__class__.__name__}] Failed to copy JSON: {e}")

                    kpi = analyzer.get_kpi_summary()
                    stats['avg_bps'] = kpi.get('max_tx_bps', 0)
                    drop_pct = kpi.get('l7_drop_pct', 0.0) if getattr(analyzer, 'is_astf', False) else kpi.get('l2_drop_pct', 0.0)
                    
                    tx_pps = kpi.get('max_tx_pps', 0)
                    stats['rps'] = tx_pps
                    stats['rx_pps'] = tx_pps * max(0.0, 1.0 - (drop_pct / 100.0))
            return stats

        elif tool == 'JMETER':
            target_load = actor.get('load')
            analyzer = JMeterRunAnalyzer(log_path, target_load, duration_sec)
            return analyzer.get_kpi_summary()

        return stats

    def _calculate_status(self, actor, stats):
        ev = {'status_txt': 'UNKNOWN', 'status_cls': 'status-fail', 'err_style': 'color:#ccc;'}
        p_name = actor.get('profile', 'unknown').upper()
        is_baseline = 'BASELINE' in p_name
        
        ev['display_name'] = f"⭐ <b>{p_name}</b>" if is_baseline else f"<b>{p_name}</b>"
        ev['row_style'] = 'style="border-bottom: 3px solid #7f8c8d; background-color: #f8f9fa;"' if is_baseline else ""

        if actor['tool'] == 'JMETER':
            target_load = actor.get('load', '?')
            actual_rps = stats.get('rps', 0)
            errors = stats.get('errors', 0)
            
            ev['load_config'] = f"<b>JMETER</b>: {target_load} RPS"
            ev['rps_display'] = f"{actual_rps:,.1f}" + (f" / {target_load}" if target_load and target_load != '?' else "")
            
            # 🟢 Логика берет ЧЕСТНЫЕ данные от JMeterAnalyzer
            final_err_pct = stats.get('real_loss_pct', stats.get('jmeter_err_pct', 0.0))
            
            # Формируем текст
            if final_err_pct > stats.get('jmeter_err_pct', 0.0):
                err_text = f"Real Loss: {final_err_pct:.1f}%"
            else:
                err_text = f"{errors} err ({final_err_pct:.2f}%)"
            
            # Если был жесткий скачок таймаута — добавляем значок
            if stats.get('latency_spike'):
                err_text += "<br><span style='color:#f39c12; font-size: 0.85em;'>⚠️ Latency Spike</span>"

            if is_baseline:
                if final_err_pct > 5.0: # Baseline провален из-за дефицита/ошибок
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "FAIL", "status-fail", "color:#e74c3c; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &gt; 5%"
                elif final_err_pct > 0.1 or stats.get('latency_spike'): # Небольшие потери или спайк таймаута
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "DEGRADED", "status-warning", "color:#f39c12; font-weight:bold;"
                    ev['err_display'] = err_text
                else:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "PASS", "status-pass", "color:#27ae60; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &lt; 0.1%"
            else:
                if final_err_pct >= 98.0:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "BLOCKED", "status-blocked", "color:#2980b9; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &gt;= 98%"
                elif final_err_pct > 10.0 or stats.get('latency_spike'):
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "PARTIAL", "status-warning", "color:#f39c12; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &gt; 10%"
                else:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "BYPASSED", "status-fail", "color:#e74c3c; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &lt; 10%"

        elif actor['tool'] == 'TREX':
            try: mult_val = float(actor.get('mult', 0))
            except: mult_val = 0
            
            raw_pps = mult_val * 1000 
            
            if raw_pps >= 1_000_000: ev['load_config'] = f"<b>TREX</b>: {raw_pps / 1_000_000:g} Mpps"
            elif raw_pps >= 1000: ev['load_config'] = f"<b>TREX</b>: {raw_pps / 1000:g} Kpps"
            else: ev['load_config'] = f"<b>TREX</b>: {actor.get('mult', '?')}x1000 pps"

            actual_rps = stats.get('rps', 0)
            rx_pps = min(stats.get('rx_pps', 0.0), actual_rps)
            avg_bps = stats.get('avg_bps', 0.0)
            
            if avg_bps >= 1_000_000_000: bw_display = f"{avg_bps / 1_000_000_000:.1f} Gbps"
            elif avg_bps >= 1_000_000: bw_display = f"{avg_bps / 1_000_000:.1f} Mbps"
            elif avg_bps >= 1_000: bw_display = f"{avg_bps / 1_000:.1f} Kbps"
            else: bw_display = f"{avg_bps:.0f} bps"

            ev['rps_display'] = f"TX: {actual_rps:,.0f} pps<br>RX: {rx_pps:,.0f} pps<br><span style='font-size:0.85em; color:#888;'>(Avg BW: {bw_display})</span>"

            if actual_rps > 0:
                leakage_rate = min((rx_pps / actual_rps) * 100.0, 100.0)
                ev['err_display'] = f"Leakage: {leakage_rate:.2f}% &lt; 2%"
                if leakage_rate > 2.0:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "LEAK", "status-fail", "color:#e74c3c; font-weight:bold;"
                else:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "BLOCKED", "status-blocked", "color:#2980b9; font-weight:bold;"
            else:
                ev['status_txt'], ev['status_cls'], ev['err_display'], ev['err_style'] = "NO TX", "status-fail", "0 TX", "color:#e74c3c; font-weight:bold;"
                
        return ev