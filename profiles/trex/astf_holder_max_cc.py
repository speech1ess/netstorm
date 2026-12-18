#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from trex.astf.api import *

class MaxCCProfile():
    def create_profile(self, c_start, c_end, s_start, s_end, resp_size, delay_usec, flow_size, ip_offset="1.0.0.0"):
        # HTTP Запрос - Полная имитация браузера (согласно профилю вендора)
        http_req_str = (
            f'GET /index.html HTTP/1.1\r\n'
            f'Host: {s_start}\r\n'
            f'Connection: Keep-Alive\r\n'
            f'User-Agent: Mozilla/4.0 (compatible; MSIE 7.0; Windows NT 5.1; SV1; .NET CLR 1.1.4322; .NET CLR 2.0.50727)\r\n'
            f'Accept: */*\r\n'
            f'Accept-Language: en-us\r\n'
            f'Accept-Encoding: gzip, deflate, compress\r\n\r\n'
        )
        http_req = http_req_str.encode('utf-8')
                    
        # HTTP Ответ - Имитация IIS сервера
        tags_bytes = 24
        body_padding = '*' * max(0, resp_size - tags_bytes)
        http_resp_str = (
            f'HTTP/1.1 200 OK\r\n'
            f'Server: Microsoft-IIS/6.0\r\n'
            f'Content-Type: text/html\r\n'
            f'Content-Length: {resp_size}\r\n\r\n'
            f'<html><pre>{body_padding}</pre></html>'
        )
        http_response = http_resp_str.encode('utf-8')

        # ---------------------------------------------------------
        # L7 конечные автоматы (ASTF Programs)
        # ---------------------------------------------------------
        
        # Программа Клиента (Задержка перенесена сюда!)
        prog_c = ASTFProgram()
        prog_c.set_var("i", flow_size)
        prog_c.set_label("a:")
        prog_c.send(http_req)
        prog_c.recv(len(http_response))
        prog_c.delay(delay_usec) # Задержка в микросекундах между транзакциями
        prog_c.jmp_nz("i", "a:")

        # Программа Сервера (Отвечает сразу, поддерживает Keep-Alive)
        prog_s = ASTFProgram()
        prog_s.set_var("i", flow_size)
        prog_s.set_label("a:")
        prog_s.recv(len(http_req))
        prog_s.send(http_response)
        prog_s.jmp_nz("i", "a:")
        prog_s.wait_for_peer_close()

        # ---------------------------------------------------------
        # Генерация IP и Твики TCP
        # ---------------------------------------------------------
        
        # Меняем rand на seq для корректной работы Receive-Side Scaling (RSS) на тестируемом СЗИ
        ip_gen_c = ASTFIPGenDist(ip_range=[c_start, c_end], distribution="seq")
        ip_gen_s = ASTFIPGenDist(ip_range=[s_start, s_end], distribution="seq")
        ip_gen = ASTFIPGen(glob=ASTFIPGenGlobal(ip_offset=ip_offset),
                           dist_client=ip_gen_c, dist_server=ip_gen_s)

        # Твики TCP стека TRex (Синхронизировано с таймингами вендора = 5000)
        glob_info = ASTFGlobalInfo()
        glob_info.tcp.rxbufsize = 65535
        glob_info.tcp.txbufsize = 65535
        glob_info.tcp.keepinit = 500
        glob_info.tcp.keepidle = 5000
        glob_info.tcp.keepintvl = 5000
        glob_info.tcp.delay_ack_msec = 4000

        # Сборка шаблонов (Оставляем ваш CPS, но лимит берем вендорский)
        template = ASTFTemplate(
            client_template=ASTFTCPClientTemplate(program=prog_c, ip_gen=ip_gen, limit=60000000, cps=1000, port=80),
            server_template=ASTFTCPServerTemplate(program=prog_s)
        )

        return ASTFProfile(default_ip_gen=ip_gen,
                           default_c_glob_info=glob_info,
                           default_s_glob_info=glob_info,
                           templates=template)

def register(tunables=None, **kwargs):
    """Точка входа для нашего оркестратора стенда"""
    if tunables is None: 
        tunables = {}

    # Забираем параметры оркестратора
    resp_size = int(tunables.get('size', 1)) * 1024
    
    # TRex ожидает микросекунды для prog.delay(). Переводим секунды из оркестратора.
    delay_usec = int(tunables.get('delay', 30)) * 1_000_000
    
    # Добавил flow_size (по умолчанию 1000 циклов, как было в вашем старом профиле)
    flow_size = int(tunables.get('flow_size', 1000))

    # Забираем IP пулы
    c_start = tunables.get('client_start', '15.0.0.1')
    c_end   = tunables.get('client_end', '15.7.255.254')
    s_start = tunables.get('server_start', '47.0.0.1')
    s_end   = tunables.get('server_end', '47.0.0.62')

    ip_offset = tunables.get('ip_offset', '1.0.0.0')
    return MaxCCProfile().create_profile(c_start, c_end, s_start, s_end, resp_size, delay_usec, flow_size, ip_offset=ip_offset)