#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import sys
import time
import json
import glob
import requests
import warnings
import ipaddress
import subprocess
import importlib.util
import threading
import queue
import copy  # <-- ДОБАВЛЕНО ДЛЯ СНИМКОВ ПАМЯТИ
from pathlib import Path
from typing import Dict, List, Tuple, Any

warnings.filterwarnings("ignore")

try:
    from shared import Colors, SharedConfig, SharedTrap
    from pmi_logger import Log
except ImportError:
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from shared import Colors, SharedConfig, SharedTrap
    from pmi_logger import Log

# ─────────────────────────────────────────────────────────────
# 1. TRex API Import
# ─────────────────────────────────────────────────────────────
trex_lib_path = SharedConfig.get('nodes.trex_node.api_path', '/opt/trex/automation/trex_control_plane/interactive')
if not os.path.exists(trex_lib_path):
    base_trex = '/opt/trex'
    if os.path.exists(base_trex):
        try:
            versions = [d for d in os.listdir(base_trex) if d.startswith('v')]
            if versions: trex_lib_path = os.path.join(base_trex, sorted(versions)[-1], 'automation/trex_control_plane/interactive')
        except: pass

if os.path.exists(trex_lib_path): sys.path.insert(0, trex_lib_path)

try:
    from trex.stl.api import STLClient, STLError, STLProfile
    from trex.astf.api import ASTFClient, ASTFProfile
except ImportError:
    Log.error(f"Could not import TRex API from {trex_lib_path}")
    sys.exit(1)


# ─────────────────────────────────────────────────────────────
# 2. УПРАВЛЕНИЕ ОС И СЕРВИСАМИ (OS MANAGER)
# ─────────────────────────────────────────────────────────────
class TRexServiceManager:
    def __init__(self):
        proc_cfg = SharedConfig.get('nodes.trex_node.proc', {})
        self.svc_stl = proc_cfg.get('trex-stl', {}).get('service_name', 'trex-2')
        self.svc_astf = proc_cfg.get('trex-astf', {}).get('service_name', 'trex-2-astf')
        
        # Гарантируем суффикс .service
        if not self.svc_stl.endswith('.service'): self.svc_stl += '.service'
        if not self.svc_astf.endswith('.service'): self.svc_astf += '.service'

    def ensure_mode(self, target_mode: str):
        target_svc = self.svc_astf if target_mode == 'astf' else self.svc_stl
        other_svc = self.svc_stl if target_mode == 'astf' else self.svc_astf

        res = subprocess.run(['systemctl', 'is-active', target_svc], capture_output=True, text=True)
        if res.stdout.strip() == 'active': return

        Log.info(f"TRex Context Switch: Changing to {target_mode.upper()} mode ({target_svc})...")
        subprocess.run(['systemctl', 'stop', other_svc], check=False)
        time.sleep(1)
        
        if subprocess.run(['systemctl', 'start', target_svc], check=False).returncode != 0:
            Log.error(f"Failed to start {target_svc}! Is the systemd unit configured correctly?")
            sys.exit(1)
            
        Log.info("Waiting 30 seconds for DPDK and RPC server to initialize...")
        time.sleep(30)


# ─────────────────────────────────────────────────────────────
# 3. СБОР МЕТРИК (TELEMETRY - NON-BLOCKING)
# ─────────────────────────────────────────────────────────────
class TRexTelemetry:
    def __init__(self, log_name_base, profile_name):
        self.session_id = os.environ.get("PMI_RUN_ID", "manual")
        self.run_id = log_name_base
        self.profile = os.path.basename(profile_name)
        self.push_url = None
        
        mon = SharedConfig.get('nodes.monitor', {})
        if ip := mon.get('net', {}).get('ip'):
            port = mon.get('services', {}).get('victoria_api', {}).get('port', 8428)
            self.push_url = f"http://{ip}:{port}/api/v1/import/prometheus"
            Log.info(f"📡 Telemetry Push URL: {self.push_url}") 
        else:
            Log.warning("⚠️ Telemetry DISABLED: Monitor IP not found in global.yaml")

        self.queue = queue.Queue(maxsize=1000) 
        if self.push_url:
            self.worker = threading.Thread(target=self._worker_loop, daemon=True)
            self.worker.start()

    def _worker_loop(self):
        while True:
            try:
                lines = self.queue.get()
                if lines is None: break 
                
                payload = "\n".join(lines) + "\n"
                resp = requests.post(self.push_url, data=payload, timeout=2)
                
                if resp.status_code >= 400:
                    Log.error(f"🔴 VictoriaMetrics Error {resp.status_code}: {resp.text}")
                    
            except requests.exceptions.Timeout:
                pass 
            except Exception as e:
                Log.error(f"🔴 Telemetry Worker Exception: {e}")
            finally:
                self.queue.task_done()

    def push_stl(self, stats, ports):
        if not self.push_url: return
        timestamp = int(time.time() * 1000)
        lines = []
        for port in ports:
            if s := stats.get(port):
                lbl = f'run_id="{self.run_id}",session="{self.session_id}",profile="{self.profile}",port="{port}"'
                metrics = {
                    "netstorm_stl_tx_pps": s.get('tx_pps', 0),
                    "netstorm_stl_rx_pps": s.get('rx_pps', 0),
                    "netstorm_stl_tx_bps": s.get('tx_bps', 0),
                    "netstorm_stl_rx_bps": s.get('rx_bps', 0),
                    "netstorm_stl_l2_drops": max(0, s.get('opackets', 0) - s.get('ipackets', 0))
                }
                for k, v in metrics.items():
                    try: lines.append(f'{k}{{{lbl}}} {max(0.0, float(v))} {timestamp}')
                    except (ValueError, TypeError): pass
        self._send(lines)

    def push_astf(self, stats, ports):
        if not self.push_url: return
        timestamp = int(time.time() * 1000)
        lines = []
        lbl = f'run_id="{self.run_id}",session="{self.session_id}",profile="{self.profile}"'
        metrics = {}

        total_stats = stats.get('global', stats.get('total', {}))
        client = stats.get('traffic', {}).get('client', {})

        l2_tx_bps = total_stats.get('tx_bps', 0)
        l2_rx_bps = total_stats.get('rx_bps', 0)
        if l2_tx_bps == 0: l2_tx_bps = client.get('m_tx_bps', 0)
        if l2_rx_bps == 0: l2_rx_bps = client.get('m_rx_bps', 0)

        metrics.update({
            "netstorm_astf_active_flows": client.get('tcps_connattempt', 0) - client.get('tcps_closed', 0),
            "netstorm_astf_cps": client.get('tcps_connattempt', 0),
            "netstorm_astf_tx_bps": l2_tx_bps,
            "netstorm_astf_rx_bps": l2_rx_bps,
            "netstorm_astf_l7_drops": client.get('tcps_drops', 0) + client.get('tcps_conndrops', 0)
        })

        metrics.update({
            "netstorm_l2_tx_bps": l2_tx_bps,
            "netstorm_l2_rx_bps": l2_rx_bps,
            "netstorm_l2_drop_bps": total_stats.get('rx_drop_bps', 0)
        })

        if latency := stats.get('latency'):
            max_delays = []
            avg_delays = []
            for port_id, port_data in latency.items():
                if isinstance(port_data, dict) and 'hist' in port_data:
                    hist = port_data['hist']
                    max_delays.append(hist.get('max_usec', 0))
                    avg_delays.append(hist.get('s_avg', 0))
            if max_delays and avg_delays:
                metrics.update({
                    "netstorm_latency_max_ms": max(max_delays) / 1000.0,
                    "netstorm_latency_avg_ms": (sum(avg_delays) / len(avg_delays)) / 1000.0
                })

        client_traffic = stats.get('traffic', {}).get('client', {})
        tg_names = client_traffic.get('tg_names', {})
        malware = tg_names.get('malware', {})
        
        if malware:
            mc = malware.get('client', {})
            ms = malware.get('server', {})
            m_tx_tcp = mc.get('tcps_connattempt', 0)
            m_tx_udp = mc.get('udps_sndpkt', 0)
            malware_sent = m_tx_tcp + m_tx_udp
            
            m_drops_tcp = mc.get('tcps_drops', 0) + mc.get('tcps_testdrops', 0)
            m_udp_c2s_drops = max(0, m_tx_udp - ms.get('udps_rcvpkt', 0))
            m_udp_s2c_drops = max(0, ms.get('udps_sndpkt', 0) - mc.get('udps_rcvpkt', 0))
            ips_blocks = m_drops_tcp + m_udp_c2s_drops + m_udp_s2c_drops
            
            metrics.update({
                "netstorm_ips_sent": malware_sent,
                "netstorm_ips_blocked": ips_blocks
            })
            
        metrics.update({
            "netstorm_tcp_rexmit_pkts": client.get('tcps_sndrexmitpack', 0),
            "netstorm_tcp_rexmit_bytes": client.get('tcps_sndrexmitbyte', 0)
        })

        for k, v in metrics.items():
            if v is not None:
                try:
                    val = max(0.0, float(v))
                    lines.append(f'{k}{{{lbl}}} {val} {timestamp}')
                except (ValueError, TypeError):
                    pass

        self._send(lines)

    def _send(self, lines):
        if lines and self.push_url:
            try: self.queue.put_nowait(lines)
            except queue.Full: pass

    def stop(self):
        if self.push_url:
            try: self.queue.put_nowait(None)
            except: pass

# ─────────────────────────────────────────────────────────────
# 4. ДРАЙВЕР УПРАВЛЕНИЯ ТРАФИКОМ
# ─────────────────────────────────────────────────────────────
class TRexDriver:
    def __init__(self, profile_path, mult_str, duration, log_name_base, tunables):
        self.profile_path = profile_path
        self.mult_str = mult_str
        self.duration = duration
        self.tunables = tunables
        
        self.trex_ip    = SharedConfig.get('nodes.trex_node.net.ip', '127.0.0.1')
        self.ports      = SharedConfig.get('nodes.trex_node.net.trex_ports', [0, 1])
        self.sync_port  = SharedConfig.get('nodes.trex_node.services.zmq_sync.port', 4503)
        self.async_port = SharedConfig.get('nodes.trex_node.services.zmq_async.port', 4502)
        
        self.telemetry = TRexTelemetry(log_name_base, profile_path)
        self.svc_manager = TRexServiceManager()

    def detect_mode(self) -> str:   
        fname = os.path.basename(self.profile_path).lower()
        name_mode = 'unknown'
        if 'astf_' in fname: name_mode = 'astf'
        elif 'stl_' in fname: name_mode = 'stl'

        content_mode = 'unknown'
        try:
            with open(self.profile_path, 'r', encoding='utf-8') as f:
                content = f.read(4096)
                if 'trex.astf.api' in content:
                    content_mode = 'astf'
                elif 'trex.stl.api' in content or 'trex_stl_lib.api' in content:
                    content_mode = 'stl'
        except Exception as e:
            Log.warning(f"Failed to read profile for detection: {e}")

        final_mode = content_mode if content_mode != 'unknown' else (name_mode if name_mode != 'unknown' else 'stl')

        if content_mode != 'unknown':
            if name_mode == 'unknown':
                Log.warning(f"TRex: Поняли, что это {content_mode.upper()}, но имя '{fname}' ни о чем не говорит. Добавь префикс 'astf_' или 'stl_'.")
            elif name_mode != content_mode:
                Log.warning(f"TRex: Имя файла говорит '{name_mode.upper()}', а импорты '{content_mode.upper()}'. Верим импортам. Переименуй файл, не путай людей!")
        elif name_mode == 'unknown':
            Log.warning(f"TRex: Детектор не смог определить режим для '{fname}'. Запускаем как STL на свой страх и риск.")

        Log.info(f"TRex Mode Detection Result: {final_mode.upper()}")
        return final_mode

    def run(self):
        mode = self.detect_mode()
        Log.info(f"TRex Effective Config: profile={os.path.basename(self.profile_path)}, mult={self.mult_str}, dur={self.duration}s")
        Log.info(f"TRex Active Tunables: {json.dumps(self.tunables)}")
        self.svc_manager.ensure_mode(mode)
        
        if mode == 'astf':
            self._run_astf()
        else:
            self._run_stl()

    def _build_l3_config(self):
        l3_cfg = {}
        interfaces = SharedConfig.get('nodes.trex_node.net.interfaces', {})
        networks = SharedConfig.get('networks', {})

        for port_key, data in interfaces.items():
            if port_key.startswith('port_'):
                p_num = int(port_key.split('_')[1])
                src_ip = data.get('addr')
                gw_ip = networks.get(data.get('network_ref', ''), {}).get('gateway', {}).get('addr')
                if src_ip and gw_ip: l3_cfg[p_num] = {'ip': src_ip, 'gw': gw_ip}
                
        if not l3_cfg:
            Log.warning("Could not build L3 topology from global.yaml. Using defaults.")
            l3_cfg = {0: {'ip': '10.0.50.3', 'gw': '10.0.50.2'}, 1: {'ip': '10.0.70.2', 'gw': '10.0.70.1'}}
        return l3_cfg

    def _run_stl(self):
        import re  # ДОБАВЛЕНО ДЛЯ ПАРСИНГА MULT
        
        l3_config = self._build_l3_config()
        c = STLClient(verbose_level='error', server=self.trex_ip, sync_port=self.sync_port, async_port=self.async_port)
        
        stop_event = threading.Event()

        def cleanup():
            Log.warning("🔴 [TRex Driver] Caught termination signal. Setting stop flag for STL...")
            stop_event.set()
            
        SharedTrap.register(cleanup)

        # 🟢 АВТОСТОП: Инициализация переменных для Continuous Sweep
        auto_stop_enabled = str(self.tunables.get('auto_stop', 'false')).lower() in ['true', '1', 'yes']
        if auto_stop_enabled:
            Log.info("⚡ Auto-Stop (Continuous Sweep) is ENABLED. Will monitor RX saturation.")
        saturation_ticks = 0
        prev_rx_pps = 0

        try:
            c.connect()
            c.acquire(ports=self.ports, force=True)
            c.reset(ports=self.ports)
            
            c.set_service_mode(ports=self.ports, enabled=True)
            time.sleep(1)

            active_ports = []
            for p in self.ports:
                if cfg := l3_config.get(p):
                    Log.info(f"Port {p}: Configuring L3 (src: {cfg['ip']}, dst: {cfg['gw']})")
                    c.set_l3_mode(port=p, src_ipv4=cfg['ip'], dst_ipv4=cfg['gw'])
                    active_ports.append(p)

            if active_ports:
                Log.info("Triggering ARP resolve...")
                c.resolve(ports=active_ports)
                time.sleep(2)
                for p in active_ports: Log.success(f"Port {p}: L3 state updated.")

            c.set_service_mode(ports=self.ports, enabled=False)
            
            Log.info(f"Loading STL Profile: {os.path.basename(self.profile_path)}")
            profile = STLProfile.load_py(self.profile_path, tunables=self.tunables)
            
            c.add_streams(profile.get_streams(), ports=[self.ports[0]])
            
            # =========================================================
            # 🟢 RAMP-UP: УМНЫЙ СТАРТ НАГРУЗКИ
            # =========================================================
            if auto_stop_enabled:
                Log.info(f"📈 RAMP-UP: Включен линейный разгон до {self.mult_str} за {self.duration}s")
                # Парсим "20000" или "20mpps"
                match = re.match(r"([\d\.]+)(.*)", str(self.mult_str).strip())
                if match:
                    max_mult_val = float(match.group(1))
                    mult_suffix = match.group(2).strip()
                else:
                    max_mult_val = float(self.mult_str)
                    mult_suffix = ""
                    
                # Стартуем с 1% от потолка
                start_mult = f"{max_mult_val * 0.01:.2f}{mult_suffix}"
                c.start(ports=[self.ports[0]], mult=start_mult, duration=self.duration)
            else:
                c.start(ports=[self.ports[0]], mult=self.mult_str, duration=self.duration)
            
            start_ts = time.time()
            last_log_ts = 0
            session_peak_bps = 0.0

            while c.is_traffic_active():
                time.sleep(1)
                now = time.time()
                elapsed = int(now - start_ts)

                # =========================================================
                # 🟢 RAMP-UP: ШАГ ПОВЫШЕНИЯ НАГРУЗКИ (каждые 5 сек)
                # =========================================================
                if auto_stop_enabled and elapsed > 0 and elapsed % 5 == 0:
                    progress = min(1.0, elapsed / self.duration)
                    current_target_val = max_mult_val * progress
                    new_mult = f"{current_target_val:.2f}{mult_suffix}"
                    try:
                        c.update(ports=[self.ports[0]], mult=new_mult)
                    except Exception as e:
                        Log.warning(f"[{elapsed:3d}s] Failed to update TRex mult to {new_mult}: {e}")

                try:
                    stats = c.get_stats()
                    
                    if hasattr(self, 'telemetry') and self.telemetry.push_url:
                        if not self.telemetry.worker.is_alive():
                            Log.warning(f"[{elapsed:3d}s] TELEMETRY WORKER IS DEAD!")
                        self.telemetry.push_stl(stats, getattr(self, 'ports', [])) 

                    if now - last_log_ts >= 3:
                        total_stats = stats.get('total', {})
                        
                        tx_bps = total_stats.get('tx_bps', 0)
                        rx_bps = total_stats.get('rx_bps', 0)
                        tx_pps = total_stats.get('tx_pps', 0)
                        rx_pps = total_stats.get('rx_pps', 0)

                        opackets = total_stats.get('opackets', 0)
                        ipackets = total_stats.get('ipackets', 0)

                        drops_total = max(0, opackets - ipackets)
                        drop_pct = (drops_total / opackets * 100.0) if opackets > 0 else 0.0

                        if tx_bps > session_peak_bps:
                            session_peak_bps = tx_bps
                            
                        tx_str = f"{tx_bps/1e9:.2f}G" if tx_bps > 1e9 else f"{tx_bps/1e6:.1f}M"
                        rx_str = f"{rx_bps/1e9:.2f}G" if rx_bps > 1e9 else f"{rx_bps/1e6:.1f}M"
                        tx_p_str = f"{tx_pps/1e6:.2f}M" if tx_pps >= 1e6 else f"{tx_pps/1e3:.1f}K"
                        rx_p_str = f"{rx_pps/1e6:.2f}M" if rx_pps >= 1e6 else f"{rx_pps/1e3:.1f}K"
                        
                        sys.stdout.flush()
                        
                        Log.info(f"[{elapsed:3d}s] STL TRAFFIC | TX: {tx_str}bps ({tx_p_str}pps) | RX: {rx_str}bps ({rx_p_str}pps) | Drops: {drop_pct:.4f}%")                        
                        last_log_ts = now
                        
                        # =========================================================
                        # 🟢 АВТОСТОП ЛОГИКА (Continuous Sweep)
                        # =========================================================
                        if auto_stop_enabled and elapsed > 15:
                            # Достаем лимит, который мы прокинули из sc_logic (фоллбэк на 1.0%)
                            # (Если tunables распарсены до цикла, берем оттуда)
                            active_limit = float(tunables.get('auto_stop_limit', 1.0))

                            # Условие 1: Полка по throughput (RX не растет)
                            is_rx_stalled = tx_pps > 10000 and (rx_pps - prev_rx_pps) <= (prev_rx_pps * 0.02)
                            
                            # Условие 2: Реальные потери превышают НАШ ДИНАМИЧЕСКИЙ ЛИМИТ
                            is_dropping = drop_pct >= active_limit

                            if is_rx_stalled or is_dropping:
                                saturation_ticks += 1
                            else:
                                saturation_ticks = 0
                                
                            if saturation_ticks >= 3:
                                reason = f"Потери пробили {active_limit}%" if is_dropping else "Плато по RX"
                                Log.warning(f"🛑 AUTO-STOP: Зафиксирован аппаратный предел DUT ({reason}). Досрочная остановка.")
                                break
                                
                            prev_rx_pps = rx_pps

                except Exception as e:
                    Log.error(f"[{elapsed:3d}s] CRITICAL ASTF Stats Error: {e}")
                    import traceback
                    traceback.print_exc() 
                    sys.stdout.flush()

                if elapsed > self.duration + 5: 
                    Log.warning("Duration exceeded limit. Breaking loop.")
                    break

            if stop_event.is_set():
                Log.warning("STL Traffic loop aborted by Kill Switch. Executing safe shutdown sequence...")

            if c.is_connected():
                c.stop(ports=self.ports)
                try: 
                    final_stats = c.get_stats(ports=self.ports)
                    total = final_stats.get('total', {})
                    final_stats['tx_pkts'] = total.get('opackets', 0) 
                    final_stats['rx_pkts'] = total.get('ipackets', 0)
                    
                    if hasattr(self, 'telemetry'):
                        self.telemetry.push_stl(final_stats, self.ports)
                    
                    final_stats['custom_peak_bps'] = session_peak_bps

                    log_name_base = getattr(self.telemetry, 'run_id', 'unknown_run')
                    stats_filename = f"stats_{log_name_base}.json"
                    
                    session_id = os.environ.get("PMI_RUN_ID")
                    if session_id:
                        log_dir = os.path.join(SharedConfig.get('paths.logs', '/opt/pmi/logs'), session_id)
                    else:
                        log_dir = os.getcwd()
                    
                    os.makedirs(log_dir, exist_ok=True)
                    save_path = os.path.join(log_dir, stats_filename)
                    
                    Log.info(f"💾 Attempting to save JSON artifact to: {save_path}")
                    
                    with open(save_path, 'w', encoding='utf-8') as f:
                        json.dump(final_stats, f, indent=2)
                        f.flush()            
                        os.fsync(f.fileno()) 

                    Log.success(f"📊 [Telemetry] Final STL stats successfully dumped to {save_path}")

                except Exception as e: 
                    Log.error(f"⚠️ [FATAL I/O ERROR] Failed to process/write JSON: {e}")
                    
                c.release(ports=self.ports)
                
            if hasattr(self, 'telemetry'):
                self.telemetry.stop()
            
            c.disconnect()
            Log.success("TRex STL test finished gracefully.")

        except Exception as e:
            Log.error(f"Execution Error: {e}")
            sys.exit(1)

    def _run_astf(self):
        c = ASTFClient(server=self.trex_ip, sync_port=self.sync_port, async_port=self.async_port)
        
        stop_event = threading.Event()

        def cleanup():
            Log.warning("🔴 [TRex Driver] Caught termination signal. Setting stop flag...")
            stop_event.set()
            
        SharedTrap.register(cleanup)

        # 🟢 АВТОСТОП: Инициализация переменных
        auto_stop_enabled = str(self.tunables.get('auto_stop', 'false')).lower() in ['true', '1', 'yes']
        if auto_stop_enabled:
            Log.info("⚡ Auto-Stop (Continuous Sweep) is ENABLED. Will monitor RX BPS saturation.")
        saturation_ticks = 0
        prev_rx_bps = 0

        try:
            c.connect()
            c.reset()
            c.clear_stats()
            
            spec = importlib.util.spec_from_file_location("astf_profile", self.profile_path)
            astf_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(astf_mod)
            
            if 'ip_offset' not in self.tunables:
                self.tunables['ip_offset'] = SharedConfig.get('nodes.trex_node.net.ip_offset', '1.0.0.0')
            Log.info(f"Registering ASTF Profile: {os.path.basename(self.profile_path)} (ports={self.ports}, ip_offset={self.tunables.get('ip_offset')})")
            profile = astf_mod.register(tunables=self.tunables)
            
            c.load_profile(profile)
            Log.info(f"Starting ASTF traffic... CPS: {self.mult_str} x1000, Duration: {self.duration}s")
            latency_pps = self.tunables.get('latency_pps', 1000)
            c.start(mult=float(self.mult_str), duration=self.duration, latency_pps=latency_pps)
            
            start_ts = time.time()
            last_log_ts = 0
            last_tcp_attempt = 0 
            last_udp_flows = 0
            session_peak_bps = 0.0
            
            clean_stats = None
            udp_warning_shown = False

            while c.is_traffic_active() and not stop_event.is_set():
                time.sleep(1)
                now = time.time()
                elapsed = int(now - start_ts)
                time_left = self.duration - elapsed

                try:
                    stats = c.get_stats()
                    
                    if time_left <= 3 and clean_stats is None:
                        clean_stats = copy.deepcopy(stats)
                        try:
                            if hasattr(c, 'get_tg_names'):
                                tg_names = c.get_tg_names()
                                if tg_names:
                                    tg_stats = c.get_traffic_tg_stats(tg_names)
                                    if 'traffic' in clean_stats and 'client' in clean_stats['traffic']:
                                        clean_stats['traffic']['client']['tg_names'] = tg_stats
                        except Exception as e:
                            Log.error(f"⚠️ [Driver] Failed to fetch ASTF TG stats for snapshot: {e}")
                        Log.info("📸 Сделан чистый снимок метрик до начала Teardown-хвоста (Игнорируем RST-дропы)")
                    
                    if hasattr(self, 'telemetry') and self.telemetry.push_url:
                        if getattr(self.telemetry, 'worker', None) and self.telemetry.worker.is_alive():
                            self.telemetry.push_astf(stats, getattr(self, 'ports', [])) 

                    if now - last_log_ts >= 3:
                        time_delta = now - last_log_ts
                        total_stats = stats.get('global', stats.get('total', {}))
                        client = stats.get('traffic', {}).get('client', {})
                        server = stats.get('traffic', {}).get('server', {}) # Добавляем чтение сервера
                        
                        tx_bps = total_stats.get('tx_bps', 0)
                        rx_bps = total_stats.get('rx_bps', 0)
                        
                        if tx_bps == 0: tx_bps = client.get('m_tx_bps', 0)
                        if rx_bps == 0: rx_bps = client.get('m_rx_bps', 0)
                        
                        if tx_bps > session_peak_bps:
                            session_peak_bps = tx_bps
                            
                        tcp_attempt = client.get('tcps_connattempt', 0)
                        tcp_closed = client.get('tcps_closed', 0)
                        tcp_active = max(0, tcp_attempt - tcp_closed)
                        
                        # ИСТИННЫЙ ПОДСЧЕТ TCP-ПОТЕРЬ
                        tcp_drops = client.get('tcps_drops', 0) + client.get('tcps_conndrops', 0)
                        tcp_cps = (tcp_attempt - last_tcp_attempt) / time_delta
                        
                        udp_flows = client.get('udps_accepts', client.get('udps_sndpkt', 0))
                        
                        # Сырая разница для UDP (In-flight + Drops)
                        udp_c2s = max(0, client.get('udps_sndpkt', 0) - server.get('udps_rcvpkt', 0))
                        udp_s2c = max(0, server.get('udps_sndpkt', 0) - client.get('udps_rcvpkt', 0))
                        udp_drops_approx = udp_c2s + udp_s2c
                        
                        udp_cps = (udp_flows - last_udp_flows) / time_delta
                        
                        last_tcp_attempt = tcp_attempt
                        last_udp_flows = udp_flows
                        
                        tx_str = f"{tx_bps/1e9:.1f}G" if tx_bps > 1e9 else f"{tx_bps/1e6:.1f}M"
                        rx_str = f"{rx_bps/1e9:.1f}G" if rx_bps > 1e9 else f"{rx_bps/1e6:.1f}M"
                        
                        if elapsed < 3 or (tcp_cps <= 5 and udp_cps <= 5 and tcp_active == 0):
                            Log.info(f"[{elapsed:3d}s] ASTF INIT | Protocol Detection Phase... | TX: {tx_str}bps | RX: {rx_str}bps")
                        else:
                            is_tcp = tcp_cps > 5 or tcp_active > 0
                            is_udp = udp_cps > 5
                            
                            if is_udp and not udp_warning_shown:
                                Log.warning("WARNING Метрика UDP Drops (~) в реальном времени включает пакеты, находящиеся в обработке (in-flight). Точный расчет потерянных UDP-пакетов выполняется по завершении теста.")
                                udp_warning_shown = True
                            
                            if is_tcp and is_udp:
                                drop_str = f" | TCP Drops: {tcp_drops} | UDP Drops: ~{udp_drops_approx}"
                                Log.info(f"[{elapsed:3d}s] ASTF MIX | TCP Flows: {tcp_active} | UDP CPS: {udp_cps:.0f} | TX: {tx_str}bps | RX: {rx_str}bps{drop_str}")
                            elif is_udp:
                                Log.info(f"[{elapsed:3d}s] ASTF UDP | CPS: {udp_cps:.0f} | TX: {tx_str}bps | RX: {rx_str}bps | UDP Drops: ~{udp_drops_approx}")
                            else:
                                Log.info(f"[{elapsed:3d}s] ASTF TCP | Active Flows: {tcp_active} | TX: {tx_str}bps | RX: {rx_str}bps | TCP Drops: {tcp_drops}")

                        sys.stdout.flush()
                        last_log_ts = now

                        # 🟢 АВТОСТОП ЛОГИКА (Continuous Sweep & MAX_CC)
                        if auto_stop_enabled and elapsed > 15:
                            # Проверяем, какой это тест (по имени профиля)
                            if 'max_cc' in os.path.basename(self.profile_path).lower():
                                # ЛОГИКА ДЛЯ STATE TABLE EXHAUSTION (MAX_CC)
                                # 1. Коробка умерла: Лавинообразный рост TCP Drops (больше 0.1% от пула сессий, но не меньше 5000)
                                drop_threshold = max(5000, tcp_active * 0.001)
                                is_dropping_hard = tcp_drops > drop_threshold
                                
                                # 2. Коробка "в полке": сессии перестали расти (прирост < 0.05% за тик)
                                if 'prev_tcp_active' not in locals(): prev_tcp_active = 0
                                is_flows_stalled = tcp_active > 100000 and (tcp_active - prev_tcp_active) <= (prev_tcp_active * 0.0005)
                                prev_tcp_active = tcp_active
                                
                                if is_dropping_hard or is_flows_stalled:
                                    saturation_ticks += 1
                                else:
                                    saturation_ticks = 0
                                    
                                if saturation_ticks >= 3:
                                    reason = f"Лавинообразные потери ({tcp_drops} drops)" if is_dropping_hard else f"Плато активных сессий ({tcp_active} CC)"
                                    Log.warning(f"🛑 AUTO-STOP: Зафиксирован предел таблицы трансляций ({reason}). Завершаем тест досрочно.")
                                    break
                            elif 'emix' in os.path.basename(self.profile_path).lower():
                                # ЛОГИКА ДЛЯ EMIX / SOAK: останавливаем только при росте дропов выше порога
                                if 'prev_tcp_drops' not in locals(): prev_tcp_drops = 0
                                drops_delta = max(0, tcp_drops - prev_tcp_drops)
                                prev_tcp_drops = tcp_drops

                                if tcp_drops > 5000 and drops_delta > 500:
                                    saturation_ticks += 1
                                else:
                                    saturation_ticks = 0

                                if saturation_ticks >= 3:
                                    Log.warning(f"🛑 AUTO-STOP: Лавинообразный рост TCP Drops ({tcp_drops} total, +{drops_delta}/тик) на EMIX. Завершаем тест досрочно.")
                                    break
                            else:
                                # СТАНДАРТНАЯ ЛОГИКА ДЛЯ NDR (Проверка по RX BPS)
                                if tx_bps > 10_000_000 and (rx_bps - prev_rx_bps) <= (prev_rx_bps * 0.02):
                                    saturation_ticks += 1
                                else:
                                    saturation_ticks = 0
                                    
                                if saturation_ticks >= 3:
                                    Log.warning(f"🛑 AUTO-STOP: Обнаружено плато по RX BPS ({rx_str}bps). Достигнут предел DUT. Завершаем тест досрочно.")
                                    break 
                                    
                                prev_rx_bps = rx_bps

                except Exception as e:
                    Log.error(f"[{elapsed:3d}s] ASTF Stats Error: {e}")
                    sys.stdout.flush()

                if elapsed > self.duration + 5: 
                    Log.warning("Duration exceeded limit. Breaking loop.")
                    break

            if stop_event.is_set():
                 Log.warning("Traffic loop aborted by Kill Switch (SIGTERM/SIGINT received).")
            elif elapsed > self.duration + 5:
                 Log.warning(f"Traffic loop ended by Timeout. Elapsed: {elapsed}s, Limit: {self.duration + 5}s.")
            elif not c.is_traffic_active():
                 Log.success(f"Traffic loop ended. TRex finished transmission after {elapsed}s.")
            elif saturation_ticks >= 3:
                 Log.success(f"Traffic loop ended early via AUTO-STOP. Elapsed: {elapsed}s.")
            else:
                 Log.error(f"Traffic loop ended abnormally! Unknown reason. Elapsed: {elapsed}s.")
            
            if c.is_connected():
                c.stop()
                try: 
                    final_stats = clean_stats if clean_stats else c.get_stats()
                    
                    # === АДАПТЕР: Формируем единый DTO-контракт для Анализатора ===
                    #total = final_stats.get('global', final_stats.get('total', {}))
                    #client = final_stats.get('traffic', {}).get('client', {})
                    
                    # L2 Физика (Total Frames)
                    #final_stats['tx_pkts'] = total.get('opackets', 0) 
                    #final_stats['rx_pkts'] = total.get('ipackets', 0)
                    
                    # L7 Сессии (TCP)
                    #final_stats['tx_flows'] = client.get('tcps_connattempt', 0)
                    #final_stats['rx_flows'] = client.get('tcps_closed', 0)
                    # ===============================================================

                    if not clean_stats:
                        try:
                            if hasattr(c, 'get_tg_names'):
                                tg_names = c.get_tg_names()
                                if tg_names:
                                    tg_stats = c.get_traffic_tg_stats(tg_names)
                                    if 'traffic' in final_stats and 'client' in final_stats['traffic']:
                                        final_stats['traffic']['client']['tg_names'] = tg_stats
                                        Log.success("🎯 ASTF TG Stats successfully injected into telemetry payload.")
                        except Exception as e:
                            Log.error(f"⚠️ [Driver] Failed to fetch ASTF TG stats via RPC: {e}")

                    if hasattr(self, 'telemetry'):
                        self.telemetry.push_astf(final_stats, getattr(self, 'ports', []))
                    
                    final_stats['custom_peak_bps'] = session_peak_bps

                    log_name_base = getattr(self.telemetry, 'run_id', 'unknown_run')
                    
                    session_id = os.environ.get("PMI_RUN_ID", "unknown_session")
                    log_dir = os.path.join(SharedConfig.get('paths.logs', '/opt/pmi/logs'), session_id)
                    os.makedirs(log_dir, exist_ok=True)
                    
                    stats_filename = f"stats_{log_name_base}.json"
                    
                    with open(os.path.join(log_dir, stats_filename), 'w', encoding='utf-8') as f:
                        json.dump(final_stats, f, indent=2)
                        
                    Log.info(f"📊 [Telemetry] Final ASTF stats dumped to {stats_filename}")
                except Exception as e: 
                    Log.error(f"⚠️ Failed to dump final JSON telemetry: {e}")
            
            if hasattr(self, 'telemetry'):
                 self.telemetry.stop()
                 
            c.disconnect()
            Log.success("TRex ASTF test finished gracefully.")

        except Exception as e:
            Log.error(f"Execution Error: {e}")
            sys.exit(1)

# ─────────────────────────────────────────────────────────────
# 5. УТИЛИТЫ ДАННЫХ
# ─────────────────────────────────────────────────────────────
def parse_tunables(raw_json_str):
    try:
        params = json.loads(raw_json_str)
        for k, v in list(params.items()):
            if isinstance(v, str) and k.endswith('_pool'):
                try:
                    net = ipaddress.IPv4Network(v, strict=False)
                    prefix = k.replace('_pool', '')
                    
                    if net.num_addresses == 1:
                        params[f'{prefix}_start'] = str(net[0])
                        params[f'{prefix}_end'] = str(net[0])
                    else:
                        params[f'{prefix}_start'] = str(net[1])
                        params[f'{prefix}_end'] = str(net[-2])
                        
                    del params[k]
                    Log.info(f"TRex Adapter: Translated {k} to {prefix}_start/end")
                except Exception as e: 
                    Log.warning(f"Failed to parse subnet {v} for key {k}: {e}")
        return params
    except json.JSONDecodeError as e:
        Log.error(f"Failed to parse tunables JSON: {e}")
        return {}


# ─────────────────────────────────────────────────────────────
# MAIN ENTRY POINT
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if len(sys.argv) < 5:
        Log.error(f"Usage: {sys.argv[0]} <profile> <mult> <dur> <LOG_NAME_BASE> [tunables_json]")
        sys.exit(1)

    profile_path = sys.argv[1]
    mult_str     = sys.argv[2]
    duration     = int(sys.argv[3])
    log_name_base = sys.argv[4]
    
    tunables = parse_tunables(sys.argv[5]) if len(sys.argv) >= 6 else {}
    Log.info(f"TREX DRIVER START: {os.path.basename(profile_path)}")

    driver = TRexDriver(profile_path, mult_str, duration, log_name_base, tunables)
    driver.run()