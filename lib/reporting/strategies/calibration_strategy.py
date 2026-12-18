import glob
import json
import os
import re
from datetime import datetime

from pmi_logger import Log
from reporting.strategies.base_strategy import BaseReportStrategy


class CalibrationReportStrategy(BaseReportStrategy):
    """
    Декоратор поверх любой предметной стратегии (NGFWReportStrategy, DDoSReportStrategy и др.).
    Полностью переиспользует парсинг, расчёт метрик, единицы измерения и графики VictoriaMetrics
    родительской стратегии, но:
      - отключает запросы к Zabbix ActiveDUT (байпас-калибровка без DUT),
      - убирает NGFW/DUT-описание и VRF из шапки,
      - формирует Calibration Certificate с режимом стенда, лимитами,
        шумовым полом (Max L2 / L7 Drop Rate по успешным прогонам) и
        честной телеметрией генератора TRex DPDK (CPU Util, L1 Wire Rate, queue/alloc/NIC errors).
    """

    def __init__(self, delegate: BaseReportStrategy):
        self.delegate = delegate
        super().__init__(delegate.session_id, config=getattr(delegate, 'config', None))

    def parse_logs(self):
        data = self.delegate.parse_logs()
        self.delegate.parsed_data = data
        if hasattr(self.delegate, 'session_log_path'):
            self.session_log_path = self.delegate.session_log_path
        return data

    def evaluate_metrics(self, data):
        evaluated = self.delegate.evaluate_metrics(data)
        self.delegate.evaluated_data = evaluated
        return evaluated

    @staticmethod
    def _extract_stand_mode(meta: dict) -> str:
        mode = str(meta.get('stand_mode') or '').strip()
        if mode:
            return mode
        dut_label = str(meta.get('dut_label') or '')
        m = re.search(r'\[([^\]]+)\]', dut_label)
        if m:
            return m.group(1).strip()
        return "bypass"

    @staticmethod
    def _resolve_stand_capacity(stand_mode: str, trex_health: dict) -> dict:
        """Возвращает понятную пропускную способность стенда (300G / 600G FDX)."""
        gbps = None
        m = re.search(r'trex(\d+)', str(stand_mode or ''), re.IGNORECASE)
        if m:
            gbps = int(m.group(1))
        elif trex_health and trex_health.get('available') and trex_health.get('ports_count', 0) >= 2:
            gbps = (trex_health['ports_count'] // 2) * 100

        if gbps and gbps > 0:
            return {
                'short': f"{gbps}G",
                'fdx': f"{gbps * 2}G FDX",
                'full': f"{gbps}G ({gbps * 2}G FDX)",
            }
        label = stand_mode or "Bypass"
        return {'short': label, 'fdx': '', 'full': label}

    @staticmethod
    def _format_pct(pct: float) -> str:
        if pct <= 0.0:
            return "0"
        if pct >= 0.1:
            return f"{pct:.2f}"
        if pct >= 0.001:
            return f"{pct:.4f}"
        return f"{pct:.5f}"

    def _collect_noise_floor(self, data: dict, overview_rows: list) -> dict:
        """
        Собирает максимальный L2 и L7 drop rate среди успешных прогонов (PASS / Stable / Clean Ceiling).
        Основной источник L2/L7 — записи Hybrid Health Check в session log;
        фоллбэк (например, для одиночных прогонов вроде SYN6_MAX_CC) — stats акторов и TRex JSON.
        """
        pass_l2_pcts = []
        pass_l7_pcts = []

        # 1. Разбираем блоки Hybrid Health Check из session log
        log_path = getattr(self, 'session_log_path', None)
        if log_path and os.path.exists(log_path):
            try:
                cur_l2 = None
                cur_l7 = None
                re_l2 = re.compile(r'\[Data Plane - L2\].*Drops:\s*\d+\s*\(([\d\.]+)%\)')
                re_l7 = re.compile(r'\[Data Plane - L7\].*Drops:\s*\d+\s*\(([\d\.]+)%\)')
                with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
                    for line in f:
                        if 'Running Hybrid Health Check' in line:
                            cur_l2, cur_l7 = None, None
                        m2 = re_l2.search(line)
                        if m2:
                            cur_l2 = float(m2.group(1))
                        m7 = re_l7.search(line)
                        if m7:
                            cur_l7 = float(m7.group(1))
                        if 'Health Check Passed' in line:
                            if cur_l2 is not None:
                                pass_l2_pcts.append(cur_l2)
                            if cur_l7 is not None:
                                pass_l7_pcts.append(cur_l7)
                            cur_l2, cur_l7 = None, None
                        elif 'Health Check FAILED' in line or 'DP Fatal' in line:
                            cur_l2, cur_l7 = None, None
            except Exception as e:
                Log.warning(f"[CalibrationReportStrategy] Ошибка разбора L2/L7 noise floor: {e}")

        # 2. Фоллбэк по успешным акторам, если Hybrid Health Check не запускался
        if not pass_l7_pcts:
            for it in data.get('iterations', []):
                for a in it.get('actors', []):
                    ev = a.get('eval', {})
                    st = a.get('stats', {})
                    status_txt = str(ev.get('status_txt', '')).upper()
                    if status_txt in ('PASS', 'NOT REACHED', 'LIMIT FOUND', 'CLEAN CEILING', 'CLEAN'):
                        if 'drop_pct' in st and st['drop_pct'] is not None:
                            pass_l7_pcts.append(float(st['drop_pct']))
                        elif 'astf_drops' in st and int(st.get('astf_drops', 0)) == 0:
                            pass_l7_pcts.append(0.0)

        max_l2 = max(pass_l2_pcts) if pass_l2_pcts else None
        max_l7 = max(pass_l7_pcts) if pass_l7_pcts else None
        return {
            'max_l2_pct': max_l2,
            'max_l7_pct': max_l7,
            'max_l2_str': f"{self._format_pct(max_l2)}%" if max_l2 is not None else "N/A",
            'max_l7_str': f"{self._format_pct(max_l7)}%" if max_l7 is not None else "N/A",
            'source': 'health_check' if pass_l2_pcts else 'actor_stats',
        }

    def _collect_trex_telemetry(self, data: dict) -> dict:
        """
        Собирает честные метрики генератора из stats_trex_*.json (без обманчивой RAM/hugepages):
        DPDK CPU Util, L1 Wire Rate, Queue Full, Alloc Errors, NIC I/O Errors, число портов.
        """
        search_dirs = [self.out_dir, os.path.join(self.logs_root, self.session_id)]
        json_files = []
        seen_names = set()
        for d in search_dirs:
            if not d or not os.path.isdir(d):
                continue
            for p in sorted(glob.glob(os.path.join(d, "stats_trex_*.json"))):
                name = os.path.basename(p)
                if name not in seen_names:
                    seen_names.add(name)
                    json_files.append(p)

        if not json_files:
            return {'available': False}

        peak_cpu = 0.0
        peak_l1_bps = 0.0
        peak_tx_pps = 0.0
        total_queue_full = 0
        total_alloc_err = 0
        total_nic_err = 0
        ports_count = 0
        l2_json_pcts = []

        for path in json_files:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    raw = json.load(f)
            except Exception:
                continue

            g = raw.get('global') or {}
            t = raw.get('total') or {}

            cpu = float(g.get('cpu_util') or 0.0)
            if cpu > peak_cpu:
                peak_cpu = cpu

            l1 = float(t.get('tx_bps_L1') or t.get('tx_bps') or 0.0)
            if l1 > peak_l1_bps:
                peak_l1_bps = l1

            pps = float(t.get('tx_pps') or g.get('tx_pps') or 0.0)
            if pps > peak_tx_pps:
                peak_tx_pps = pps

            total_queue_full += int(g.get('queue_full') or 0)
            total_alloc_err += int(g.get('total_alloc_error') or 0)
            total_nic_err += int(t.get('ierrors') or 0) + int(t.get('oerrors') or 0)

            p_keys = [k for k in raw.keys() if k.isdigit() and isinstance(raw[k], dict)]
            if len(p_keys) > ports_count:
                ports_count = len(p_keys)

            opkts = float(t.get('opackets') or 0.0)
            ipkts = float(t.get('ipackets') or 0.0)
            if opkts > 0:
                l2_json_pcts.append(max(0.0, (opkts - ipkts) / opkts * 100.0))

        l1_str = (
            f"{peak_l1_bps/1e9:.2f} Gbps" if peak_l1_bps >= 1e9
            else f"{peak_l1_bps/1e6:.2f} Mbps" if peak_l1_bps >= 1e6
            else f"{peak_l1_bps:.0f} bps"
        )
        pps_str = (
            f"{peak_tx_pps/1e6:.2f} Mpps" if peak_tx_pps >= 1e6
            else f"{peak_tx_pps/1e3:.2f} Kpps" if peak_tx_pps >= 1e3
            else f"{peak_tx_pps:.0f} pps"
        )

        if peak_cpu >= 95.0 or total_queue_full > 0 or total_alloc_err > 0 or total_nic_err > 0:
            health_status = "saturated"
            health_label = "⚠️ Generator Saturated / Errors"
            health_color = "#e67e22" if (total_alloc_err == 0 and total_nic_err == 0) else "#e74c3c"
        elif peak_cpu >= 85.0:
            health_status = "high_load"
            health_label = "✅ Generator Clean (High CPU)"
            health_color = "#27ae60"
        else:
            health_status = "clean"
            health_label = "✅ Generator Clean"
            health_color = "#27ae60"

        cpu_color = "#e74c3c" if peak_cpu >= 95.0 else ("#d35400" if peak_cpu >= 85.0 else "#27ae60")
        pairs = ports_count // 2 if ports_count >= 2 else 0
        ports_str = f"{ports_count} ports ({pairs}×100G pairs)" if pairs > 0 else (f"{ports_count} ports" if ports_count else "N/A")

        return {
            'available': True,
            'samples_count': len(json_files),
            'peak_cpu': round(peak_cpu, 1),
            'peak_cpu_str': f"{peak_cpu:.1f}%",
            'cpu_color': cpu_color,
            'peak_l1_bps': peak_l1_bps,
            'peak_l1_str': l1_str,
            'peak_pps_str': pps_str,
            'queue_full': total_queue_full,
            'alloc_error': total_alloc_err,
            'nic_errors': total_nic_err,
            'ports_count': ports_count,
            'ports_str': ports_str,
            'health_status': health_status,
            'health_label': health_label,
            'health_color': health_color,
            'max_json_l2_pct': max(l2_json_pcts) if l2_json_pcts else None,
        }

    def _resolve_method_label(self, ctx: dict) -> str:
        if ctx.get('is_soak_test'):
            return "Endurance / Soak Calibration"
        if ctx.get('is_cc_test'):
            return "State Table Capacity Sweep"
        if ctx.get('is_pfr_test'):
            return "Continuous Sweep (PFR)"
        if ctx.get('is_rs_test'):
            return "Stress Resiliency Baseline"
        behavior = ctx.get('behavior')
        if behavior == 'binary':
            return "RFC 2544 / Binary Search"
        if behavior == 'stepper':
            return "Smart-Stepper Search"
        if behavior == 'matrix':
            return "Constant Load Matrix"
        return "Single Point Baseline"

    def render_html(self, data):
        Log.info(f"[CalibrationReportStrategy] Building Calibration Report via {self.delegate.__class__.__name__}...")

        if hasattr(self.delegate, 'build_render_context'):
            ctx = dict(self.delegate.build_render_context(data, skip_dut_health=True))
        else:
            # Резервный путь для будущих стратегий без build_render_context
            return self.delegate.render_html(data)

        meta = self.delegate._load_session_meta() if hasattr(self.delegate, '_load_session_meta') else self._load_session_meta()
        stand_mode = self._extract_stand_mode(meta)
        strategy_kind = ctx.get('strategy_kind') or str(meta.get('dut_type') or 'Stand')

        # 1. Чистая калибровочная шапка (без NGFW-описания и VRF)
        clean_title = ctx.get('clean_title') or data.get('label') or self.session_id
        clean_subtitle = ctx.get('clean_subtitle') or clean_title
        ctx['stand_mode'] = stand_mode
        ctx['strategy_kind'] = strategy_kind
        ctx['title_html'] = (
            f"Calibration "
            f"<span style='font-size:0.75em; color:#7f8c8d; font-weight:normal;'>| {clean_subtitle}</span>"
        )
        ctx['subtitle_html'] = f"{clean_title} &nbsp;·&nbsp; Bypass Stand Validation ({strategy_kind} Profile)"

        # 2. Нормализуем overview_rows (не мутируем исходники, поправляем NOT REACHED с 0 drops -> CLEAN CEILING)
        orig_rows = ctx.get('overview_rows') or []
        norm_rows = []
        has_health_col = False
        for r in orig_rows:
            row = dict(r)
            if 'hc_icon' in row and row.get('hc_icon'):
                has_health_col = True
            if row.get('status_txt') == 'NOT REACHED' and '0 drops' in str(row.get('err_display', '')):
                row['status_txt'] = 'CLEAN CEILING'
                row['status_cls'] = 'status-pass'
            norm_rows.append(row)
        ctx['overview_rows'] = norm_rows
        ctx['has_health_col'] = has_health_col

        # 3. Шумовой пол (Max L2 / L7 Drop Rate) и телеметрия генератора (TRex DPDK)
        noise_floor = self._collect_noise_floor(data, norm_rows)
        trex_health = self._collect_trex_telemetry(data)

        # Если Hybrid Health Check не было (как в SYN6_MAX_CC), пробуем L2 из TRex JSON
        if noise_floor['max_l2_pct'] is None and trex_health.get('available') and trex_health.get('max_json_l2_pct') is not None:
            j_l2 = trex_health['max_json_l2_pct']
            noise_floor['max_l2_pct'] = j_l2
            noise_floor['max_l2_str'] = f"{self._format_pct(j_l2)}%"

        ctx['noise_floor'] = noise_floor
        ctx['trex_health'] = trex_health
        ctx['stand_capacity'] = self._resolve_stand_capacity(stand_mode, trex_health)

        # 4. Поля для Calibration Certificate (поддержка NGFW + DDoS + Soak + Stress)
        ctx['cal_method'] = self._resolve_method_label(ctx)

        # Лимиты для сертификата (унифицировано для NGFW и DDoS)
        warn_lim = ctx.get('warn_limit')
        fatal_lim = ctx.get('fatal_limit')
        if warn_lim is None and isinstance(ctx.get('thresholds'), dict):
            th = ctx['thresholds']
            warn_lim = str(th.get('warn', 'N/A'))
            fatal_lim = str(th.get('fatal', 'N/A'))
            ctx['warn_limit'] = warn_lim
            ctx['fatal_limit'] = fatal_lim

        if ctx.get('is_rs_test'):
            limits_summary = f"{warn_lim} {fatal_lim}".strip()
        elif str(warn_lim) == 'N/A':
            limits_summary = f"{warn_lim} {fatal_lim or ''}".strip()
        elif warn_lim is not None and fatal_lim is not None:
            limits_summary = f"Warn {warn_lim}% / Fatal {fatal_lim}%"
        else:
            limits_summary = "N/A"
        ctx['cal_limits_summary'] = limits_summary

        # Унификация метрик для стратегий вроде DDoSReportStrategy, где нет peak_bw / ndr_primary
        if not ctx.get('peak_label'):
            if ctx.get('avg_rps', 0):
                ctx['peak_label'] = "Avg Session RPS"
                ctx['peak_bw'] = f'<span style="color: #2c3e50; font-weight: 800;">{ctx["avg_rps"]} RPS</span>'
            elif trex_health.get('available'):
                ctx['peak_label'] = "Peak TX (L1)"
                ctx['peak_bw'] = f'<span style="color: #2c3e50; font-weight: 800;">{trex_health["peak_l1_str"]}</span>'
            else:
                ctx['peak_label'] = "Baseline Result"
                ctx['peak_bw'] = '<span style="color: #2c3e50; font-weight: 800;">N/A</span>'

        if not ctx.get('ndr_primary') and not ctx.get('is_soak_test') and not ctx.get('is_rs_test'):
            if ctx.get('avg_rps', 0):
                ctx['ndr_title'] = "Validated Baseline Rate (RPS)"
                ctx['ndr_primary'] = f"{ctx['avg_rps']} RPS"
                ctx['ndr_secondary'] = trex_health.get('peak_l1_str', '') if trex_health.get('available') else ""
                ctx['max_pass_val'] = ctx['avg_rps']
            elif trex_health.get('available') and trex_health.get('peak_l1_bps', 0) > 0:
                ctx['ndr_title'] = "Measured Stand Throughput (L1)"
                ctx['ndr_primary'] = trex_health['peak_l1_str']
                ctx['ndr_secondary'] = trex_health['peak_pps_str']
                ctx['max_pass_val'] = trex_health['peak_l1_bps']

        # Статус сертификата
        has_fatal = bool(ctx.get('session_has_dos'))
        if ctx.get('is_cc_test') and not has_fatal:
            ctx['cal_verdict_badge'] = "✅ Clean Ceiling (No Limit Hit)"
            ctx['cal_accent_color'] = "#0e8a8a"
        elif has_fatal and not ctx.get('max_pass_val'):
            ctx['cal_verdict_badge'] = "⚠️ Calibration Limit / Errors"
            ctx['cal_accent_color'] = "#e67e22"
        else:
            ctx['cal_verdict_badge'] = "✅ Stand Baseline Validated"
            ctx['cal_accent_color'] = "#0e8a8a"

        ctx.setdefault('gen_date', datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

        env = self._get_jinja_env()
        template = env.get_template('calibration_report.html')
        return template.render(**ctx)
