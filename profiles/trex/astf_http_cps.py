#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from trex.astf.api import *

class HttpCpsProfile():
    def create_profile(self, c_start, c_end, s_start, s_end, resp_size=1024, ip_offset="1.0.0.0"):
        # Формируем корректный HTTP-запрос (строка)
        http_req = (f'GET /index.html HTTP/1.1\r\n'
                    f'Host: {s_start}\r\n'
                    f'User-Agent: TRex-ASTF-CPS-Tester\r\n'
                    f'Accept: */*\r\n\r\n')
        
        # 🟢 Конвертируем запрос в байты!
        http_req_bytes = http_req.encode('utf-8')

        # Формируем HTTP-ответ (строка)
        tags_bytes = 24
        body_padding = '*' * max(0, resp_size - tags_bytes)
        http_response = (f'HTTP/1.1 200 OK\r\n'
                         f'Server: TRex-Server\r\n'
                         f'Content-Type: text/html\r\n'
                         f'Content-Length: {resp_size}\r\n\r\n'
                         f'<html><pre>{body_padding}</pre></html>')

        # 🟢 Конвертируем ответ в байты!
        http_resp_bytes = http_response.encode('utf-8')

        # --- Программа Клиента ---
        prog_c = ASTFProgram()
        prog_c.send(http_req_bytes)
        prog_c.recv(len(http_resp_bytes))
        # Клиент закроет соединение (отправит FIN) сразу после получения данных

        # --- Программа Сервера ---
        prog_s = ASTFProgram()
        prog_s.recv(len(http_req_bytes))
        prog_s.send(http_resp_bytes)
        prog_s.wait_for_peer_close() # Ждем FIN от клиента, затем шлем свой FIN

        # --- Генератор IP (Рандомизация для создания уникальных сессий) ---
        ip_gen_c = ASTFIPGenDist(ip_range=[c_start, c_end], distribution="rand")
        ip_gen_s = ASTFIPGenDist(ip_range=[s_start, s_end], distribution="rand")
        
        ip_gen = ASTFIPGen(glob=ASTFIPGenGlobal(ip_offset=ip_offset),
                           dist_client=ip_gen_c,
                           dist_server=ip_gen_s)

        # Собираем шаблоны
        template = ASTFTemplate(
            # 🟢 Добавили cps=1000 для унификации с Оркестратором
            client_template=ASTFTCPClientTemplate(program=prog_c, ip_gen=ip_gen, port=80, cps=1000),
            server_template=ASTFTCPServerTemplate(program=prog_s)
        )

        return ASTFProfile(default_ip_gen=ip_gen, templates=template)


def register(tunables=None, **kwargs):
    """Точка входа для TRex Runner"""
    if tunables is None: 
        tunables = {}

    # Читаем размер ответа из tunables (дефолт: 1 КБ, переводим в байты)
    resp_size = int(tunables.get('size', 1)) * 1024

    # Забираем IP пулы от Адаптера (твои фоллбэки на месте)
    c_start = tunables.get('client_start', '15.0.0.1')
    c_end   = tunables.get('client_end', '15.7.255.254')
    s_start = tunables.get('server_start', '47.0.0.1')
    s_end   = tunables.get('server_end', '47.0.0.62')

    ip_offset = tunables.get('ip_offset', '1.0.0.0')
    return HttpCpsProfile().create_profile(c_start, c_end, s_start, s_end, resp_size, ip_offset=ip_offset)