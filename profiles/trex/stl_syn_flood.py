from trex_stl_lib.api import *

class STLS1(object): # 🟢 Переименовали в S1
    def __init__(self):
        self.total_pps_base = 1000 

    def get_streams(self, direction=0, **kwargs):
        # Защита от отправки из внутреннего порта
        if direction == 1:
            return []

        # 🟢 Динамические пулы из раннера (с фоллбэком)
        target_ip    = kwargs.get("dst_ip", "10.0.70.2")
        src_ip_start = kwargs.get("src_ip_start", "15.0.0.1")
        src_ip_end   = kwargs.get("src_ip_end", "15.0.255.254")

        # --- 1. Легитимизация L2 / L3 / L4 ---
        dst_mac = kwargs.get("dst_mac")
        src_mac = kwargs.get("src_mac")
        eth = Ether(src=src_mac, dst=dst_mac) if dst_mac and src_mac else Ether()

        # Добавляем стандартные TCP Options. Это КРИТИЧНО для обхода Anti-DDoS эвристики!
        # Мимикрируем под стандартный стек Windows/Linux
        tcp_options = [('MSS', 1460), ('SAckOK', ''), ('WScale', 7)]

        # Формируем базу. Seq ставим любой (перезапишем в VM). Window size как у Windows.
        base_80  = eth / IP(src=src_ip_start, dst=target_ip) / TCP(dport=80,  sport=1025, flags="S", seq=1000, window=64240, options=tcp_options)
        base_443 = eth / IP(src=src_ip_start, dst=target_ip) / TCP(dport=443, sport=1025, flags="S", seq=1000, window=64240, options=tcp_options)

        # --- 2. Логика генерации (Field Engine) ---
        vm = STLScVmRaw([
            # 2.1 🟢 ЧЕСТНЫЙ РАНДОМ Source IP (убрали TupleGen)
            STLVmFlowVar(name="src_ip", min_value=src_ip_start, max_value=src_ip_end, size=4, op="random"),
            STLVmWrFlowVar(fv_name="src_ip", pkt_offset="IP.src"),
            
            # 2.2 🟢 ЧЕСТНЫЙ РАНДОМ Source Port
            STLVmFlowVar(name="tcp_sport", min_value=1025, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="tcp_sport", pkt_offset="TCP.sport"),

            # 2.3 Рандомизация IP.id (убираем сигнатуру id=1)
            STLVmFlowVar(name="ip_id", min_value=1, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="ip_id", pkt_offset="IP.id"),

            # 2.4 Рандомизация TCP Sequence Number (размер 4 байта)
            STLVmFlowVar(name="tcp_seq", min_value=1, max_value=0xFFFFFFFF, size=4, op="random"),
            STLVmWrFlowVar(fv_name="tcp_seq", pkt_offset="TCP.seq"),

            # 2.5 Фикс чексуммы IPv4 (Софтовый пересчет, он быстрый)
            STLVmFixIpv4(offset="IP"),

            # 2.6 КРИТИЧНО: Фикс чексуммы TCP (Аппаратный Offload)
            STLVmFixChecksumHw(l3_offset="IP", l4_offset="TCP", l4_type=CTRexVmInsFixHwCs.L4_TYPE_TCP)
        ])

        # --- 3. Сборка пакетов и потоков ---
        pkt_80  = STLPktBuilder(pkt=base_80, vm=vm)
        pkt_443 = STLPktBuilder(pkt=base_443, vm=vm)

        num_streams = 2
        pps_per_stream = self.total_pps_base / num_streams

        s80 = STLStream(
            name="syn_80",
            packet=pkt_80,
            mode=STLTXCont(pps=pps_per_stream)
        )

        s443 = STLStream(
            name="syn_443",
            packet=pkt_443,
            mode=STLTXCont(pps=pps_per_stream)
        )

        return [s80, s443]

def register():
    return STLS1() # 🟢 Возвращаем S1