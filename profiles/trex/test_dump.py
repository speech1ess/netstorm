import sys
import json
import importlib.util

profile_path = "/opt/pmi/profiles/trex/astf_pcap_emixer.py"
sys.path.insert(0, '/opt/trex/current/automation/trex_control_plane/interactive')

# Грузим твой профиль напрямую
spec = importlib.util.spec_from_file_location("astf_mod", profile_path)
astf_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(astf_mod)

# Эмулируем входящие tunables с включенной мальварью
tunables = {
    "inject_malware": 1,
    "pcap_list": [{"file": "iep/dns_0.pcap", "cps": 4}],
    "malware_list": [{"file": "iep/19900325.pcap", "cps": 10}]
}

profile = astf_mod.register(tunables=tunables)

# Выплевываем сырой JSON-контракт, который улетит в TRex
payload = profile.to_json()

# Ищем наши теги в дампе
for i, template in enumerate(payload.get('templates', [])):
    print(f"Template {i}: tg_name = {template.get('tg_name', 'MISSING!')}")