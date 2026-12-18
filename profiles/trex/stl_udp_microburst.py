from trex_stl_lib.api import *
import socket
import struct

def ip2int(addr):
    return struct.unpack("!I", socket.inet_aton(addr))[0]

class STLMicroburst(object):
    
    def get_streams(self, direction=0, **kwargs):
        if direction == 1:
            return []

        # Забираем параметры напрямую из YAML
        t = kwargs.get('tunables', kwargs)

        src_start = t.get("client_start", t.get("src_ip_start", "15.0.0.1"))
        src_end   = t.get("client_end", t.get("src_ip_end", "15.0.255.254"))
        
        dst_start = t.get("server_start", t.get("dst_ip", "10.0.70.2"))
        dst_end   = t.get("server_end", dst_start) 

        src_mac = t.get("src_mac")
        dst_mac = t.get("dst_mac")
        
        # 🟢 Вот они, твои рули из YAML
        burst_size = int(t.get("burst_size", 15000))
        gap_usec   = int(t.get("gap_usec", 900))

        dst_start_int = ip2int(dst_start)
        dst_end_int = ip2int(dst_end)
        if dst_start_int > dst_end_int:
            dst_start, dst_end = dst_end, dst_start 

        eth = Ether(src=src_mac, dst=dst_mac) if src_mac and dst_mac else Ether()
        payload = 'X' * 22
        pkt = eth / IP(src=src_start, dst=dst_start) / UDP(dport=1025, sport=1025, chksum=0) / payload

        vm_instructions = [
            STLVmFlowVar(name="src_ip", min_value=src_start, max_value=src_end, size=4, op="random"),
            STLVmWrFlowVar(fv_name="src_ip", pkt_offset="IP.src"),
            
            STLVmFlowVar(name="dst_ip", min_value=dst_start, max_value=dst_end, size=4, op="random"),
            STLVmWrFlowVar(fv_name="dst_ip", pkt_offset="IP.dst"),
            
            STLVmFlowVar(name="udp_sport", min_value=1025, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="udp_sport", pkt_offset="UDP.sport"),
            
            STLVmFlowVar(name="udp_dport", min_value=1, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="udp_dport", pkt_offset="UDP.dport"),

            STLVmFlowVar(name="ip_id", min_value=1, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="ip_id", pkt_offset="IP.id"),

            STLVmFixIpv4(offset="IP")
        ]

        # Оставляем кэш на 4096 пакетов, иначе процессор TRex сдохнет на 8 Mpps
        vm = STLScVmRaw(vm_instructions, cache_size=4096)

        # 🟢 МАГИЯ ФИЗИКИ: 
        # percentage=100 означает: "Бей эту пачку (burst_size) на 100% скорости линка".
        # ibg=gap_usec означает: "Потом честно жди паузу из YAML".
        # Итоговая (средняя) скорость автоматически станет 10G или 40G согласно твоей математике.
        mode = STLTXMultiBurst(
            percentage=100,
            pkts_per_burst=burst_size, 
            count=100000000, 
            ibg=gap_usec
        )

        burst_stream = STLStream(
            name="pure_microbursts",
            packet=STLPktBuilder(pkt=pkt, vm=vm),
            mode=mode
        )

        return [burst_stream]

def register():
    return STLMicroburst()