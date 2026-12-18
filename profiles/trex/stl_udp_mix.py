from trex_stl_lib.api import *

class STLU2(object):
    def __init__(self):
        self.total_pps_base = 1000 

    def create_custom_stream(self, size, name, target_ip, src_ip_start, src_ip_end, pps, src_mac, dst_mac):
        # Заголовки: Eth(14) + IP(20) + UDP(8) + FCS(4) = 46 байта
        payload_len = max(0, size - 46)
        payload = 'X' * payload_len

        eth = Ether(src=src_mac, dst=dst_mac) if src_mac and dst_mac else Ether()

        # dport и sport ставим любые, VM их всё равно перезапишет
        # chksum=0 - отличная аппаратная оптимизация для UDP!
        pkt = eth / IP(src=src_ip_start, dst=target_ip) / UDP(dport=1025, sport=1025, chksum=0) / payload

        vm = STLScVmRaw([
            # 1. Абсолютный рандом Source IP (заменили TupleGen на FlowVar)
            STLVmFlowVar(name="src_ip", min_value=src_ip_start, max_value=src_ip_end, size=4, op="random"),
            STLVmWrFlowVar(fv_name="src_ip", pkt_offset="IP.src"),
            
            # 2. Рандомизация Source Port
            STLVmFlowVar(name="udp_sport", min_value=1025, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="udp_sport", pkt_offset="UDP.sport"),
            
            # 3. Рандомизация Destination Port (Ковровая бомбардировка)
            STLVmFlowVar(name="udp_dport", min_value=1, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="udp_dport", pkt_offset="UDP.dport"),

            # 4. Убираем сигнатуру статичного IP ID
            STLVmFlowVar(name="ip_id", min_value=1, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="ip_id", pkt_offset="IP.id"),

            # 5. Пересчитываем только чексумму IPv4 (UDP чексумма 0, её считать не надо)
            STLVmFixIpv4(offset="IP")
        ])

        return STLStream(
            name=name,
            packet=STLPktBuilder(pkt=pkt, vm=vm),
            mode=STLTXCont(pps=pps)
        )

    def get_streams(self, direction=0, **kwargs):
        # Защита от запуска на принимающем порту
        if direction == 1:
            return []

        # Берем адреса из раннера (с фоллбэком на дефолты)
        target_ip = kwargs.get("dst_ip", "10.0.70.2")
        src_start = kwargs.get("src_ip_start", "15.0.0.1")
        src_end   = kwargs.get("src_ip_end", "15.0.255.254")
        src_mac   = kwargs.get("src_mac")
        dst_mac   = kwargs.get("dst_mac")
        
        pkt_sizes = [64, 256, 512, 1024]
        
        # 4 потока (по одному на каждый размер пакета)
        num_streams = len(pkt_sizes)
        pps_per_stream = self.total_pps_base / num_streams

        streams = []
        for size in pkt_sizes:
            stream_name = f"udp_mix_{size}b"
            s = self.create_custom_stream(
                size, stream_name, target_ip, src_start, src_end, pps_per_stream, src_mac, dst_mac
            )
            streams.append(s)

        return streams

def register():
    return STLU2()