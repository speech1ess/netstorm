#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from trex.astf.api import *

class UdpHammerProfile():
    def create_profile(self, c_start, c_end, s_start, s_end, frame_size=64, ip_offset="1.0.0.0"):
        # Расчет полезной нагрузки для UDP (Frame - Headers)
        # 4(FCS) + 14(Eth) + 20(IP) + 8(UDP) = 46 байт заголовков
        payload_size = max(1, frame_size - 46)
        
        # 🟢 ОБЯЗАТЕЛЬНО БАЙТЫ (b'x'), иначе Питон 3 и TRex поругаются
        udp_req = b'x' * payload_size
        udp_resp = b'y' * payload_size

        prog_c = ASTFProgram(stream=False) # stream=False означает UDP режим
        prog_c.send_msg(udp_req)
        prog_c.recv_msg(1)

        prog_s = ASTFProgram(stream=False)
        prog_s.recv_msg(1)
        prog_s.send_msg(udp_resp)

        # Генератор IP: Динамические пулы из оркестратора
        ip_gen_c = ASTFIPGenDist(ip_range=[c_start, c_end], distribution="rand")
        ip_gen_s = ASTFIPGenDist(ip_range=[s_start, s_end], distribution="rand")
        
        ip_gen = ASTFIPGen(glob=ASTFIPGenGlobal(ip_offset=ip_offset),
                           dist_client=ip_gen_c,
                           dist_server=ip_gen_s)
        
        # 🟢 Явно говорим серверу слушать порт 443
        assoc = ASTFAssociationRule(port=443)

        template = ASTFTemplate(
            client_template=ASTFTCPClientTemplate(program=prog_c, ip_gen=ip_gen, cps=1000, port=443),
            server_template=ASTFTCPServerTemplate(program=prog_s, assoc=assoc)
        )

        return ASTFProfile(default_ip_gen=ip_gen, templates=template)


def register(tunables=None, **kwargs):
    """Точка входа для TRex Runner"""
    if tunables is None: 
        tunables = {}

    # Читаем размер кадра (дефолт 64)
    size = int(tunables.get('size', 64))

    # Забираем IP пулы от Адаптера
    c_start = tunables.get('client_start', '15.0.0.1')
    c_end   = tunables.get('client_end', '15.7.255.254')
    s_start = tunables.get('server_start', '47.0.0.1')
    s_end   = tunables.get('server_end', '47.0.0.62')

    ip_offset = tunables.get('ip_offset', '1.0.0.0')
    return UdpHammerProfile().create_profile(c_start, c_end, s_start, s_end, frame_size=size, ip_offset=ip_offset)