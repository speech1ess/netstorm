#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from trex.astf.api import *

class HttpCpsProfile():
    def create_profile(self, c_start, c_end, s_start, s_end, ip_offset="1.0.0.0"):
        # 1. ПРОГРАММА КЛИЕНТА (HTTP GET)
        prog_c = ASTFProgram()
        
        # 🟢 Динамически подставляем IP сервера в заголовок Host
        http_req = (
            "GET / HTTP/1.1\r\n"
            f"Host: {s_start}\r\n"
            "User-Agent: TRex-ASTF-Bot\r\n"
            "Accept: */*\r\n"
            "Connection: close\r\n"
            "\r\n"
        )
        prog_c.send(http_req)
        prog_c.recv(1) 

        # 2. ПРОГРАММА СЕРВЕРА (HTTP 200 OK)
        prog_s = ASTFProgram()
        prog_s.recv(1)
        
        http_resp = (
            "HTTP/1.1 200 OK\r\n"
            "Server: TRex-Backend\r\n"
            "Content-Length: 13\r\n"
            "Connection: close\r\n"
            "\r\n"
            "Hello from RX"
        )
        prog_s.send(http_resp)

        # 3. ДИНАМИЧЕСКИЕ ГЕНЕРАТОРЫ IP
        ip_gen_client = ASTFIPGenDist(
            ip_range=[c_start, c_end],
            distribution="rand"
        )
        
        ip_gen_server = ASTFIPGenDist(
            ip_range=[s_start, s_end],
            distribution="rand" # 🟢 Изменили на rand для поддержки серверных пулов
        )
        
        ip_gen_global = ASTFIPGen(
            glob=ASTFIPGenGlobal(ip_offset=ip_offset),
            dist_client=ip_gen_client,
            dist_server=ip_gen_server
        )

        # 4. СОБИРАЕМ ШАБЛОН TCP
        template_c = ASTFTCPClientTemplate(program=prog_c, ip_gen=ip_gen_global, port=80)
        template_s = ASTFTCPServerTemplate(program=prog_s)

        return ASTFProfile(
            default_ip_gen=ip_gen_global, 
            templates=[ASTFTemplate(client_template=template_c, server_template=template_s)]
        )


def register(tunables=None, **kwargs):
    """Точка входа для TRex Runner"""
    if tunables is None: 
        tunables = {}

    # 🟢 Забираем готовые стартовые/конечные IP из Адаптера
    # Оставляем твои исходные адреса как фоллбэк
    c_start = tunables.get('client_start', '15.0.0.1')
    c_end   = tunables.get('client_end', '15.7.255.254')
    s_start = tunables.get('server_start', '10.0.70.2')
    s_end   = tunables.get('server_end', '10.0.70.2')

    ip_offset = tunables.get('ip_offset', '1.0.0.0')
    return HttpCpsProfile().create_profile(c_start, c_end, s_start, s_end, ip_offset=ip_offset)