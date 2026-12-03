# -*- coding: utf-8 -*-
import os
import re
from pmi_logger import Log

class JMeterRunAnalyzer:
    """
    Умный анализатор логов JMeter.
    Решает проблему "скрытых дропов" (Thread Starvation), когда при падении 
    целевого хоста потоки висят в таймауте, и JMeter занижает % ошибок.
    """
    def __init__(self, log_path, target_rps=None, duration_sec=None):
        self.log_path = log_path
        self.target_rps = target_rps
        self.duration_sec = duration_sec
        self.is_valid = False
        
        # Базовые метрики из лога
        self.rps = 0.0
        self.avg_rt = '-'
        self.max_rt = '-'
        self.errors = 0
        self.total = 0
        self.jmeter_err_pct = 0.0
        
        # Честные (вычисленные) метрики
        self.expected_reqs = 0
        self.successful_reqs = 0
        self.real_loss_pct = 0.0
        self.latency_spike = False
        
        self._parse()
        self._evaluate()

    def _parse(self):
        if not os.path.exists(self.log_path):
            return
        try:
            with open(self.log_path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    line = line.strip()
                    if 'summary =' in line:
                        parts = line.split('summary =')
                        if len(parts) > 1:
                            raw = "summary =" + parts[1]
                            m = re.search(r'=\s+(?P<rate>[\d\.]+)/s.*Avg:\s+(?P<avg>\d+).*Max:\s+(?P<max>\d+).*Err:\s+(?P<err>\d+)', raw)
                            if m:
                                self.rps = float(m.group('rate'))
                                self.avg_rt = m.group('avg')
                                self.max_rt = m.group('max')
                                self.errors = int(m.group('err'))
                                try:
                                    self.total = int(parts[1].strip().split()[0])
                                except Exception:
                                    pass
            self.is_valid = True
        except Exception as e:
            Log.error(f"[JMeterAnalyzer] Ошибка парсинга {self.log_path}: {e}")

    def _evaluate(self):
        if not self.is_valid or self.total == 0:
            return

        # 1. То, что думает сам JMeter
        self.jmeter_err_pct = (self.errors / self.total * 100.0) if self.total > 0 else 0.0
        self.successful_reqs = self.total - self.errors
        self.real_loss_pct = self.jmeter_err_pct

        # Детектим Спайк по Latency (потоки висели в таймауте)
        if str(self.max_rt).isdigit() and int(self.max_rt) > 3000:
            self.latency_spike = True

        # 2. Вычисляем то, что было на самом деле (Real Loss)
        if self.target_rps and self.duration_sec and str(self.target_rps).isdigit():
            t_rps = float(self.target_rps)
            dur = float(self.duration_sec)
            
            # Ожидаемое кол-во запросов (скидка 10% на Ramp-Up и неровный старт)
            self.expected_reqs = t_rps * dur * 0.90
            
            # Если успешных запросов сильно меньше ожидаемого
            if self.expected_reqs > self.successful_reqs:
                loss = ((self.expected_reqs - self.successful_reqs) / self.expected_reqs) * 100.0
                # Если вычисленные потери больше, чем наивный процент JMeter'а — берем их
                if loss > self.jmeter_err_pct:
                    self.real_loss_pct = loss

    def get_kpi_summary(self):
        return {
            'rps': self.rps,
            'avg_rt': self.avg_rt,
            'max_rt': self.max_rt,
            'errors': self.errors,
            'total': self.total,
            'jmeter_err_pct': self.jmeter_err_pct,
            'real_loss_pct': self.real_loss_pct,
            'expected_reqs': self.expected_reqs,
            'successful_reqs': self.successful_reqs,
            'latency_spike': self.latency_spike,
            'is_valid': self.is_valid
        }