#!/usr/bin/env python3
"""
Единый калькулятор топологии NetStorm из group_vars/all/lab.yml + group_vars/linux/lss.yml.
Используется ролями 09_netops (маршруты и порты SW-IEP) и 04_lss (active_stand.json + пары TRex).
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import yaml

LAB_YML = Path("/opt/pmi/iac/inventory/group_vars/all/lab.yml")
LSS_YML = Path("/opt/pmi/iac/inventory/group_vars/linux/lss.yml")


def _load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def compute_pool_plan(lab: dict) -> dict:
    pools = lab["lab_pools"]
    slots = lab["lab_trex_slots"]
    num_slots = len(slots)
    if num_slots < 1 or (num_slots & (num_slots - 1)) != 0:
        raise ValueError(f"lab_trex_slots length must be a power of 2, got {num_slots}")

    bits = int(math.log2(num_slots))
    c_super = ipaddress.IPv4Network(pools["trex_client_supernet"], strict=True)
    s_super = ipaddress.IPv4Network(pools["trex_server_supernet"], strict=True)

    c_subnets = list(c_super.subnets(prefixlen_diff=bits))
    s_subnets = list(s_super.subnets(prefixlen_diff=bits))

    raw_offset = str(pools.get("trex_ip_offset", "auto")).strip().lower()
    if raw_offset == "auto":
        if c_super.prefixlen != s_super.prefixlen:
            raise ValueError(
                f"trex_client_supernet (/{c_super.prefixlen}) and trex_server_supernet (/{s_super.prefixlen}) "
                f"must share prefix length when trex_ip_offset='auto'"
            )
        ip_offset = str(ipaddress.IPv4Address(c_subnets[0].num_addresses))
    else:
        ip_offset = str(ipaddress.IPv4Address(raw_offset))

    c_pair_prefix = int(pools.get("trex_client_pair_prefix", c_subnets[0].prefixlen))
    s_pair_prefix = int(pools.get("trex_server_pair_prefix", s_subnets[0].prefixlen))
    if c_pair_prefix < c_subnets[0].prefixlen or s_pair_prefix < s_subnets[0].prefixlen:
        raise ValueError("pair_prefix cannot be broader than a single slot subnet")

    slot0_client_pool = str(ipaddress.IPv4Network((c_subnets[0].network_address, c_pair_prefix), strict=True))
    slot0_server_pool = str(ipaddress.IPv4Network((s_subnets[0].network_address, s_pair_prefix), strict=True))

    return {
        "client_supernet": str(c_super),
        "server_supernet": str(s_super),
        "client_slot_subnets": [str(n) for n in c_subnets],
        "server_slot_subnets": [str(n) for n in s_subnets],
        "trex_clients": slot0_client_pool,
        "trex_servers": slot0_server_pool,
        "trex_ip_offset": ip_offset,
        "jmeter_base": str(ipaddress.IPv4Network(pools["jmeter_base"], strict=True)),
        "jmeter_attack": str(ipaddress.IPv4Network(pools["jmeter_attack"], strict=True)),
    }


def build_netops_base(lab: dict) -> dict:
    plan = compute_pool_plan(lab)
    slots = sorted(lab["lab_trex_slots"], key=lambda s: int(s["slot"]))
    jmeter_ip = str(lab["l7_namespaces"]["jmeter"]["address"]).split("/")[0]

    generator_ports = {}
    for p in lab["nic_ports"]:
        sw_if = p.get("sw_if")
        if not sw_if:
            continue
        entry = {
            "description": p["sw_desc"],
            "access_vlan": int(p["sw_access_vlan"]),
        }
        if p.get("sw_fec"):
            entry["fec"] = p["sw_fec"]
        generator_ports[sw_if] = entry

    jb = ipaddress.IPv4Network(plan["jmeter_base"])
    ja = ipaddress.IPv4Network(plan["jmeter_attack"])
    client_routes = [
        f"{ja.network_address} /{ja.prefixlen} {jmeter_ip}",
        f"{jb.network_address} /{jb.prefixlen} {jmeter_ip}",
    ]
    server_routes = []
    for idx, slot in enumerate(slots):
        cn = ipaddress.IPv4Network(plan["client_slot_subnets"][idx])
        sn = ipaddress.IPv4Network(plan["server_slot_subnets"][idx])
        client_routes.append(f"{cn.network_address} /{cn.prefixlen} {slot['ip0']}")
        server_routes.append(f"{sn.network_address} /{sn.prefixlen} {slot['ip1']}")

    return {
        "generator_ports": generator_ports,
        "client_side_routes": client_routes,
        "server_side_routes": server_routes,
    }


def build_active_stand(lab: dict, lss: dict, mode: str) -> dict:
    profiles = lss["stand_profiles"]
    if mode not in profiles:
        raise ValueError(f"Unknown stand_mode '{mode}'. Valid: {list(profiles.keys())}")
    prof = profiles[mode]
    plan = compute_pool_plan(lab)
    slots_by_id = {int(s["slot"]): s for s in lab["lab_trex_slots"]}

    resolved_pairs = []
    interfaces = {}
    trex_ports = []
    for p_idx, p_ref in enumerate(prof["pairs"]):
        slot_id = int(p_ref["slot"])
        base_slot = dict(slots_by_id[slot_id])
        base_slot["threads"] = list(p_ref["threads"])
        base_slot["client_slot_cidr"] = plan["client_slot_subnets"][slot_id]
        base_slot["server_slot_cidr"] = plan["server_slot_subnets"][slot_id]
        resolved_pairs.append(base_slot)

        c_port = p_idx * 2
        s_port = p_idx * 2 + 1
        trex_ports.extend([c_port, s_port])
        interfaces[f"port_{c_port}"] = {
            "role": "client",
            "network_ref": base_slot["net0"],
            "addr": base_slot["ip0"],
            "gw": base_slot["gw0"],
            "pci": base_slot["if0"],
            "slot": slot_id,
            "pool_cidr": plan["client_slot_subnets"][slot_id],
        }
        interfaces[f"port_{s_port}"] = {
            "role": "server",
            "network_ref": base_slot["net1"],
            "addr": base_slot["ip1"],
            "gw": base_slot["gw1"],
            "pci": base_slot["if1"],
            "slot": slot_id,
            "pool_cidr": plan["server_slot_subnets"][slot_id],
        }

    return {
        "stand": {
            "mode": mode,
            "jm_enabled": bool(prof.get("jm_enabled", True)),
            "pairs_count": len(resolved_pairs),
            "bandwidth_gb": int(prof.get("bandwidth_gb", len(resolved_pairs) * 100)),
            "source_ssot": str(LAB_YML),
            "trex_ip_offset": plan["trex_ip_offset"],
            "client_supernet": plan["client_supernet"],
            "server_supernet": plan["server_supernet"],
            "active_client_slots": [p["client_slot_cidr"] for p in resolved_pairs],
            "active_server_slots": [p["server_slot_cidr"] for p in resolved_pairs],
            "pairs": resolved_pairs,
        },
        # Ключи с теми же путями, что и в config/global.yaml (для прозрачного deep-merge в SharedConfig)
        "networks": {
            "external": {
                "subnets": {
                    "trex_clients": plan["trex_clients"],
                    "trex_clients_supernet": plan["client_supernet"],
                    "trex_ip_offset": plan["trex_ip_offset"],
                    "jmeter_base": plan["jmeter_base"],
                    "jmeter_attack": plan["jmeter_attack"],
                }
            },
            "server_farm": {
                "subnets": {
                    "trex_servers": plan["trex_servers"],
                    "trex_servers_supernet": plan["server_supernet"],
                    "trex_ip_offset": plan["trex_ip_offset"],
                }
            },
        },
        "nodes": {
            "trex_node": {
                "net": {
                    "trex_ports": trex_ports,
                    "ip_offset": plan["trex_ip_offset"],
                    "interfaces": interfaces,
                }
            }
        },
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lab", default=str(LAB_YML))
    ap.add_argument("--lss", default=str(LSS_YML))
    ap.add_argument("--for-netops", action="store_true")
    ap.add_argument("--for-stand", metavar="MODE")
    args = ap.parse_args()

    lab = _load_yaml(Path(args.lab))
    if args.for_netops:
        print(json.dumps(build_netops_base(lab), indent=2, sort_keys=True, ensure_ascii=False))
    elif args.for_stand:
        lss = _load_yaml(Path(args.lss))
        print(json.dumps(build_active_stand(lab, lss, args.for_stand), indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(json.dumps(compute_pool_plan(lab), indent=2, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
