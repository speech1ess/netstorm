# -*- coding: utf-8 -*-
import os
import re
import abc
import json
import shutil
from datetime import datetime, timedelta
from jinja2 import Environment, FileSystemLoader
from shared import SharedConfig
from pmi_logger import Log

# ─────────────────────────────────────────────────────────────
# REGEX PATTERNS (Универсальные маркеры сессии)
# ─────────────────────────────────────────────────────────────
RE_SESSION_START = re.compile(r'(?:\[?(?P<time>\d{2}:\d{2}:\d{2})\]?\s+)?INFO\s+=== ORCHESTRATOR START:\s+(?P<label>.*?)\s+===')
RE_ITERATION_START = re.compile(r'(?:\[?(?P<time>\d{2}:\d{2}:\d{2})\]?\s+)?INFO\s+Execution started\. Duration: (?P<dur>[\d\.]+)s')
RE_ACTOR_SPAWN = re.compile(r'(?:\[?(?P<time>\d{2}:\d{2}:\d{2})\]?\s+)?INFO\s+Spawn:\s+(?P<tool>\w+)\s+->\s+(?P<log>\S+)(?:.*\(Tput/Mult:\s+(?P<load>[\d\.\?]+)/(?P<mult>[\d\.\?]+)\))?')
RE_ITERATION_END = re.compile(r'(?:\[?(?P<time>\d{2}:\d{2}:\d{2})\]?\s+)?INFO\s+(Iteration execution finished|Orchestrator finished)\.')
RE_MANUAL_TREX = re.compile(r'INFO\s+TREX START: (?P<profile>.+) \(ID: (?P<id>[^\)]+)\)')
RE_MANUAL_JMETER = re.compile(r'INFO\s+JMETER START: (?P<profile>.+) \(ID: (?P<id>[^\)]+)\)')

class BaseReportStrategy(abc.ABC):
    """
    Абстрактный базовый класс конвейера отчетов.
    Инкапсулирует работу с файловой системой и парсинг таймлайна сессии.
    """
    def __init__(self, session_id, config=None):
        self.session_id = session_id
        self.config = config or {}
        self.logs_root = SharedConfig.get('paths.logs', '/opt/pmi/logs')
        self.results_root = SharedConfig.get('paths.results', '/opt/pmi/results')
        
        self.session_log_path = os.path.join(self.logs_root, session_id, "pmi_session.log")
        self.out_dir = os.path.join(self.results_root, session_id)
        
        self.parsed_data = {}
        self.evaluated_data = {}
        self.html_output = ""

    def run_pipeline(self):
        """Шаблонный метод (Template Method) конвейера сборки отчета"""
        os.makedirs(self.out_dir, exist_ok=True)
        
        Log.info(f"[{self.__class__.__name__}] 1. Parsing raw logs (I/O Layer)...")
        self.parsed_data = self.parse_logs()
        
        Log.info(f"[{self.__class__.__name__}] 2. Evaluating business logic metrics...")
        self.evaluated_data = self.evaluate_metrics(self.parsed_data)
        
        Log.info(f"[{self.__class__.__name__}] 3. Generating HTML (View Layer)...")
        self.html_output = self.render_html(self.evaluated_data)
        
        Log.info(f"[{self.__class__.__name__}] 4. Saving artifacts...")
        self.save_report()

    def parse_logs(self):
        """
        Универсальный парсер pmi_session.log. 
        Формирует Data Transfer Object (словарь итераций и акторов).
        Не содержит бизнес-логики оценок.
        """
        session = {
            'label': 'Manual / Single Run',
            'type': 'single',
            'start': '?',
            'end': '?',
            'iterations': []
        }
        
        if not os.path.exists(self.session_log_path):
            Log.error(f"[{self.__class__.__name__}] Session log not found: {self.session_log_path}")
            return session

        current_iter = None
        is_orchestrator = False

        def ensure_iter(start_time, dur=0):
            nonlocal current_iter
            if current_iter is None:
                current_iter = {'id': len(session['iterations']) + 1, 'start': start_time, 'duration': dur, 'actors': []}
                session['iterations'].append(current_iter)
            return current_iter

        # Прагматичный I/O: читаем файл построчно, не загружая весь дамп в RAM
        with open(self.session_log_path, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.strip()
                if not line: continue
                
                if m := RE_SESSION_START.search(line):
                    raw_label = m.group('label').strip()
                    session['label'] = raw_label
                    session['start'] = m.group('time')
                    is_orchestrator = True

                    # --- ЧЕСТНАЯ ЛОГИКА ОПРЕДЕЛЕНИЯ ТИПА И МАРКЕРОВ ---
                    m_tag = re.search(r'\[(.*?)\]', raw_label)
                    if m_tag:
                        sc_id = m_tag.group(1)
                        session['scenario_id'] = sc_id
                        
                        # 1. Ищем конфиг: в корне манифеста или в подсекции scenarios
                        sc_config = self.config.get(sc_id) or self.config.get('scenarios', {}).get(sc_id) or {}
                        
                        # 2. Определяем базовый тип (single/series)
                        detected_type = sc_config.get('type')
                        if not detected_type:
                            # Эвристика, если манифест не подгрузился
                            if any(kw in raw_label for kw in ['Stepper', 'Matrix', 'Binary']) or any(kw in sc_id for kw in ['_STEP', '_PD', '_BIN', '_NDR']):
                                detected_type = 'series'
                            else:
                                detected_type = 'single'

                        session['type'] = detected_type.lower()
                        
                        # 3. Извлекаем поведенческий маркер (Behavior) для Фабрики
                        behavior = sc_config.get('behavior')
                        if not behavior:
                            if 'STEP' in sc_id or 'Stepper' in raw_label: 
                                behavior = 'stepper'  # Переменная нагрузка
                            elif 'BIN' in sc_id or 'NDR' in sc_id or 'Binary' in raw_label: 
                                behavior = 'binary'   # Поиск NDR
                            elif 'PD' in sc_id or 'Matrix' in raw_label or 'Degradation' in raw_label: 
                                behavior = 'matrix'   # Постоянная нагрузка, изменение стейта DUT
                            else: 
                                behavior = 'single'
                        
                        session['behavior'] = behavior.lower()

                        Log.info(f"[{self.__class__.__name__}] Parsed Scenario: '{sc_id}' | Type: '{session['type']}' | Behavior: '{session['behavior']}'")
                    continue
                    
                elif m := RE_ITERATION_START.search(line):
                    current_iter = None
                    ensure_iter(m.group('time'), float(m.group('dur')))
                    is_orchestrator = True
                    
                elif not is_orchestrator and (m := RE_MANUAL_TREX.search(line)):
                    t = line[:8] if len(line) >= 8 else "?"
                    ensure_iter(t)['actors'].append({
                        'start': t, 'tool': 'TREX', 'log': f"{m.group('id')}.log", 'profile': m.group('profile'),
                        'load': '?', 'mult': '?', 'artifacts': [{'name': 'TRex Console', 'link': f"{m.group('id')}.log", 'style': 'btn-console'}]
                    })
                    session['label'] = f"TRex: {m.group('profile')}"
                    
                elif not is_orchestrator and (m := RE_MANUAL_JMETER.search(line)):
                    t = line[:8] if len(line) >= 8 else "?"
                    run_id = m.group('id')
                    ensure_iter(t)['actors'].append({
                        'start': t, 'tool': 'JMETER', 'log': f"{run_id}_internal.log", 'profile': m.group('profile'),
                        'load': '?', 'mult': '?', 'artifacts': [
                            {'name': 'JMeter Console', 'link': f"{run_id}_internal.log", 'style': 'btn-console'},
                            {'name': 'HTML Report', 'link': f"{run_id}_report/index.html", 'style': 'btn-primary'}
                        ]
                    })
                    session['label'] = f"JMeter: {m.group('profile')}"
                    
                elif m := RE_ACTOR_SPAWN.search(line):
                    spawn_time = m.group('time') or '00:00:00'
                    it = ensure_iter(spawn_time)
                    tool, log_file = m.group('tool'), m.group('log')
                    if any(a['log'] == log_file for a in it['actors']): continue
                    
                    prof_name = re.sub(r'(_run\d+)?_\d{6}$', '', log_file.replace('.log', ''))
                    if prof_name.lower().startswith(f"{tool.lower()}_"): prof_name = prof_name[len(tool)+1:]
                    
                    artifacts = [{'name': f'{tool} Console', 'link': log_file, 'style': 'btn-console'}]
                    if tool == 'JMETER':
                        base = log_file.replace('.log', '')
                        artifacts.extend([
                            {'name': 'Raw JTL', 'link': f"{base}.jtl", 'style': 'btn'},
                            {'name': 'HTML Report', 'link': f"{base}_report/index.html", 'style': 'btn-primary'}
                        ])
                        
                    it['actors'].append({
                        'start': spawn_time, 'tool': tool, 'log': log_file, 'profile': prof_name,
                        'load': m.group('load') or '?', 'mult': m.group('mult') or '?', 'artifacts': artifacts
                    })
                    
                elif m := RE_ITERATION_END.search(line):
                    if current_iter: current_iter['end'] = m.group('time')
                    current_iter = None

        if session['iterations']: 
            session['end'] = session['iterations'][-1].get('end', '?')
            
        return session

    # ─────────────────────────────────────────────────────────────
    # УТИЛИТЫ (Доступны всем наследникам)
    # ─────────────────────────────────────────────────────────────
    def _get_jinja_env(self):
        template_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates')
        return Environment(loader=FileSystemLoader(template_dir))

    def _load_session_meta(self):
        """
        Ленивая загрузка session_meta.json с безопасным фоллбэком на дефолты.
        Пороги (thresholds) мёрджатся поверх дефолтов, а не затирают их целиком.
        """
        if hasattr(self, 'session_meta'):
            return self.session_meta

        default_thresholds = {
            'warn': 0.05,
            'fatal': 0.1,
            'pdr_stateless': 1.0,
            'pdr_stress': 5.0,
            'pdr_stateful': 0.01,
            'ddos_baseline_warn': 0.1,
            'ddos_baseline_fail': 5.0,
            'ddos_attack_blocked': 98.0,
            'ddos_attack_partial': 10.0,
            'ddos_trex_leak': 2.0,
        }

        self.session_meta = {
            "description": "",
            "dut_label": "Unknown DUT",
            "dut_type": "Unknown",
            "thresholds": dict(default_thresholds)
        }

        meta_path = os.path.join(self.logs_root, self.session_id, 'session_meta.json')
        if os.path.exists(meta_path):
            try:
                with open(meta_path, 'r', encoding='utf-8') as f:
                    loaded_meta = json.load(f)
                loaded_thresholds = loaded_meta.pop('thresholds', None)
                self.session_meta.update(loaded_meta)
                if isinstance(loaded_thresholds, dict):
                    self.session_meta['thresholds'].update(loaded_thresholds)
            except Exception as e:
                Log.error(f"[{self.__class__.__name__}] Failed to parse session_meta.json: {e}")

        return self.session_meta

    def _count_midnight_crossings(self, initial_time):
        """Подсчитывает реальные переходы через полночь (23:xx -> 00:xx) в pmi_session.log."""
        days_added = 0
        last_t = initial_time or "00:00:00"
        if hasattr(self, 'session_log_path') and os.path.exists(self.session_log_path):
            try:
                with open(self.session_log_path, 'r', encoding='utf-8', errors='ignore') as f:
                    for line in f:
                        if len(line) > 8 and line[2] == ':' and line[5] == ':':
                            curr_t = line[:8]
                            if curr_t < last_t and last_t.startswith('23') and curr_t.startswith('00'):
                                days_added += 1
                            last_t = curr_t
            except Exception:
                pass
        return days_added

    def _calculate_total_duration(self, data):
        """Вычисляет честную длительность сессии с учётом переходов через полночь."""
        try:
            start_dt = datetime.strptime(self.session_id, "%Y%m%d_%H%M%S")
            days_added = self._count_midnight_crossings(start_dt.strftime("%H:%M:%S"))
            end_time = datetime.strptime(data['end'], "%H:%M:%S").time()
            end_dt = datetime.combine(start_dt.date() + timedelta(days=days_added), end_time)
            delta = end_dt - start_dt
            if delta.total_seconds() < 0:
                return "~"
            hours, remainder = divmod(delta.total_seconds(), 3600)
            minutes, seconds = divmod(remainder, 60)
            if hours > 0:
                return f"{int(hours)}h {int(minutes)}m {int(seconds)}s"
            elif minutes > 0:
                return f"{int(minutes)}m {int(seconds)}s"
            else:
                return f"{int(seconds)}s"
        except Exception:
            return "~"

    def _build_telemetry_charts_html(self, data, include_zabbix=True):
        """
        Пытается построить интерактивные графики VictoriaMetrics и Zabbix для окна сессии.
        Если данных нет (например, ранние тесты без телеметрии) или API недоступен —
        тихо возвращает пустую строку.
        """
        start_str = data.get('start')
        end_str = data.get('end')
        if not start_str or not end_str or start_str == '?' or end_str == '?':
            return ""

        try:
            from reporting.chart_builder import ChartDataBuilder
            monitor_node = getattr(self, 'config', {}).get('nodes', {}).get('monitor', {})
            vm_ip = monitor_node.get('net', {}).get('ip', '10.207.129.23')
            vm_port = monitor_node.get('services', {}).get('victoria_api', {}).get('port', 8428)
            vm_url = f"http://{vm_ip}:{vm_port}"
            zb_url = "http://10.207.87.13/"
            zb_token = "ba77f0cfabc7f48fc51d354dce3f763a281673a8293f57a9c39ab5a88bcc9c79"
            zb_tag = "ActiveDUT"

            session_date = self.session_id.split('_')[0]
            start_dt = datetime.strptime(f"{session_date} {start_str}", "%Y%m%d %H:%M:%S")
            start_ts = int(start_dt.timestamp()) - 30
            days_added = self._count_midnight_crossings(start_str)
            end_dt = datetime.strptime(f"{session_date} {end_str}", "%Y%m%d %H:%M:%S") + timedelta(days=days_added)
            end_ts = int(end_dt.timestamp()) + 30

            builder = ChartDataBuilder(vm_url=vm_url, zabbix_url=zb_url, zabbix_token=zb_token)
            tp_data = builder.build_throughput_chart(self.session_id, start_ts, end_ts)
            fs_data = builder.build_flow_state_chart(self.session_id, start_ts, end_ts)
            zb_data = builder.build_target_health_chart(zb_tag, "system.cpu.util", "system.ram.util", start_ts, end_ts) if include_zabbix else {}

            chart_html = []
            if tp_data.get("time") or fs_data.get("time"):
                chart_html.append('<div class="iter-card" style="border-top: 4px solid #2980b9;"><div class="iter-header" style="background: #ebf5fb;"><span class="iter-title" style="color: #2980b9;">📊 Traffic & State Dynamics (VictoriaMetrics)</span></div><div class="iter-body" style="display: flex; gap: 20px; flex-wrap: wrap; padding: 20px;">')
                if tp_data.get("time"):
                    chart_html.append('<div style="flex: 1; min-width: 450px; background: #fff; padding: 15px; border: 1px solid #eee; border-radius: 8px;"><h4 style="text-align: center; color: #34495e; margin: 0 0 10px 0; font-size: 14px;">L2 Throughput Profile</h4><div id="vm-throughput-chart" style="width: 100%; height: 320px;"></div></div>')
                if fs_data.get("time"):
                    chart_html.append('<div style="flex: 1; min-width: 450px; background: #fff; padding: 15px; border: 1px solid #eee; border-radius: 8px;"><h4 style="text-align: center; color: #34495e; margin: 0 0 10px 0; font-size: 14px;">TCP Flow State Machine</h4><div id="vm-flow-chart" style="width: 100%; height: 320px;"></div></div>')
                chart_html.append("</div></div>")

            zb_series, zb_legend = [], []
            if zb_data.get("time"):
                colors_cpu, colors_ram = ['#e74c3c', '#e67e22', '#f1c40f'], ['#9b59b6', '#3498db', '#2ecc71']
                for idx, (hostname, metrics) in enumerate(zb_data["hosts"].items()):
                    zb_legend.extend([f'{hostname} CPU', f'{hostname} RAM'])
                    zb_series.append({"name": f'{hostname} CPU', "type": "line", "showSymbol": False, "itemStyle": {"color": colors_cpu[idx % len(colors_cpu)]}, "data": metrics["cpu"]})
                    zb_series.append({"name": f'{hostname} RAM', "type": "line", "yAxisIndex": 1, "showSymbol": False, "lineStyle": {"type": "dashed"}, "itemStyle": {"color": colors_ram[idx % len(colors_ram)]}, "data": metrics["ram"]})
                chart_html.append(f'<div class="iter-card" style="border-top: 4px solid #8e44ad; margin-top: 30px;"><div class="iter-header" style="background: #f4ecf7;"><span class="iter-title" style="color: #8e44ad;">🏥 Infrastructure Health (Zabbix: {zb_tag})</span></div><div class="iter-body" style="padding: 20px;"><div id="zb-health-chart" style="width: 100%; height: 320px;"></div></div></div>')

            if not chart_html:
                return ""

            chart_html.append('<script>document.addEventListener("DOMContentLoaded", function() {')
            if tp_data.get("time"):
                chart_html.append(f"var tpElem = document.getElementById('vm-throughput-chart'); if(tpElem) {{ echarts.init(tpElem).setOption({{ tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'cross' }} }}, legend: {{ data: ['TX (Gbps)', 'RX (Gbps)'], bottom: 5 }}, grid: {{ top: 40, left: 50, right: 20, bottom: 60 }}, xAxis: {{ type: 'category', data: {json.dumps(tp_data['time'])}, axisLabel: {{ formatter: function (v) {{ let d = new Date(parseInt(v)); return d.getHours().toString().padStart(2,'0') + ':' + d.getMinutes().toString().padStart(2,'0'); }} }} }}, yAxis: {{ type: 'value', name: 'Gbps', nameGap: 15 }}, series: [ {{ name: 'TX (Gbps)', type: 'line', showSymbol: false, itemStyle: {{color: '#2ecc71'}}, areaStyle: {{opacity: 0.1}}, data: {json.dumps(tp_data['tx'])} }}, {{ name: 'RX (Gbps)', type: 'line', showSymbol: false, itemStyle: {{color: '#27ae60'}}, data: {json.dumps(tp_data['rx'])} }} ] }}); }}")
            if fs_data.get("time"):
                chart_html.append(f"var fsElem = document.getElementById('vm-flow-chart'); if(fsElem) {{ echarts.init(fsElem).setOption({{ tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'cross' }} }}, legend: {{ data: ['Active Flows', 'CPS'], bottom: 5 }}, grid: {{ top: 40, left: 75, right: 75, bottom: 60 }}, xAxis: {{ type: 'category', data: {json.dumps(fs_data['time'])}, axisLabel: {{ formatter: function (v) {{ let d = new Date(parseInt(v)); return d.getHours().toString().padStart(2,'0') + ':' + d.getMinutes().toString().padStart(2,'0'); }} }} }}, yAxis: [ {{ type: 'value', name: 'Flows', nameGap: 15, position: 'left', alignTicks: true, axisLine: {{show: true, lineStyle: {{color: '#3498db'}}}} }}, {{ type: 'value', name: 'CPS', nameGap: 15, position: 'right', alignTicks: true, splitLine: {{show: false}}, axisLine: {{show: true, lineStyle: {{color: '#e67e22'}}}} }} ], series: [ {{ name: 'Active Flows', type: 'line', showSymbol: false, itemStyle: {{color: '#3498db'}}, data: {json.dumps(fs_data['active_flows'])} }}, {{ name: 'CPS', type: 'line', yAxisIndex: 1, showSymbol: false, itemStyle: {{color: '#e67e22'}}, data: {json.dumps(fs_data['cps'])} }} ] }}); }}")
            if zb_data.get("time"):
                chart_html.append(f"var zbElem = document.getElementById('zb-health-chart'); if(zbElem) {{ echarts.init(zbElem).setOption({{ tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'cross' }} }}, legend: {{ data: {json.dumps(zb_legend)}, bottom: 5 }}, grid: {{ top: 40, left: 50, right: 50, bottom: 60 }}, xAxis: {{ type: 'category', data: {json.dumps(zb_data['time'])}, axisLabel: {{ formatter: function (v) {{ let d = new Date(parseInt(v)); return d.getHours().toString().padStart(2,'0') + ':' + d.getMinutes().toString().padStart(2,'0'); }} }} }}, yAxis: [ {{ type: 'value', name: 'CPU %', nameGap: 15, position: 'left', max: 100, axisLine: {{show: true, lineStyle: {{color: '#e74c3c'}}}} }}, {{ type: 'value', name: 'RAM %', nameGap: 15, position: 'right', max: 100, splitLine: {{show: false}}, axisLine: {{show: true, lineStyle: {{color: '#9b59b6'}}}} }} ], series: {json.dumps(zb_series)} }}); }}")
            chart_html.append("});</script>")
            return "".join(chart_html)
        except Exception as e:
            Log.warning(f"[{self.__class__.__name__}] Telemetry charts skipped: {e}")
            return ""
            
    def _read_and_clean_session_log(self, log_path):
        if not os.path.exists(log_path): return "Log file not found."
        ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
        try:
            with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                return "".join([ansi_escape.sub('', line) for line in f])
        except Exception as e: return f"Error reading log: {e}"

    def _format_session_label(self, raw_label, session_data):
        m_params = re.search(r'\((Low|Medium|High)\s*\((.*?)\)\)$', raw_label, re.IGNORECASE)
        level, details = (m_params.group(1).strip(), m_params.group(2).strip()) if m_params else ("", "")
        title_part = raw_label[:m_params.start()].strip() if m_params else raw_label

        m_tag = re.search(r'\[(.*?)\]', title_part)
        tag = f"[{m_tag.group(1)}]" if m_tag else ""
        title_part = title_part.replace(m_tag.group(0), '') if m_tag else title_part

        m_desc = re.search(r'\((.*?)\)', title_part)
        desc = f"({m_desc.group(1)})" if m_desc else ""
        title_part = title_part.replace(m_desc.group(0), '') if m_desc else title_part

        clean_title = re.sub(r'^\+\s*|\s*\+$', '', re.sub(r'\s+', ' ', title_part).strip()).strip()
        final_label = f"{tag} {desc}".strip() or clean_title

        if level and details:
            details = re.sub(r'(\d+)m:', r'\1min / ', details)
            details = re.sub(r'(\d+)\s*Mult', lambda m: f"{int(m.group(1))/1000:g} Mpps" if int(m.group(1)) >= 1000 else f"{m.group(1)}k pps", details).replace(',', ' &')
            final_subtitle = f"{clean_title} | {level} Load: {details}" if final_label != clean_title else f"{level} Load: {details}"
        else:
            final_subtitle = "" if final_label == clean_title else clean_title

        return final_label, final_subtitle

    def save_report(self):
        out_path = os.path.join(self.out_dir, f"report_{self.session_id}.html")
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(self.html_output)
        Log.success(f"Report saved: {out_path}")
        self._update_index()

    def _update_index(self):
        import subprocess
        import sys
        if getattr(self, 'config', None) and self.config.get('skip_index'):
            return
        index_script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'generate_index.py')
        if os.path.exists(index_script):
            subprocess.run([sys.executable, index_script, '--generate'], check=False)

    # ─────────────────────────────────────────────────────────────
    # АБСТРАКТНЫЕ МЕТОДЫ (Должны быть реализованы в наследниках)
    # ─────────────────────────────────────────────────────────────
    @abc.abstractmethod
    def evaluate_metrics(self, data):
        """
        Копирование артефактов (L4/L7 pcap, json, jtl), парсинг статистики 
        инструментов через анализаторы и применение бизнес-логики (SLA, Drops).
        """
        pass

    @abc.abstractmethod
    def render_html(self, evaluated_data):
        """Рендеринг финального HTML (Jinja2 или F-Strings)."""
        pass