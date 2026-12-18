#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import shutil
from pathlib import Path
from datetime import datetime
from pmi_logger import Log
from reporting.strategies.base_strategy import BaseReportStrategy
from reporting.analyzers.trex_analyzer import TRexRunAnalyzer
from reporting.analyzers.jmeter_analyzer import JMeterRunAnalyzer

# Отрезаем всё, начиная с первой "пробел-скобки" до конца строки
META_TAG_PATTERN = re.compile(r'\s*\(.*$')


class DDoSReportStrategy(BaseReportStrategy):
    """
    Стратегия для отчетов тестирования защиты от DDoS (Jinja2 Driven).
    Особенности логики: Дропы (ошибки) Baseline JMeter = FAIL, Дропы Attack TRex/JMeter = BLOCKED.
    Наследует I/O, session_meta, подсчёт длительности и опциональную телеметрию от BaseReportStrategy.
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
        data['eval_meta'] = {
            'total_rps_accum': 0.0,
            'valid_rps_count': 0,
            'baseline_rps_accum': 0.0,
            'baseline_rps_count': 0,
            'total_tests': 0
        }

        for it in data.get('iterations', []):
            try:
                duration_sec = float(it.get('duration', 600))
            except (ValueError, TypeError):
                duration_sec = 600.0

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

                stats = self._get_actor_stats(a, dst_log, duration_sec)

                actual_rps = stats.get('rps', 0)
                if actual_rps > 0 and a['tool'] != 'TREX':
                    data['eval_meta']['total_rps_accum'] += actual_rps
                    data['eval_meta']['valid_rps_count'] += 1
                    if 'BASELINE' in a.get('profile', '').upper():
                        data['eval_meta']['baseline_rps_accum'] += actual_rps
                        data['eval_meta']['baseline_rps_count'] += 1

                a['eval'] = self._calculate_status(a, stats)
                a['stats'] = stats

        return data

    def build_render_context(self, data, skip_dut_health=False):
        Log.info(f"[{self.__class__.__name__}] Generating HTML via Jinja2 Template...")

        session_meta = self._load_session_meta()
        thresholds = session_meta.get('thresholds', {})

        overview_rows = []
        artifacts_data = []

        for it in data.get('iterations', []):
            try:
                duration_display = int(float(it.get('duration', 0)))
            except (ValueError, TypeError):
                duration_display = it.get('duration', '?')

            iter_actors = []
            for a in it.get('actors', []):
                ev = a.get('eval', {})
                st = a.get('stats', {})

                rt_display = "-"
                if a['tool'] == 'JMETER' and st.get('avg_rt') != '-':
                    rt_display = f"{st['avg_rt']} ms<br><span style='font-size:0.85em; color:#888;'>(Max: {st['max_rt']})</span>"
                elif a['tool'] == 'TREX':
                    rt_display = "<span style='color:#555;'>N/A</span>"

                json_stats = None
                if a['tool'] == 'TREX':
                    json_name = f"stats_{a['log'].replace('.log', '.json')}"
                    if os.path.exists(os.path.join(self.out_dir, json_name)):
                        json_stats = json_name

                actor_row = {
                    'display_name': ev.get('display_name', a.get('profile', '')),
                    'start_time': a.get('start', it.get('start', '')),
                    'duration': duration_display,
                    'load_config': ev.get('load_config', ''),
                    'rps_display': ev.get('rps_display', ''),
                    'response_time': rt_display,
                    'err_style': ev.get('err_style', ''),
                    'err_display': ev.get('err_display', ''),
                    'status_cls': ev.get('status_cls', ''),
                    'status_txt': ev.get('status_txt', 'UNKNOWN'),
                    'row_class': ev.get('row_class', ''),
                    'row_style': ev.get('row_style', ''),
                    'is_baseline': ev.get('is_baseline', False),
                    'tool': a['tool'],
                    'log': a['log'],
                    'links': a.get('artifacts', []),
                    'json_stats': json_stats,
                    'raw_stats': st,
                    'raw_eval': ev,
                }
                iter_actors.append(actor_row)

            artifacts_data.append({'id': it['id'], 'actors': iter_actors})
            overview_rows.extend(iter_actors)

        # Сохраняем target_metrics.csv как артефакт, если он есть в старых логах
        src_csv = os.path.join(self.logs_root, self.session_id, "target_metrics.csv")
        if os.path.exists(src_csv):
            try:
                shutil.copy2(src_csv, os.path.join(self.out_dir, "target_metrics.csv"))
            except Exception:
                pass

        # Опциональные графики VictoriaMetrics / Zabbix (тихо пропускаются, если данных нет)
        chart_html = self._build_telemetry_charts_html(data, include_zabbix=not skip_dut_health)

        eval_meta = data.get('eval_meta', {})
        if eval_meta.get('baseline_rps_count', 0) > 0:
            avg_session_rps = round(eval_meta['baseline_rps_accum'] / eval_meta['baseline_rps_count'], 1)
        elif eval_meta.get('valid_rps_count', 0) > 0:
            avg_session_rps = round(eval_meta['total_rps_accum'] / eval_meta['valid_rps_count'], 1)
        else:
            avg_session_rps = 0

        total_duration_str = self._calculate_total_duration(data)
        verdict = self._build_verdict(overview_rows, avg_session_rps)

        base_title, base_subtitle = self._format_session_label(data.get('label', ''), data)
        dut_label = session_meta.get('dut_label')
        description = session_meta.get('description')

        if dut_label and dut_label != "Unknown DUT":
            clean_title = META_TAG_PATTERN.sub('', str(base_title)).strip()
            clean_subtitle = META_TAG_PATTERN.sub('', str(base_subtitle)).strip()
            fancy_title = f"{dut_label} <span style='font-size:0.75em; color:#7f8c8d; font-weight:normal;'>| {clean_subtitle or clean_title}</span>"
            fancy_subtitle = f"{clean_title}<br><span style='font-size:0.95em; color:#7f8c8d; margin-top:5px; display:inline-block;'>{description}</span>" if description else clean_title
        else:
            fancy_title = base_title
            fancy_subtitle = base_subtitle

        ctx = dict(
            session_id=self.session_id,
            title_html=fancy_title,
            subtitle_html=fancy_subtitle,
            start_time=data.get('start', '?'),
            total_duration=total_duration_str,
            run_count=len(data.get('iterations', [])),
            total_tests=eval_meta.get('total_tests', 0),
            avg_rps=avg_session_rps,
            thresholds=thresholds,
            overview_rows=overview_rows,
            verdict=verdict,
            chart_html=chart_html,
            artifacts=artifacts_data,
            log_content=self._read_and_clean_session_log(self.session_log_path),
            gen_date=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )
        ctx.update({
            'clean_title': META_TAG_PATTERN.sub('', str(base_title)).strip(),
            'clean_subtitle': META_TAG_PATTERN.sub('', str(base_subtitle)).strip(),
            'strategy_kind': 'Anti-DDoS',
        })
        return ctx

    def render_html(self, data):
        ctx = self.build_render_context(data, skip_dut_health=False)
        env = self._get_jinja_env()
        template = env.get_template('ddos_report.html')
        return template.render(**ctx)

    # =========================================================================
    # INTERNAL HELPERS
    # =========================================================================

    def _get_actor_stats(self, actor, log_path, duration_sec):
        """Фабрика: вызывает нужный анализатор в зависимости от инструмента."""
        tool = actor['tool']
        stats = {'rps': 0.0, 'errors': 0, 'total': 0, 'rx_pps': 0.0, 'avg_bps': 0.0, 'avg_rt': '-', 'max_rt': '-'}

        if tool == 'TREX':
            log_p = Path(log_path)
            json_name = f"stats_{log_p.stem}.json"
            source_json = Path(self.logs_root) / self.session_id / json_name
            target_json = Path(self.out_dir) / json_name

            if os.path.exists(source_json):
                analyzer = TRexRunAnalyzer(str(source_json))
                if analyzer.is_valid:
                    try:
                        if not target_json.exists():
                            shutil.copy2(source_json, target_json)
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
        thresholds = self._load_session_meta().get('thresholds', {})
        baseline_warn = float(thresholds.get('ddos_baseline_warn', 0.1))
        baseline_fail = float(thresholds.get('ddos_baseline_fail', 5.0))
        attack_blocked = float(thresholds.get('ddos_attack_blocked', 98.0))
        attack_partial = float(thresholds.get('ddos_attack_partial', 10.0))
        trex_leak_limit = float(thresholds.get('ddos_trex_leak', 2.0))

        ev = {
            'status_txt': 'UNKNOWN',
            'status_cls': 'status-fail',
            'err_style': 'color:#ccc;',
            'row_class': '',
            'row_style': '',
            'is_baseline': False,
        }
        p_name = actor.get('profile', 'unknown').upper()
        is_baseline = 'BASELINE' in p_name
        ev['is_baseline'] = is_baseline

        ev['display_name'] = f"⭐ <b>{p_name}</b>" if is_baseline else f"<b>{p_name}</b>"
        if is_baseline:
            ev['row_class'] = 'row-baseline'

        if actor['tool'] == 'JMETER':
            target_load = actor.get('load', '?')
            actual_rps = stats.get('rps', 0)
            errors = stats.get('errors', 0)

            ev['load_config'] = f"<b>JMETER</b>: {target_load} RPS"
            ev['rps_display'] = f"{actual_rps:,.1f}" + (f" / {target_load}" if target_load and target_load != '?' else "")

            # Честные потери от JMeterRunAnalyzer (с учётом Thread Starvation)
            final_err_pct = stats.get('real_loss_pct', stats.get('jmeter_err_pct', 0.0))
            ev['loss_pct'] = final_err_pct

            if final_err_pct > stats.get('jmeter_err_pct', 0.0):
                err_text = f"Real Loss: {final_err_pct:.1f}%"
            else:
                err_text = f"{errors} err ({final_err_pct:.2f}%)"

            if stats.get('latency_spike'):
                err_text += "<br><span style='color:#f39c12; font-size: 0.85em;'>⚠️ Latency Spike</span>"

            if is_baseline:
                if final_err_pct > baseline_fail:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "FAIL", "status-fail", "color:#e74c3c; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &gt; {baseline_fail:g}%"
                    ev['row_class'] = 'row-baseline row-fail'
                elif final_err_pct > baseline_warn or stats.get('latency_spike'):
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "DEGRADED", "status-warning", "color:#f39c12; font-weight:bold;"
                    ev['err_display'] = err_text
                    ev['row_class'] = 'row-baseline row-warning'
                else:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "PASS", "status-pass", "color:#27ae60; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &lt;= {baseline_warn:g}%"
                    ev['row_class'] = 'row-baseline row-pass'
            else:
                if final_err_pct >= attack_blocked:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "BLOCKED", "status-blocked", "color:#2980b9; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &gt;= {attack_blocked:g}%"
                elif final_err_pct > attack_partial or stats.get('latency_spike'):
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "PARTIAL", "status-warning", "color:#f39c12; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &gt; {attack_partial:g}%"
                    ev['row_class'] = 'row-warning'
                else:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "BYPASSED", "status-fail", "color:#e74c3c; font-weight:bold;"
                    ev['err_display'] = f"{err_text} &lt;= {attack_partial:g}%"
                    ev['row_class'] = 'row-fail'

        elif actor['tool'] == 'TREX':
            try:
                mult_val = float(actor.get('mult', 0))
            except (ValueError, TypeError):
                mult_val = 0

            raw_pps = mult_val * 1000
            if raw_pps >= 1_000_000:
                ev['load_config'] = f"<b>TREX</b>: {raw_pps / 1_000_000:g} Mpps"
            elif raw_pps >= 1000:
                ev['load_config'] = f"<b>TREX</b>: {raw_pps / 1000:g} Kpps"
            else:
                ev['load_config'] = f"<b>TREX</b>: {actor.get('mult', '?')}x1000 pps"

            actual_rps = stats.get('rps', 0)
            rx_pps = min(stats.get('rx_pps', 0.0), actual_rps)
            avg_bps = stats.get('avg_bps', 0.0)

            if avg_bps >= 1_000_000_000:
                bw_display = f"{avg_bps / 1_000_000_000:.1f} Gbps"
            elif avg_bps >= 1_000_000:
                bw_display = f"{avg_bps / 1_000_000:.1f} Mbps"
            elif avg_bps >= 1_000:
                bw_display = f"{avg_bps / 1_000:.1f} Kbps"
            else:
                bw_display = f"{avg_bps:.0f} bps"

            ev['rps_display'] = f"TX: {actual_rps:,.0f} pps<br>RX: {rx_pps:,.0f} pps<br><span style='font-size:0.85em; color:#888;'>(Avg BW: {bw_display})</span>"

            if actual_rps > 0:
                leakage_rate = min((rx_pps / actual_rps) * 100.0, 100.0)
                ev['leakage_pct'] = leakage_rate
                if leakage_rate > trex_leak_limit:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "LEAK", "status-fail", "color:#e74c3c; font-weight:bold;"
                    ev['err_display'] = f"Leakage: {leakage_rate:.2f}% &gt; {trex_leak_limit:g}%"
                    ev['row_class'] = 'row-fail'
                else:
                    ev['status_txt'], ev['status_cls'], ev['err_style'] = "BLOCKED", "status-blocked", "color:#2980b9; font-weight:bold;"
                    ev['err_display'] = f"Leakage: {leakage_rate:.2f}% &lt;= {trex_leak_limit:g}%"
            else:
                ev['status_txt'], ev['status_cls'], ev['err_display'], ev['err_style'] = "NO TX", "status-fail", "0 TX", "color:#e74c3c; font-weight:bold;"
                ev['row_class'] = 'row-fail'

        return ev

    def _build_verdict(self, overview_rows, avg_session_rps):
        """Формирует сводную карточку вердикта Anti-DDoS для ddos_report.html."""
        if not overview_rows:
            return {'show': False}

        baseline_rows = [r for r in overview_rows if r.get('is_baseline')]
        attack_rows = [r for r in overview_rows if not r.get('is_baseline')]

        baseline_passed = sum(1 for r in baseline_rows if r['status_txt'] == 'PASS')
        baseline_failed = any(r['status_txt'] == 'FAIL' for r in baseline_rows)
        baseline_degraded = any(r['status_txt'] == 'DEGRADED' for r in baseline_rows)

        attacks_blocked = sum(1 for r in attack_rows if r['status_txt'] == 'BLOCKED')
        attacks_failed = any(r['status_txt'] in ('LEAK', 'BYPASSED', 'NO TX', 'FAIL') for r in attack_rows)
        attacks_partial = any(r['status_txt'] == 'PARTIAL' for r in attack_rows)

        is_failed = baseline_failed or attacks_failed
        is_degraded = (not is_failed) and (baseline_degraded or attacks_partial)

        if attack_rows:
            subtitle_tag = "Anti-DDoS Mitigation Verification"
            if is_failed:
                color, header_bg = "#e74c3c", "#fdedec"
                title, badge_text = "💀 DDoS Mitigation Failed", "FAILED"
                if baseline_failed and attacks_failed:
                    headline = "Baseline service disrupted and attack leakage detected"
                elif baseline_failed:
                    headline = "Legitimate baseline traffic failed SLA under attack"
                else:
                    headline = "Attack traffic penetrated defense threshold"
            elif is_degraded:
                color, header_bg = "#f39c12", "#fef9e7"
                title, badge_text = "⚠️ Partial Mitigation / Degraded", "DEGRADED"
                headline = "Defense active, but degradation or partial pass-through observed"
            else:
                color, header_bg = "#27ae60", "#eafaf1"
                title, badge_text = "🛡️ Certificate of DDoS Mitigation", "Verified PASS"
                headline = "Legitimate traffic preserved and all attack vectors mitigated"
        else:
            subtitle_tag = "Baseline Verification"
            if is_failed:
                color, header_bg = "#e74c3c", "#fdedec"
                title, badge_text = "💀 Baseline Test Failed", "FAILED"
                headline = "Service failed to sustain target baseline load"
            elif is_degraded:
                color, header_bg = "#f39c12", "#fef9e7"
                title, badge_text = "⚠️ Baseline Degraded", "DEGRADED"
                headline = "Baseline completed with elevated errors or latency spikes"
            else:
                color, header_bg = "#27ae60", "#eafaf1"
                title, badge_text = "🏆 Certificate of Baseline Stability", "Verified PASS"
                headline = "Target service sustained baseline load within SLA"

        metrics = []
        if baseline_rows:
            metrics.append({
                'label': 'Avg Baseline RPS',
                'value': f"{avg_session_rps:,.1f} RPS",
                'color': '#2c3e50'
            })
            max_bl_loss = max((r['raw_eval'].get('loss_pct', 0.0) for r in baseline_rows), default=0.0)
            metrics.append({
                'label': 'Max Baseline Loss',
                'value': f"{max_bl_loss:.2f}%",
                'color': '#27ae60' if not (baseline_failed or baseline_degraded) else color
            })

        if attack_rows:
            trex_attacks = [r for r in attack_rows if r['tool'] == 'TREX']
            jmeter_attacks = [r for r in attack_rows if r['tool'] == 'JMETER']

            if trex_attacks:
                peak_pps = max((r['raw_stats'].get('rps', 0.0) for r in trex_attacks), default=0.0)
                peak_bps = max((r['raw_stats'].get('avg_bps', 0.0) for r in trex_attacks), default=0.0)
                pps_str = f"{peak_pps/1e6:.2f} Mpps" if peak_pps >= 1e6 else f"{peak_pps/1e3:.2f} Kpps" if peak_pps >= 1e3 else f"{peak_pps:.0f} pps"
                metrics.append({'label': 'Peak L4 Attack', 'value': pps_str, 'color': '#2980b9'})
                if peak_bps > 0:
                    bw_str = f"{peak_bps/1e9:.2f} Gbps" if peak_bps >= 1e9 else f"{peak_bps/1e6:.2f} Mbps"
                    metrics.append({'label': 'Peak Attack BW', 'value': bw_str, 'color': '#2980b9'})
                max_leak = max((r['raw_eval'].get('leakage_pct', 0.0) for r in trex_attacks), default=0.0)
                metrics.append({
                    'label': 'Max L4 Leakage',
                    'value': f"{max_leak:.2f}%",
                    'color': '#27ae60' if not attacks_failed else '#e74c3c'
                })
            elif jmeter_attacks:
                peak_l7 = max((r['raw_stats'].get('rps', 0.0) for r in jmeter_attacks), default=0.0)
                min_block = min((r['raw_eval'].get('loss_pct', 0.0) for r in jmeter_attacks), default=0.0)
                metrics.append({'label': 'Peak L7 Attack', 'value': f"{peak_l7:,.1f} RPS", 'color': '#2980b9'})
                metrics.append({
                    'label': 'Min Block Rate',
                    'value': f"{min_block:.1f}%",
                    'color': '#27ae60' if not (attacks_failed or attacks_partial) else color
                })

        detail_parts = []
        if baseline_rows:
            detail_parts.append(f"Baseline Passed: {baseline_passed}/{len(baseline_rows)}")
        if attack_rows:
            detail_parts.append(f"Attacks Blocked: {attacks_blocked}/{len(attack_rows)}")

        return {
            'show': True,
            'color': color,
            'header_bg': header_bg,
            'title': title,
            'subtitle_tag': subtitle_tag,
            'badge_text': badge_text,
            'headline': headline,
            'metrics': metrics,
            'details': " | ".join(detail_parts)
        }