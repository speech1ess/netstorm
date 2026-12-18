#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from trex.astf.api import *

class Prof1():
    def create_profile(self, c_start, c_end, s_start, s_end, ip_offset="1.0.0.0"):
        # Очень короткий обмен данными
        prog_c = ASTFProgram(stream=True)
        prog_c.send(b'c' * 64)    # 🟢 send вместо send_msg + 'b' для байтов
        prog_c.recv(1)            # 🟢 recv вместо recv_msg

        prog_s = ASTFProgram(stream=True)
        prog_s.recv(1)
        prog_s.send(b's' * 64)    # 🟢 send вместо send_msg

        # 🟢 Генератор IP: Динамические пулы из оркестратора
        ip_gen_c = ASTFIPGenDist(
            ip_range=[c_start, c_end], 
            distribution="rand"
        )
        
        ip_gen_s = ASTFIPGenDist(
            ip_range=[s_start, s_end], 
            distribution="rand"  # 'rand' чтобы нагрузка летела равномерно во все сервера
        )
        
        ip_gen = ASTFIPGen(
            glob=ASTFIPGenGlobal(ip_offset=ip_offset),
            dist_client=ip_gen_c,
            dist_server=ip_gen_s
        )

        template = ASTFTemplate(
            client_template=ASTFTCPClientTemplate(program=prog_c, ip_gen=ip_gen, cps=1000),     # 🟢 База: 1000 соединений в секунду
            server_template=ASTFTCPServerTemplate(program=prog_s)
        )

        return ASTFProfile(default_ip_gen=ip_gen, templates=template)


def register(tunables=None, **kwargs):
    """Точка входа для TRex Runner"""
    if tunables is None: 
        tunables = {}

    # 🟢 Забираем уже готовые стартовые/конечные IP из Адаптера
    # Оставляем адреса как фоллбэк для ручного запуска
    c_start = tunables.get('client_start', '15.0.0.1')
    c_end   = tunables.get('client_end', '15.7.255.254')
    s_start = tunables.get('server_start', '47.0.0.1')
    s_end   = tunables.get('server_end', '47.0.0.62')

    ip_offset = tunables.get('ip_offset', '1.0.0.0')
    return Prof1().create_profile(c_start, c_end, s_start, s_end, ip_offset=ip_offset)