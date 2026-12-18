from trex_stl_lib.api import *

class STLMacroburst(object):
    
    def create_custom_stream(self, size, name, target_ip, src_ip_start, src_ip_end, src_mac, dst_mac, pps_per_stream):
        payload_len = max(0, size - 46)
        payload = 'X' * payload_len
        eth = Ether(src=src_mac, dst=dst_mac) if src_mac and dst_mac else Ether()
        pkt = eth / IP(src=src_ip_start, dst=target_ip) / UDP(dport=1025, sport=1025, chksum=0) / payload

        vm = STLScVmRaw([
            STLVmFlowVar(name="src_ip", min_value=src_ip_start, max_value=src_ip_end, size=4, op="random"),
            STLVmWrFlowVar(fv_name="src_ip", pkt_offset="IP.src"),
            STLVmFlowVar(name="udp_sport", min_value=1025, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="udp_sport", pkt_offset="UDP.sport"),
            STLVmFlowVar(name="udp_dport", min_value=1, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="udp_dport", pkt_offset="UDP.dport"),
            STLVmFlowVar(name="ip_id", min_value=1, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="ip_id", pkt_offset="IP.id"),
            STLVmFixIpv4(offset="IP")
        ])

        # Используем непрерывный режим передачи с явным PPS
        mode = STLTXCont(pps=pps_per_stream)

        return STLStream(
            name=name,
            packet=STLPktBuilder(pkt=pkt, vm=vm),
            mode=mode
        )

    def get_streams(self, direction=0, **kwargs):
        if direction == 1:
            return []

        t = kwargs.get('tunables', kwargs)

        target_ip = t.get("server_start", t.get("dst_ip", "10.0.70.2"))
        src_start = t.get("client_start", t.get("src_ip_start", "15.0.0.1"))
        src_end   = t.get("client_end", t.get("src_ip_end", "15.0.255.254"))
        src_mac   = t.get("src_mac")
        dst_mac   = t.get("dst_mac")
        
        # Берем скорость шторма прямо из YAML (без деления на пакеты)
        # Если не передали tunables.pps_total, берем 1 миллион pps
        pps_total = int(t.get("pps_total", 1000000)) 

        streams = []
        pkt_sizes = [64, 256, 512, 1024]
        
        # Делим скорость поровну между 4 потоками
        pps_per_stream = int(pps_total / len(pkt_sizes))

        for size in pkt_sizes:
            s_storm = self.create_custom_stream(
                size, f"storm_{size}b", target_ip, src_start, src_end, src_mac, dst_mac, pps_per_stream
            )
            streams.append(s_storm)

        return streams

def register():
    return STLMacroburst()