from trex_stl_lib.api import *

class STLS3(object): # 🟢 Назвали строго по индексу сценария
    def __init__(self):
        self.total_pps_base = 1000 

    def get_streams(self, direction=0, **kwargs):
        # 1. Защита от стрельбы из внутреннего порта
        if direction == 1: 
            return list()

        # 2. 🟢 Динамические пулы из раннера (с фоллбэком)
        target_ip    = kwargs.get("dst_ip", "10.0.70.2")
        src_ip_start = kwargs.get("src_ip_start", "15.0.0.1")
        src_ip_end   = kwargs.get("src_ip_end", "15.0.255.254")

        # 3. MAC адресация
        dst_mac = kwargs.get("dst_mac")
        src_mac = kwargs.get("src_mac")
        eth = Ether(src=src_mac, dst=dst_mac) if dst_mac and src_mac else Ether()

        # Базовый пакет. dport=80 оставляем, бьем прицельно в веб-сервис
        base_pkt = eth / IP(src=src_ip_start, dst=target_ip) / \
                   TCP(dport=80, sport=1025, flags="R", seq=1, ack=1, window=64240)

        vm = STLScVmRaw([
            # 4.1 🟢 ЧЕСТНЫЙ РАНДОМ Source IP
            STLVmFlowVar(name="src_ip", min_value=src_ip_start, max_value=src_ip_end, size=4, op="random"),
            STLVmWrFlowVar(fv_name="src_ip", pkt_offset="IP.src"),
            
            # 4.2 🟢 ЧЕСТНЫЙ РАНДОМ Source Port
            STLVmFlowVar(name="tcp_sport", min_value=1025, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="tcp_sport", pkt_offset="TCP.sport"),

            # 4.3 Рандомим IP ID и TCP Seq (убираем статичные сигнатуры)
            STLVmFlowVar(name="ip_id", min_value=1, max_value=65535, size=2, op="random"),
            STLVmWrFlowVar(fv_name="ip_id", pkt_offset="IP.id"),
            
            STLVmFlowVar(name="tcp_seq", min_value=1, max_value=0xFFFFFFFF, size=4, op="random"),
            STLVmWrFlowVar(fv_name="tcp_seq", pkt_offset="TCP.seq"),

            # 4.4 🟢 МАГИЯ: Аппаратный пересчет контрольных сумм!
            STLVmFixIpv4(offset="IP"),
            STLVmFixChecksumHw(l3_offset="IP", l4_offset="TCP", l4_type=CTRexVmInsFixHwCs.L4_TYPE_TCP)
        ])

        return [STLStream(
            name="tcp_rst_flood",
            packet=STLPktBuilder(pkt=base_pkt, vm=vm), 
            mode=STLTXCont(pps=self.total_pps_base)
        )]

def register():
    return STLS3() # 🟢 Возвращаем правильный класс