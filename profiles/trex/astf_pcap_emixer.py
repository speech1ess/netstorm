#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
from trex.astf.api import *

class UniversalMixProfile():
    def create_profile(self, c_start, c_end, s_start, s_end, rampup_sec, p_dir, pcap_list, ip_offset="1.0.0.0"):
        # 1. Инициализация генераторов IP-адресов
        ip_gen_c = ASTFIPGenDist(ip_range=[c_start, c_end], distribution="rand")
        ip_gen_s = ASTFIPGenDist(ip_range=[s_start, s_end], distribution="rand")
        ip_gen = ASTFIPGen(
            glob=ASTFIPGenGlobal(ip_offset=ip_offset),
            dist_client=ip_gen_c,
            dist_server=ip_gen_s
        )

        c_glob_info = ASTFGlobalInfo()
        c_glob_info.scheduler.rampup_sec = rampup_sec

        templates = []

        # 2. 🟢 Low-Level API с жестким маппингом портов (Association Rule)
        for pcap in pcap_list:
            full_path = os.path.join(p_dir, pcap['file'])
            cps = float(pcap['cps'])
            tg_name = pcap.get('tg_name', 'legit')

            prog_c = ASTFProgram(file=full_path, side='c')
            prog_s = ASTFProgram(file=full_path, side='s')

            kwargs_c = {
                'program': prog_c,
                'ip_gen': ip_gen,
                'cps': cps
            }
            kwargs_s = {
                'program': prog_s
            }

            # 🔴 КЛЮЧЕВОЙ ФИКС: Явный биндинг портов для обхода PCAP-коллизий
            if 'port' in pcap:
                target_port = int(pcap['port'])
                # Указываем клиенту, куда стучаться
                kwargs_c['port'] = target_port
                # Жестко биндим сервер слушать ИМЕННО этот порт
                kwargs_s['assoc'] = ASTFAssociationRule(port=target_port)

            c_temp = ASTFTCPClientTemplate(**kwargs_c)
            s_temp = ASTFTCPServerTemplate(**kwargs_s)

            # 3. Собираем шаблон с внедрением тега телеметрии
            template = ASTFTemplate(
                client_template=c_temp,
                server_template=s_temp,
                tg_name=tg_name
            )
            templates.append(template)

        # 4. Возвращаем профиль
        return ASTFProfile(
            default_ip_gen=ip_gen, 
            default_c_glob_info=c_glob_info,
            templates=templates
        )

def register(tunables=None, **kwargs):
    if tunables is None: tunables = {}

    c_start = tunables.get('client_start', '15.0.0.1')
    c_end   = tunables.get('client_end', '15.7.255.254')
    s_start = tunables.get('server_start', '48.0.0.1')
    s_end   = tunables.get('server_end', '48.0.255.254')
    
    rampup = int(tunables.get('rampup_sec', 100))
    p_dir = tunables.get('payload_dir', '/opt/pmi/payloads')
    
    pcap_list = []

    # 🟢 Собираем легитимный трафик из tunables и маркируем его
    base_pcaps = tunables.get('pcap_list', [{'file': 'syslog_udp_for_trex.pcap', 'cps': 1000.0}])
    for p in base_pcaps:
        p_copy = p.copy()
        p_copy['tg_name'] = 'legit'
        pcap_list.append(p_copy)

    # 🟢 МАГИЯ: ДИНАМИЧЕСКИЙ ИНЖЕКТ IPS OVERLAY (с маркировкой)
    if tunables.get('inject_malware') == 1:
        malware = tunables.get('malware_list', [])
        for m in malware:
            m_copy = m.copy()
            m_copy['tg_name'] = 'malware'
            pcap_list.append(m_copy)

    ip_offset = tunables.get('ip_offset', '1.0.0.0')
    return UniversalMixProfile().create_profile(c_start, c_end, s_start, s_end, rampup, p_dir, pcap_list, ip_offset=ip_offset)