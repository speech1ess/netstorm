from trex_stl_lib.api import *

class STLS2(object): # 🟢 Переименовали в S2
    def __init__(self):
        self.total_pps_base = 1000 

    def get_streams(self, direction=0, **kwargs):
        # Защита от запуска на RX-порту
        if direction == 1: 
            return list()

        # 🟢 Динамические пулы из конфига
        target_ip    = kwargs.get("dst_ip", "10.0.70.2")
        src_ip_start = kwargs.get("src_ip_start", "15.0.0.1")
        src_ip_end   = kwargs.get("src_ip_end", "15.0.255.254")

        dst_mac = kwargs.get("dst_mac")
        src_mac = kwargs.get("src_mac")
        eth = Ether(src=src_mac, dst=dst_mac) if dst_mac and src_mac else Ether()

        # Жестко задаем флаг 'A' (ACK). ack=1 в базе обязателен!
        base_pkt = eth / IP(src=src_ip_start, dst=target_ip) / \
                   TCP(dport=80, sport=1025, flags="A", seq=1, ack=1, window=64240)

        # --- ОЖИВЛЯЕМ ТРАФИК (Field Engine) ---
        vm = STLScVmRaw([
            # 1.1 🟢 ЧЕСТНЫЙ РАНДОМ Source IP (убрали TupleGen)
            STLVmFlowVar(name="src_ip", min_value=src_ip_start, max_value=src_ip_end, size=4, op="random"),
            STLVmWrFlowVar(fv_name="src_ip", pkt_offset="IP.src"),
            
            # 1.2 🟢 ЧЕСТНЫЙ РАНДОМ Source Port
            STLVmFlowVar(name="tcp_sport", min_value=1025, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="tcp_sport", pkt_offset="TCP.sport"),

            # 2. Ломаем сигнатуры (рандомим IP ID)
            STLVmFlowVar(name="ip_id", min_value=1, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="ip_id", pkt_offset="IP.id"),

            # 3. КРИТИЧНО ДЛЯ ACK: Рандомим Sequence и Acknowledgment номера
            STLVmFlowVar(name="tcp_seq", min_value=1, max_value=0xFFFFFFFF, size=4, op="random"),
            STLVmWrFlowVar(fv_name="tcp_seq", pkt_offset="TCP.seq"),
            STLVmFlowVar(name="tcp_ack", min_value=1, max_value=0xFFFFFFFF, size=4, op="random"),
            STLVmWrFlowVar(fv_name="tcp_ack", pkt_offset="TCP.ack"),

            # 4. Фикс чексумм (HW Offload для TCP - оставляем магию железа)
            STLVmFixIpv4(offset="IP"),
            STLVmFixChecksumHw(l3_offset="IP", l4_offset="TCP", l4_type=CTRexVmInsFixHwCs.L4_TYPE_TCP)
        ])

        streams = list()
        streams.append(
            STLStream(
                name="tcp_ack_flood", # 🟢 Дали осмысленное имя стриму
                packet=STLPktBuilder(pkt=base_pkt, vm=vm), 
                mode=STLTXCont(pps=self.total_pps_base)
            )
        )
        return streams

def register():
    return STLS2() # 🟢 Возвращаем S2