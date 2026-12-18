"""
NetStorm NetOps / Mini-IPAM Read-Only API Router.
Читает /var/lib/netstorm-netops/state.json, а пока сборщик не запущен —
отдаёт реалистичный MOCK-слепок по мотивам SW-IEP и SW-INT-01 для согласования UI.
"""
import json
import subprocess
from pathlib import Path
from fastapi import APIRouter

router = APIRouter(prefix="/api/network", tags=["network"])

STATE_FILE = Path("/var/lib/netstorm-netops/state.json")
COLLECTOR_UNIT = "netstorm-netops-collect.service"


def _build_mock_state() -> dict:
    # SW-IEP: 32x100G (в sw-iep.cfg заняты 3..16 и 19..32; 1,2,17,18 пустые)
    sw_iep_known = {
        3:  ("lss-d1-nginx", "managed_active", "in_use", "up", "up", "access", None, [400], {"host": "netstorm-lss", "chassis": "d1", "iface": "ens29f0np0", "netns": "webserver"}, ["0c:42:a1:11:22:01"], None, []),
        4:  ("lss-d2-jmeter", "managed_active", "in_use", "up", "up", "access", None, [500], {"host": "netstorm-lss", "chassis": "d2", "iface": "ens29f1np1", "netns": "vlan500-jmeter"}, ["0c:42:a1:11:22:02"], None, []),
        5:  ("mitigator-n1-bond1-link1", "owned_hold", "admin_shutdown", "down", "down", "lag_member", "Port-Channel5", [400, 600], None, [], "Припаркован (Po5 shutdown)", []),
        6:  ("mitigator-n1-bond1-link2", "owned_hold", "admin_shutdown", "down", "down", "lag_member", "Port-Channel5", [400, 600], None, [], "Припаркован (Po5 shutdown)", []),
        7:  ("mitigator-n2-bond1-link1", "owned_hold", "admin_shutdown", "down", "down", "lag_member", "Port-Channel7", [400, 600], None, [], "Припаркован (Po7 shutdown)", []),
        8:  ("mitigator-n2-bond1-link2", "owned_hold", "admin_shutdown", "down", "down", "lag_member", "Port-Channel7", [400, 600], None, [], "Припаркован (Po7 shutdown)", []),
        9:  ("DUT_fw-kx1000-n1_bond1_link1", "owned_hold", "in_use", "up", "up", "lag_member", "Port-Channel9", [400], {"source": "lldp", "sysname": "pt-ngfw-3040", "port": "eth1"}, ["b8:ce:f6:30:40:01"], "Перекоммутировано с Kaspersky на PT NGFW 3040", ["description_stale"]),
        10: ("DUT_fw-kx1000-n1_bond1_link2", "owned_hold", "in_use", "up", "up", "lag_member", "Port-Channel9", [400], {"source": "lldp", "sysname": "pt-ngfw-3040", "port": "eth2"}, ["b8:ce:f6:30:40:02"], "Перекоммутировано с Kaspersky на PT NGFW 3040", ["description_stale"]),
        11: ("DUT_fw-kx1000-n2_bond1_link1", "owned_hold", "configured_down", "up", "down", "lag_member", "Port-Channel11", [400], None, [], "Касперский вытащен из стойки", ["link_down_configured"]),
        12: ("DUT_fw-kx1000-n2_bond1_link2", "owned_hold", "configured_down", "up", "down", "lag_member", "Port-Channel11", [400], None, [], "Касперский вытащен из стойки", ["link_down_configured"]),
        13: ("iep-pt-2010-ae2-node1-link1", "owned_hold", "configured_down", "up", "down", "lag_member", "Port-Channel13", [4093], None, [], None, []),
        14: ("iep-pt-2010-ae2-node1-link2", "owned_hold", "configured_down", "up", "down", "lag_member", "Port-Channel13", [4093], None, [], None, []),
        15: ("iep-pt-2010-ae2-node2-link1", "owned_hold", "configured_down", "up", "down", "lag_member", "Port-Channel15", [4093], None, [], None, []),
        16: ("iep-pt-2010-ae2-node2-link2", "owned_hold", "configured_down", "up", "down", "lag_member", "Port-Channel15", [4093], None, [], None, []),
        19: ("iep-ug-dcfw-3010-bond1-node2-link1", "owned_hold", "configured_down", "up", "down", "lag_member", "Port-Channel19", [4093], None, [], None, []),
        20: ("iep-ug-dcfw-3010-bond1-node2-link2", "owned_hold", "configured_down", "up", "down", "lag_member", "Port-Channel19", [4093], None, [], None, []),
        21: ("lss-b1-trex", "managed_active", "in_use", "up", "up", "none", None, [], {"host": "netstorm-lss", "chassis": "b1", "iface": "ens1f0np0", "netns": "root"}, ["98:03:9b:aa:10:01"], "FEC cl91 (RS)", []),
        22: ("lss-a2-trex", "managed_active", "in_use", "up", "up", "none", None, [], {"host": "netstorm-lss", "chassis": "a2", "iface": "ens25f1np1", "netns": "root"}, ["98:03:9b:aa:10:02"], "FEC cl91 (RS)", []),
        23: ("lss-a1-trex", "managed_active", "in_use", "up", "up", "none", None, [], {"host": "netstorm-lss", "chassis": "a1", "iface": "ens25f0np0", "netns": "root"}, ["98:03:9b:aa:10:03"], "FEC cl91 (RS)", []),
        24: ("lss-b2-trex", "managed_active", "in_use", "up", "up", "none", None, [], {"host": "netstorm-lss", "chassis": "b2", "iface": "ens1f1np1", "netns": "root"}, ["98:03:9b:aa:10:04"], "FEC off", []),
        25: ("lss-c1-trex-server", "managed_active", "in_use", "up", "up", "access", None, [447], {"host": "netstorm-lss", "chassis": "c1", "iface": "ens5f0np0", "netns": "root"}, ["98:03:9b:aa:10:05"], None, []),
        26: ("lss-c2-trex-client", "managed_active", "in_use", "up", "up", "access", None, [500], {"host": "netstorm-lss", "chassis": "c2", "iface": "ens5f1np1", "netns": "root"}, ["98:03:9b:aa:10:06"], None, []),
        27: ("[a.chetkarev]uplink_to_sw12_cisco_po30_l3", "shared_uplink", "in_use", "up", "up", "lag_member", "Port-Channel29", [600], {"source": "lldp", "sysname": "sw12-cisco", "port": "Hu1/0/30"}, ["00:1b:d5:ff:01:12"], "Общий аплинк на Cisco (25G/100G)", []),
        28: ("[a.chetkarev]uplink_to_sw12_cisco_po30_l4", "shared_uplink", "in_use", "up", "up", "lag_member", "Port-Channel29", [600], {"source": "lldp", "sysname": "sw12-cisco", "port": "Hu1/0/31"}, [], None, []),
        29: ("[a.chetkarev]uplink_to_sw12_cisco_po30_l1", "shared_uplink", "in_use", "up", "up", "lag_member", "Port-Channel29", [600], {"source": "lldp", "sysname": "sw12-cisco", "port": "Hu1/0/28"}, [], None, []),
        30: ("[a.chetkarev]uplink_to_sw12_cisco_po30_l2", "shared_uplink", "in_use", "up", "up", "lag_member", "Port-Channel29", [600], {"source": "lldp", "sysname": "sw12-cisco", "port": "Hu1/0/29"}, [], None, []),
        31: ("SW_Huawei-IEP-Stand-SW-INT-01_ET55_40GE0/0/5", "owned_hold", "admin_shutdown", "down", "down", "lag_member", "Port-Channel31", [2077], {"source": "config", "sysname": "SW-INT-01", "port": "40GE0/0/5"}, [], "Межсвитчевый линк (Po31 shut)", []),
        32: ("SW_Huawei-IEP-Stand-SW-INT-01_ET55_40GE0/0/6", "owned_hold", "admin_shutdown", "down", "down", "lag_member", "Port-Channel31", [2077], {"source": "config", "sysname": "SW-INT-01", "port": "40GE0/0/6"}, [], "Межсвитчевый линк (Po31 shut)", []),
    }

    sw_iep_ports = []
    for i in range(1, 33):
        if i in sw_iep_known:
            desc, scope, occ, adm, oper, mode, lag, vlans, peer, macs, note, drift = sw_iep_known[i]
        else:
            desc, scope, occ, adm, oper, mode, lag, vlans, peer, macs, note, drift = (
                "", "owned_hold", "free_candidate", "up", "down", "none", None, [], None, [], "Не описан в sw-iep.cfg", []
            )
        sw_iep_ports.append({
            "num": i,
            "id": f"Hu1/0/{i}",
            "name": f"HundredGigabitEthernet1/0/{i}",
            "group": "100G",
            "speed_gbps": 100,
            "oper_speed_gbps": 100 if oper == "up" else 0,
            "admin_state": adm,
            "oper_state": oper,
            "description": desc,
            "scope": scope,
            "occupancy": occ,
            "mode": mode,
            "lag": lag,
            "vlans": vlans,
            "peer": peer,
            "mac_count": len(macs),
            "macs": macs,
            "note": note,
            "drift": drift,
        })

    # SW-INT-01: 48x10G + 6x40G
    sw_int_ports = []
    sw_int_desc = {
        1: ("[a.pershin]iep-fw-pt2010-n1-bmc", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        2: ("[a.pershin]iep-fw-pt2010-n2-bmc", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        3: ("[a.pershin]iep-fw-pt2010-n1-mgmt", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        4: ("[a.pershin]iep-fw-pt2010-n2-mgmt", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        5: ("[a.pershin]LoadServer2", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        6: ("[a.pershin]iep-lss-mgmt", "managed_active", "in_use", "up", "up", "access", None, [205]),
        7: ("Specify interface description", "owned_hold", "untracked_active", "up", "up", "access", None, [2079]),
        8: ("[a.chetkarev]iep-fw-kx1000-n2-mgmt", "owned_hold", "configured_down", "up", "down", "access", None, [205]),
        9: ("[a.pershin]iep-fw-pt2050-n1-mgmt", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        10: ("[a.pershin]iep-fw-pt2050-n2-mgmt", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        11: ("[a.pershin]usergate-DCFW-E3010-node1-ipmi", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        12: ("[a.pershin]usergate-DCFW-E3010-node2-ipmi", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        13: ("x[d.ellert]-mitigator", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        14: ("[a.pershin]usergate-DCFW-E3010-node2-port0", "owned_hold", "in_use", "up", "up", "access", None, [205]),
        15: ("[a.pershin]usergate-DCFW-E1010-node1-ipmi", "owned_hold", "configured_down", "up", "down", "access", None, [205]),
        16: ("[a.pershin]usergate-DCFW-E1010-node2-ipmi", "owned_hold", "configured_down", "up", "down", "access", None, [205]),
        17: ("[a.pershin]usergate-DCFW-E1010-node1-port0", "owned_hold", "configured_down", "up", "down", "access", None, [205]),
        18: ("[a.pershin]usergate-DCFW-E1010-node2-port0", "owned_hold", "configured_down", "up", "down", "access", None, [205]),
        19: ("[a.pershin]iep-cont4-node1-mgmt", "shared_uplink", "in_use", "up", "up", "access", None, [205]),
        20: ("[a.pershin]iep-cont4-node2-mgmt", "shared_uplink", "in_use", "up", "up", "access", None, [205]),
        21: ("addos-n2_ens14f3", "owned_hold", "in_use", "up", "up", "lag_member", "Eth-Trunk30", [205]),
        22: ("addos-n1_ens14f3", "owned_hold", "in_use", "up", "up", "lag_member", "Eth-Trunk20", [205]),
        23: ("LSS-GE1", "managed_active", "in_use", "up", "up", "access", None, [2079]),
        24: ("addos-n1_ens14f1", "owned_hold", "in_use", "up", "up", "lag_member", "Eth-Trunk24", [400, 600]),
        25: ("addos-n1_ens14f0", "owned_hold", "in_use", "up", "up", "lag_member", "Eth-Trunk24", [400, 600]),
        26: ("addos-n2_ens14f0", "owned_hold", "in_use", "up", "up", "lag_member", "Eth-Trunk26", [400, 600]),
        27: ("addos-n2_ens14f1", "owned_hold", "in_use", "up", "up", "lag_member", "Eth-Trunk26", [400, 600]),
        28: ("addos-n1_ens14f2", "owned_hold", "in_use", "up", "up", "lag_member", "Eth-Trunk20", [205]),
        29: ("", "owned_hold", "free_candidate", "up", "down", "none", None, []),
        30: ("addos-n2_ens14f2", "owned_hold", "in_use", "up", "up", "lag_member", "Eth-Trunk30", [205]),
        47: ("uplink-sw_12_techroom-twe1/0/10", "shared_uplink", "in_use", "up", "up", "trunk", None, [205, 600, 2079]),
        48: ("uplink-stand-iep-eltex5410-twe1/0/48", "shared_uplink", "in_use", "up", "up", "trunk", None, [205, 2079]),
    }
    for i in range(1, 49):
        if i in sw_int_desc:
            desc, scope, occ, adm, oper, mode, lag, vlans = sw_int_desc[i]
            drift = ["untracked_active"] if occ == "untracked_active" else []
            macs = ["52:54:00:77:00:07"] if i == 7 else (["0c:42:a1:00:00:06"] if i == 6 else [])
        elif 31 <= i <= 46:
            tr = 31 if i <= 34 else (35 if i <= 38 else (39 if i <= 42 else 43))
            desc, scope, occ, adm, oper, mode, lag, vlans = (
                f"iep-stand-fw-legacy-{i}", "owned_hold", "admin_shutdown", "down", "down", "lag_member", f"Eth-Trunk{tr}", [400, 600]
            )
            drift, macs = [], []
        else:
            desc, scope, occ, adm, oper, mode, lag, vlans = ("", "owned_hold", "free_candidate", "up", "down", "none", None, [])
            drift, macs = [], []

        sw_int_ports.append({
            "num": i,
            "id": f"XG0/0/{i}",
            "name": f"XGigabitEthernet0/0/{i}",
            "group": "10G",
            "speed_gbps": 10,
            "oper_speed_gbps": 10 if oper == "up" else 0,
            "admin_state": adm,
            "oper_state": oper,
            "description": desc,
            "scope": scope,
            "occupancy": occ,
            "mode": mode,
            "lag": lag,
            "vlans": vlans,
            "peer": None,
            "mac_count": len(macs),
            "macs": macs,
            "note": "Шаблонное описание при активном линке" if i == 7 else None,
            "drift": drift,
        })

    sw_int_40g = [
        (1, "trex_server_iep", "owned_hold", "configured_down", "up", "down", "access", None, [447]),
        (2, "trex_nginx", "owned_hold", "configured_down", "up", "down", "access", None, [400]),
        (3, "", "owned_hold", "free_candidate", "up", "down", "none", None, []),
        (4, "", "owned_hold", "free_candidate", "up", "down", "none", None, []),
        (5, "SW_SW-IEP_Po31_link1", "owned_hold", "configured_down", "up", "down", "lag_member", "Eth-Trunk55", [2077]),
        (6, "SW_SW-IEP_Po31_link2", "owned_hold", "configured_down", "up", "down", "lag_member", "Eth-Trunk55", [2077]),
    ]
    for num, desc, scope, occ, adm, oper, mode, lag, vlans in sw_int_40g:
        sw_int_ports.append({
            "num": num,
            "id": f"40GE0/0/{num}",
            "name": f"40GE0/0/{num}",
            "group": "40G",
            "speed_gbps": 40,
            "oper_speed_gbps": 40 if oper == "up" else 0,
            "admin_state": adm,
            "oper_state": oper,
            "description": desc,
            "scope": scope,
            "occupancy": occ,
            "mode": mode,
            "lag": lag,
            "vlans": vlans,
            "peer": None,
            "mac_count": 0,
            "macs": [],
            "note": None,
            "drift": [],
        })

    all_ports = sw_iep_ports + sw_int_ports
    mac_table = [
        {"mac": "0c:42:a1:11:22:01", "vendor": "Mellanox (netstorm-lss d1)", "switch": "sw-iep", "port": "Hu1/0/3", "vlan": 400, "type": "dynamic"},
        {"mac": "0c:42:a1:11:22:02", "vendor": "Mellanox (netstorm-lss d2)", "switch": "sw-iep", "port": "Hu1/0/4", "vlan": 500, "type": "dynamic"},
        {"mac": "b8:ce:f6:30:40:01", "vendor": "PT NGFW 3040 (mock)", "switch": "sw-iep", "port": "Hu1/0/9", "vlan": 400, "type": "dynamic"},
        {"mac": "b8:ce:f6:30:40:02", "vendor": "PT NGFW 3040 (mock)", "switch": "sw-iep", "port": "Hu1/0/10", "vlan": 400, "type": "dynamic"},
        {"mac": "98:03:9b:aa:10:05", "vendor": "Mellanox (TRex server c1)", "switch": "sw-iep", "port": "Hu1/0/25", "vlan": 447, "type": "dynamic"},
        {"mac": "98:03:9b:aa:10:06", "vendor": "Mellanox (TRex client c2)", "switch": "sw-iep", "port": "Hu1/0/26", "vlan": 500, "type": "dynamic"},
        {"mac": "00:1b:d5:ff:01:12", "vendor": "Cisco (sw12 uplink)", "switch": "sw-iep", "port": "Hu1/0/27", "vlan": 600, "type": "dynamic"},
        {"mac": "0c:42:a1:00:00:06", "vendor": "netstorm-lss mgmt", "switch": "sw-int-01", "port": "XG0/0/6", "vlan": 205, "type": "dynamic"},
        {"mac": "52:54:00:77:00:07", "vendor": "Unknown (KVM/QEMU?)", "switch": "sw-int-01", "port": "XG0/0/7", "vlan": 2079, "type": "dynamic"},
    ]

    alerts = [
        {"severity": "warn", "switch": "sw-iep", "object": "Hu1/0/9, Hu1/0/10", "code": "description_stale", "message": "LLDP/заметка указывает на PT NGFW 3040, но в конфиге всё ещё DUT_fw-kx1000-n1"},
        {"severity": "crit", "switch": "sw-int-01", "object": "XG0/0/7", "code": "untracked_active", "message": "Линк UP и есть MAC (52:54:00:77:00:07), но описание шаблонное ('Specify interface description')"},
        {"severity": "info", "switch": "sw-iep", "object": "Hu1/0/11, Hu1/0/12", "code": "link_down_configured", "message": "Порты настроены на DUT_fw-kx1000-n2, но линк DOWN (возможный резерв под перекоммутацию)"},
    ]

    return {
        "schema_version": 1,
        "is_mock": True,
        "meta": {
            "generated_at": "MOCK (сборщик ещё не подключён)",
            "collector_host": "netstorm-lss",
            "active_stand_mode": "trex100_jm",
            "duration_sec": 0.0,
            "sources": {
                "sw-iep": {"status": "mock", "mgmt_ip": "10.207.128.21", "vendor": "Eltex"},
                "sw-int-01": {"status": "mock", "mgmt_ip": "10.207.128.20", "vendor": "Huawei"},
            },
        },
        "summary": {
            "ports_total": len(all_ports),
            "ports_up": sum(1 for p in all_ports if p["oper_state"] == "up"),
            "free_candidates": sum(1 for p in all_ports if p["occupancy"] == "free_candidate"),
            "ports_shutdown": sum(1 for p in all_ports if p["occupancy"] == "admin_shutdown"),
            "alerts_count": len(alerts),
        },
        "switches": {
            "sw-iep": {
                "name": "SW-IEP",
                "vendor": "Eltex",
                "mgmt_ip": "10.207.128.21",
                "port_groups": ["100G"],
                "vrfs": ["default", "VRF-INT-IEP", "VRF-EXT-IEP", "VRF-X"],
                "ports": sw_iep_ports,
                "routes": [
                    {"vrf": "default", "prefix": "10.0.0.0/8", "next_hop": "10.207.128.1", "description": "OOB / MGMT"},
                    {"vrf": "VRF-EXT-IEP", "prefix": "10.0.40.0/29", "next_hop": "10.0.60.5", "description": "Через DUT -> SERVER-SITE"},
                    {"vrf": "VRF-EXT-IEP", "prefix": "10.0.70.0/29", "next_hop": "10.0.60.5", "description": "Через DUT -> TREX-S"},
                    {"vrf": "VRF-EXT-IEP", "prefix": "15.0.0.0/8", "next_hop": "10.0.50.3", "description": "TRex Client pool"},
                    {"vrf": "VRF-EXT-IEP", "prefix": "172.17.0.0/16", "next_hop": "10.0.50.4", "description": "JMeter source pool"},
                    {"vrf": "VRF-EXT-IEP", "prefix": "47.0.0.0/8", "next_hop": "10.0.60.5", "description": "Через DUT -> TRex Server pool"},
                    {"vrf": "VRF-INT-IEP", "prefix": "10.0.50.0/29", "next_hop": "10.0.40.5", "description": "Через DUT -> EXTERNAL-TRAFFIC"},
                    {"vrf": "VRF-INT-IEP", "prefix": "10.0.60.0/29", "next_hop": "10.0.40.5", "description": "Через DUT -> CLIENT-SITE"},
                    {"vrf": "VRF-INT-IEP", "prefix": "15.0.0.0/8", "next_hop": "10.0.40.5", "description": "Через DUT -> TRex Client"},
                    {"vrf": "VRF-INT-IEP", "prefix": "47.0.0.0/8", "next_hop": "10.0.70.2", "description": "TRex Server pool"},
                ],
            },
            "sw-int-01": {
                "name": "SW-INT-01",
                "vendor": "Huawei",
                "mgmt_ip": "10.207.128.20",
                "port_groups": ["10G", "40G"],
                "vrfs": ["default"],
                "ports": sw_int_ports,
                "routes": [
                    {"vrf": "default", "prefix": "0.0.0.0/0", "next_hop": "10.207.128.1", "description": "Default gateway"},
                    {"vrf": "default", "prefix": "15.0.0.0/8", "next_hop": "10.0.50.3", "description": "TRex-C (legacy)"},
                    {"vrf": "default", "prefix": "47.0.0.0/8", "next_hop": "10.0.70.2", "description": "TRex-S (legacy)"},
                ],
            },
        },
        "ipam": [
            {
                "vlan": 400,
                "name": "SERVER-SITE-IEP",
                "vrf": "VRF-INT-IEP",
                "subnet": "10.0.40.0/29",
                "gateway": "10.0.40.2",
                "usable_total": 6,
                "allocations": [
                    {"ip": "10.0.40.1", "role": "victim_nginx", "node": "netstorm-lss (d1 / webserver)", "source": "global.yaml"},
                    {"ip": "10.0.40.2", "role": "gateway", "node": "SW-IEP (vlan 400)", "source": "sw-iep.cfg"},
                    {"ip": "10.0.40.5", "role": "dut_int", "node": "DUT (PT NGFW / NGFW)", "source": "test_program_ngfw_iep.yaml"},
                ],
                "free_ips": ["10.0.40.3", "10.0.40.4", "10.0.40.6"],
                "endpoints": ["sw-iep:Hu1/0/3 (access)", "sw-iep:Port-Channel9 (trunk)", "sw-iep:Port-Channel11 (trunk)", "sw-int-01:40GE0/0/2 (access)"],
            },
            {
                "vlan": 447,
                "name": "TREX-IEP",
                "vrf": "VRF-INT-IEP",
                "subnet": "10.0.70.0/29",
                "gateway": "10.0.70.1",
                "usable_total": 6,
                "allocations": [
                    {"ip": "10.0.70.1", "role": "gateway", "node": "SW-IEP (vlan 447)", "source": "sw-iep.cfg"},
                    {"ip": "10.0.70.2", "role": "trex_server", "node": "netstorm-lss (c1)", "source": "global.yaml"},
                ],
                "free_ips": ["10.0.70.3", "10.0.70.4", "10.0.70.5", "10.0.70.6"],
                "endpoints": ["sw-iep:Hu1/0/25 (access)", "sw-int-01:40GE0/0/1 (access)"],
            },
            {
                "vlan": 500,
                "name": "EXTERNAL-TRAFFIC-IEP",
                "vrf": "VRF-EXT-IEP",
                "subnet": "10.0.50.0/29",
                "gateway": "10.0.50.2",
                "usable_total": 6,
                "allocations": [
                    {"ip": "10.0.50.2", "role": "gateway", "node": "SW-IEP (vlan 500)", "source": "sw-iep.cfg"},
                    {"ip": "10.0.50.3", "role": "trex_client", "node": "netstorm-lss (c2)", "source": "global.yaml"},
                    {"ip": "10.0.50.4", "role": "jmeter", "node": "netstorm-lss (d2 / vlan500-jmeter)", "source": "global.yaml"},
                ],
                "free_ips": ["10.0.50.1", "10.0.50.5", "10.0.50.6"],
                "endpoints": ["sw-iep:Hu1/0/4 (access)", "sw-iep:Hu1/0/26 (access)"],
            },
            {
                "vlan": 600,
                "name": "IEP-CLIENT-SITE",
                "vrf": "VRF-EXT-IEP",
                "subnet": "10.0.60.0/29",
                "gateway": "10.0.60.2",
                "usable_total": 6,
                "allocations": [
                    {"ip": "10.0.60.2", "role": "gateway", "node": "SW-IEP (vlan 600)", "source": "sw-iep.cfg"},
                    {"ip": "10.0.60.5", "role": "dut_ext", "node": "DUT (PT NGFW / NGFW)", "source": "test_program_ngfw_iep.yaml"},
                ],
                "free_ips": ["10.0.60.1", "10.0.60.3", "10.0.60.4", "10.0.60.6"],
                "endpoints": ["sw-iep:Port-Channel29 (trunk, uplink)", "sw-int-01:Eth-Trunk24/26 (trunk)"],
            },
            {
                "vlan": 205,
                "name": "STAND-MGMT-BMC",
                "vrf": "default",
                "subnet": "mgmt / bmc",
                "gateway": "—",
                "usable_total": 0,
                "allocations": [],
                "free_ips": [],
                "endpoints": ["sw-int-01:XG0/0/1..6, 8..20 (access)", "sw-int-01:Eth-Trunk20/21/30 (access)"],
            },
        ],
        "mac_table": mac_table,
        "alerts": alerts,
    }


@router.get("/state")
async def get_network_state():
    if STATE_FILE.is_file():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            data["is_mock"] = False
            return data
        except Exception as exc:
            mock = _build_mock_state()
            mock["load_error"] = f"Ошибка чтения {STATE_FILE}: {exc}"
            return mock
    return _build_mock_state()


@router.post("/refresh")
async def trigger_network_refresh():
    chk = subprocess.run(
        ["systemctl", "list-unit-files", COLLECTOR_UNIT],
        capture_output=True, text=True, timeout=5
    )
    if COLLECTOR_UNIT not in chk.stdout:
        return {
            "ok": False,
            "status": "not_configured",
            "message": f"Юнит {COLLECTOR_UNIT} ещё не развёрнут (работает режим макета).",
        }
    res = subprocess.run(
        ["systemctl", "start", "--no-block", COLLECTOR_UNIT],
        capture_output=True, text=True, timeout=5
    )
    if res.returncode != 0:
        return {"ok": False, "status": "error", "message": res.stderr.strip() or "Failed to start collector"}
    return {"ok": True, "status": "started", "message": "Сбор данных со свитчей запущен в фоне."}


@router.get("/refresh/status")
async def get_refresh_status():
    res = subprocess.run(
        ["systemctl", "show", COLLECTOR_UNIT, "--property=ActiveState,SubState,Result,ExecMainExitTimestamp"],
        capture_output=True, text=True, timeout=5
    )
    info = {}
    for ln in res.stdout.splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            info[k] = v
    active = info.get("ActiveState") in ("activating", "active")
    return {
        "running": active,
        "state": info.get("ActiveState", "unknown"),
        "result": info.get("Result", ""),
        "finished_at": info.get("ExecMainExitTimestamp", ""),
    }


import os
import re as _re
import threading
from datetime import datetime
import yaml
from fastapi import HTTPException
from pydantic import BaseModel

_NETOPS_DUTS_DIR = Path("/opt/pmi/iac/roles/09_netops/vars/duts")
_NETOPS_PLAYBOOK = "/opt/pmi/iac/ops_netops_apply.yml"
_SESSION_STATE_PATH = Path("/opt/pmi/.session_state.json")
_NETOPS_SWITCH_LOCK = threading.Lock()
_NETOPS_SWITCH_STATE = {
    "running": False,
    "target": None,
    "ok": None,
    "error": None,
    "started_at": None,
    "finished_at": None,
    "output_tail": "",
}


class NetopsProfileReq(BaseModel):
    profile: str


def _read_netops_calib_meta() -> dict:
    res = {"calibration": None, "vlan500_vrf": None, "state_at": None}
    if STATE_FILE.is_file():
        try:
            m = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("meta", {})
            res["calibration"] = m.get("sw_iep_calibration")
            res["vlan500_vrf"] = m.get("sw_iep_vlan500_vrf")
            res["state_at"] = m.get("generated_at")
        except Exception:
            pass
    return res


def _list_netops_profiles() -> list:
    items = []
    if _NETOPS_DUTS_DIR.is_dir():
        for f in sorted(_NETOPS_DUTS_DIR.glob("*.yml")):
            try:
                raw = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                spec = raw.get("dut_spec") or {}
                name = str(spec.get("name") or f.stem).strip()
                items.append({
                    "name": name,
                    "description": str(spec.get("description") or "").strip(),
                    "mode": str(spec.get("mode") or "dut").strip(),
                    "draft": bool(spec.get("draft", False)),
                })
            except Exception:
                continue
    items.sort(key=lambda x: (0 if x["mode"] == "bypass" else 1, 1 if x["draft"] else 0, x["name"]))
    return items


def _is_test_session_active() -> bool:
    if not _SESSION_STATE_PATH.is_file():
        return False
    try:
        data = json.loads(_SESSION_STATE_PATH.read_text(encoding="utf-8"))
        pid = data.get("pid")
        if isinstance(pid, int) and pid > 0:
            try:
                os.kill(pid, 0)
                return True
            except ProcessLookupError:
                return False
            except PermissionError:
                return True
        st = str(data.get("status", "")).lower()
        return st in ("running", "starting", "stopping", "active")
    except Exception:
        return True


def _run_netops_profile_worker(profile: str, want_calib: bool) -> None:
    try:
        cmd = [
            "sudo", "-H", "-u", "ansible",
            "env", "ANSIBLE_CONFIG=/opt/pmi/iac/ansible.cfg",
            "/usr/bin/ansible-playbook", _NETOPS_PLAYBOOK,
            "-e", f"dut_profile={profile}",
        ]
        res = subprocess.run(
            cmd, cwd="/opt/pmi/iac", capture_output=True, text=True, timeout=180
        )
        out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
        tail = "\n".join(out.splitlines()[-15:])
        if res.returncode == 0:
            cur_calib = _read_netops_calib_meta().get("calibration")
            if cur_calib is not want_calib:
                subprocess.run(
                    ["systemctl", "start", COLLECTOR_UNIT],
                    capture_output=True, text=True, timeout=90
                )
            with _NETOPS_SWITCH_LOCK:
                _NETOPS_SWITCH_STATE.update({
                    "running": False,
                    "ok": True,
                    "error": None,
                    "finished_at": datetime.now().isoformat(timespec="seconds"),
                    "output_tail": tail,
                })
        else:
            with _NETOPS_SWITCH_LOCK:
                _NETOPS_SWITCH_STATE.update({
                    "running": False,
                    "ok": False,
                    "error": f"ansible-playbook exited with code {res.returncode}",
                    "finished_at": datetime.now().isoformat(timespec="seconds"),
                    "output_tail": tail,
                })
    except Exception as exc:
        with _NETOPS_SWITCH_LOCK:
            _NETOPS_SWITCH_STATE.update({
                "running": False,
                "ok": False,
                "error": str(exc),
                "finished_at": datetime.now().isoformat(timespec="seconds"),
            })


@router.get("/profiles")
async def get_netops_profiles():
    meta = _read_netops_calib_meta()
    with _NETOPS_SWITCH_LOCK:
        st = dict(_NETOPS_SWITCH_STATE)
    return {
        **meta,
        "busy": st["running"],
        "active_target": st["target"] if st["running"] else None,
        "profiles": _list_netops_profiles(),
    }


@router.post("/profile")
async def apply_netops_profile(req: NetopsProfileReq):
    profile = (req.profile or "").strip()
    if not _re.match(r"^[a-zA-Z0-9_-]+$", profile):
        raise HTTPException(status_code=400, detail="Некорректное имя профиля.")
    profiles = {p["name"]: p for p in _list_netops_profiles()}
    if profile not in profiles:
        raise HTTPException(status_code=404, detail=f"Профиль '{profile}' не найден.")
    if profiles[profile]["draft"]:
        raise HTTPException(status_code=400, detail=f"Профиль '{profile}' помечен как draft.")
    if _is_test_session_active():
        raise HTTPException(status_code=409, detail="Идёт активный тест — остановите его перед переключением режима стенда.")

    with _NETOPS_SWITCH_LOCK:
        if _NETOPS_SWITCH_STATE["running"]:
            raise HTTPException(status_code=409, detail=f"Уже выполняется переключение на '{_NETOPS_SWITCH_STATE['target']}'.")
        _NETOPS_SWITCH_STATE.update({
            "running": True,
            "target": profile,
            "ok": None,
            "error": None,
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": None,
            "output_tail": "",
        })

    want_calib = profiles[profile]["mode"] == "bypass"
    t = threading.Thread(target=_run_netops_profile_worker, args=(profile, want_calib), daemon=True)
    t.start()
    return {"ok": True, "status": "started", "target": profile}


@router.get("/profile/status")
async def get_netops_profile_status():
    meta = _read_netops_calib_meta()
    with _NETOPS_SWITCH_LOCK:
        st = dict(_NETOPS_SWITCH_STATE)
    return {**st, **meta}


# ==============================================================================
# ПЕРЕКЛЮЧЕНИЕ РЕЖИМА ГЕНЕРАТОРА LSS (stand_mode: trex100_jm .. trex400)
# ==============================================================================
_LSS_YML_PATH = Path("/opt/pmi/iac/inventory/group_vars/linux/lss.yml")
_STAND_MODE_FILE = Path("/etc/netstorm-mode")
_LSS_DEPLOY_PLAYBOOK = "/opt/pmi/iac/deploy_all.yml"
_NETOPS_PARSE_SCRIPT = "/opt/pmi/iac/scripts/netops_parse.py"
_STAND_SWITCH_LOCK = threading.Lock()
_STAND_SWITCH_STATE = {
    "running": False,
    "target": None,
    "ok": None,
    "error": None,
    "started_at": None,
    "finished_at": None,
    "output_tail": "",
}


class StandModeReq(BaseModel):
    mode: str


def _read_stand_mode() -> str:
    try:
        if _STAND_MODE_FILE.is_file():
            val = _STAND_MODE_FILE.read_text(encoding="utf-8").strip()
            if val:
                return val
    except Exception:
        pass
    return "unknown"


def _list_stand_modes() -> list:
    items = []
    if not _LSS_YML_PATH.is_file():
        return items
    try:
        raw = yaml.safe_load(_LSS_YML_PATH.read_text(encoding="utf-8")) or {}
        profiles = raw.get("stand_profiles") or {}
        for name, cfg in profiles.items():
            pairs = cfg.get("pairs") or []
            bw = int(cfg.get("bandwidth_gb") or len(pairs) * 100)
            jm = bool(cfg.get("jm_enabled", True))
            dp_flows = int(raw.get("trex_dp_flows") or cfg.get("dp_flows") or 0)
            jm_txt = "+ JMeter/Nginx" if jm else "без JMeter/Nginx (d1/d2 -> TRex)"
            items.append({
                "name": str(name),
                "bandwidth_gb": bw,
                "pairs_count": len(pairs),
                "jm_enabled": jm,
                "dp_flows": dp_flows,
                "description": f"{bw}G · {len(pairs)} пар(ы) TRex · {jm_txt}",
            })
    except Exception:
        pass
    items.sort(key=lambda x: (x["bandwidth_gb"], x["name"]))
    return items


def _run_stand_mode_worker(mode: str) -> None:
    try:
        cmd = [
            "sudo", "-H", "-u", "ansible",
            "env", "ANSIBLE_CONFIG=/opt/pmi/iac/ansible.cfg",
            "/usr/bin/ansible-playbook", _LSS_DEPLOY_PLAYBOOK,
            "--limit", "netstorm-lss",
            "--tags", "stand_mode",
            "-e", f"stand_mode={mode}",
        ]
        res = subprocess.run(
            cmd, cwd="/opt/pmi/iac", capture_output=True, text=True, timeout=180
        )
        out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
        tail = "\n".join(out.splitlines()[-15:])
        if res.returncode == 0:
            # Быстро обновляем state.json из локальных raw-дампов + нового /etc/netstorm-mode
            subprocess.run(
                ["sudo", "-H", "-u", "ansible", "/usr/bin/python3", _NETOPS_PARSE_SCRIPT],
                cwd="/opt/pmi/iac", capture_output=True, text=True, timeout=30
            )
            with _STAND_SWITCH_LOCK:
                _STAND_SWITCH_STATE.update({
                    "running": False,
                    "ok": True,
                    "error": None,
                    "finished_at": datetime.now().isoformat(timespec="seconds"),
                    "output_tail": tail,
                })
        else:
            with _STAND_SWITCH_LOCK:
                _STAND_SWITCH_STATE.update({
                    "running": False,
                    "ok": False,
                    "error": f"ansible-playbook exited with code {res.returncode}",
                    "finished_at": datetime.now().isoformat(timespec="seconds"),
                    "output_tail": tail,
                })
    except Exception as exc:
        with _STAND_SWITCH_LOCK:
            _STAND_SWITCH_STATE.update({
                "running": False,
                "ok": False,
                "error": str(exc),
                "finished_at": datetime.now().isoformat(timespec="seconds"),
            })


@router.get("/stand-modes")
async def get_stand_modes():
    with _STAND_SWITCH_LOCK:
        st = dict(_STAND_SWITCH_STATE)
    return {
        "active_mode": _read_stand_mode(),
        "busy": st["running"],
        "active_target": st["target"] if st["running"] else None,
        "modes": _list_stand_modes(),
    }


@router.post("/stand-mode")
async def apply_stand_mode(req: StandModeReq):
    mode = (req.mode or "").strip()
    if not _re.match(r"^[a-zA-Z0-9_-]+$", mode):
        raise HTTPException(status_code=400, detail="Некорректное имя режима LSS.")
    modes = {m["name"]: m for m in _list_stand_modes()}
    if mode not in modes:
        raise HTTPException(status_code=404, detail=f"Режим '{mode}' не найден в lss.yml.")
    if _is_test_session_active():
        raise HTTPException(status_code=409, detail="Идёт активный тест — остановите его перед переключением режима генератора.")
    with _NETOPS_SWITCH_LOCK:
        if _NETOPS_SWITCH_STATE["running"]:
            raise HTTPException(status_code=409, detail="Сейчас выполняется переключение коммутатора (NetOps) — дождитесь завершения.")

    with _STAND_SWITCH_LOCK:
        if _STAND_SWITCH_STATE["running"]:
            raise HTTPException(status_code=409, detail=f"Уже выполняется переключение LSS на '{_STAND_SWITCH_STATE['target']}'.")
        _STAND_SWITCH_STATE.update({
            "running": True,
            "target": mode,
            "ok": None,
            "error": None,
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": None,
            "output_tail": "",
        })

    t = threading.Thread(target=_run_stand_mode_worker, args=(mode,), daemon=True)
    t.start()
    return {"ok": True, "status": "started", "target": mode}


@router.get("/stand-mode/status")
async def get_stand_mode_status():
    with _STAND_SWITCH_LOCK:
        st = dict(_STAND_SWITCH_STATE)
    return {**st, "active_mode": _read_stand_mode()}
