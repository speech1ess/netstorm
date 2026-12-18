#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from trex.astf.api import *

class MaxCCProfile():
    def create_profile(self, c_start, c_end, s_start, s_end, resp_size_bytes, keepalive_delay, ip_offset="1.0.0.0"):
        # 1. L7 Host Mismatch (RFC 9112)
        # Динамическая генерация Host под L4 IP в ASTF на лету убивает производительность генератора.
        # Легитимный паттерн для NGFW: использование FQDN целевого сервиса.
        # Необходимо добавить 'target-service.local' в разрешающие политики HTTP/App-Control NGFW.
        http_req_str = (f'GET /index.html HTTP/1.1\r\n'
                        f'Host: target-service.local\r\n'
                        f'Connection: Keep-Alive\r\n'
                        f'User-Agent: TRex-ASTF-MaxCC\r\n'
                        f'Accept: text/html,application/xhtml+xml\r\n\r\n')
        http_req = http_req_str.encode('utf-8')
        
        # 2. Строгая математика Content-Length (RFC 9112)
        tags_bytes = 24
        if resp_size_bytes < tags_bytes:
            # Предотвращение отрицательного паддинга при сверхмалых пейлоадах (size < 1)
            body_content = '*' * resp_size_bytes
            actual_length = resp_size_bytes
        else:
            padding_len = resp_size_bytes - tags_bytes
            body_content = f'<html><pre>{"*" * padding_len}</pre></html>'
            actual_length = resp_size_bytes
            
        http_resp_str = (f'HTTP/1.1 200 OK\r\n'
                         f'Server: TRex-ASTF\r\n'
                         f'Content-Type: text/html\r\n'
                         f'Content-Length: {actual_length}\r\n\r\n'
                         f'{body_content}')
        http_response = http_resp_str.encode('utf-8')
        
        # 3. Масштабирование циклов под новые тайминги
        # Расчет на 8 часов удержания (28800 сек). При delay=5 потребуется 5760 циклов.
        target_session_duration_sec = 28800
        pipeline_loops = int(target_session_duration_sec / keepalive_delay) if keepalive_delay > 0 else 1000

        # Программа Клиента
        prog_c = ASTFProgram()
        prog_c.set_var("i", pipeline_loops)
        prog_c.set_label("a:")
        prog_c.send(http_req)
        prog_c.recv(len(http_response))
        prog_c.jmp_nz("i", "a:")

        # Программа Сервера
        prog_s = ASTFProgram()
        prog_s.set_var("i", pipeline_loops)
        prog_s.set_label("a:")
        prog_s.recv(len(http_req))
        # Обход L7 таймаутов: частый обмен вместо длительного молчания
        prog_s.delay(keepalive_delay * 1000000) 
        prog_s.send(http_response)
        prog_s.jmp_nz("i", "a:")
        prog_s.wait_for_peer_close()

        # Генератор IP пулов
        ip_gen_c = ASTFIPGenDist(ip_range=[c_start, c_end], distribution="rand")
        ip_gen_s = ASTFIPGenDist(ip_range=[s_start, s_end], distribution="rand")
        ip_gen = ASTFIPGen(glob=ASTFIPGenGlobal(ip_offset=ip_offset),
                           dist_client=ip_gen_c, dist_server=ip_gen_s)

        # 4. RFC-совместимый TCP-стек
        glob_info = ASTFGlobalInfo()
        glob_info.tcp.rxbufsize = 65535
        glob_info.tcp.txbufsize = 65535
        glob_info.tcp.keepinit = 50000
        glob_info.tcp.keepidle = 50000
        glob_info.tcp.keepintvl = 50000
        # Ограничение по RFC 9293 (п. 3.4.4): не более 500 мс
        glob_info.tcp.delay_ack_msec = 500 

        template = ASTFTemplate(
            client_template=ASTFTCPClientTemplate(program=prog_c, ip_gen=ip_gen, limit=30000000, cps=1000, port=80),
            server_template=ASTFTCPServerTemplate(program=prog_s)
        )

        return ASTFProfile(default_ip_gen=ip_gen,
                           default_c_glob_info=glob_info,
                           default_s_glob_info=glob_info,
                           templates=template)

def register(tunables=None, **kwargs):
    if tunables is None: 
        tunables = {}

    resp_size = int(tunables.get('size', 1)) * 1024
    
    # Снижение задержки до 5 секунд для обхода Application Timeout
    delay = int(tunables.get('delay', 5))

    c_start = tunables.get('client_start', '15.0.0.1')
    c_end   = tunables.get('client_end', '15.7.255.254')
    s_start = tunables.get('server_start', '47.0.0.1')
    s_end   = tunables.get('server_end', '47.0.0.62')

    ip_offset = tunables.get('ip_offset', '1.0.0.0')
    return MaxCCProfile().create_profile(c_start, c_end, s_start, s_end, resp_size, delay, ip_offset=ip_offset)