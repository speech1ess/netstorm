#!/usr/bin/env python3
"""
NetStorm NetOps Read-Only Parser.
Нормализует сырые выводы SW-IEP (Eltex) и SW-INT-01 (Huawei) + stand.yml / port_map.tsv / global.yaml
в /var/lib/netstorm-netops/state.json (без секретов).
"""
from __future__ import annotations
import ipaddress
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

STATE_DIR = Path("/var/lib/netstorm-netops")
RAW_DIR = STATE_DIR / "raw"
STATE_FILE = STATE_DIR / "state.json"
PREV_FILE = STATE_DIR / "prev_state.json"
REPO_CFG_DIR = Path("/opt/pmi/iac/configs/switches")
OVERRIDES_FILE = Path("/opt/pmi/iac/configs/netops_overrides.yml")
LAB_YML = Path("/opt/pmi/iac/inventory/group_vars/all/lab.yml")
LSS_YML = Path("/opt/pmi/iac/inventory/group_vars/linux/lss.yml")
MODE_FILE = Path("/etc/netstorm-mode")
PORT_MAP_TSV = Path("/opt/pmi/iac/configs/port_map.tsv")
GLOBAL_YAML = Path("/opt/pmi/config/global.yaml")


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else ""


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _read_yaml(path: Path) -> dict:
    if yaml is None or not path.is_file():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _parse_vlan_list(expr: str) -> list[int]:
    vlans = set()
    tokens = re.split(r"[\s,]+", expr.strip())
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok:
            i += 1
            continue
        if i + 2 < len(tokens) and tokens[i + 1].lower() == "to" and tok.isdigit() and tokens[i + 2].isdigit():
            a, b = int(tok), int(tokens[i + 2])
            if 1 <= a <= b <= 4094 and (b - a) <= 256:
                vlans.update(range(a, b + 1))
            i += 3
            continue
        m = re.match(r"^(\d+)-(\d+)$", tok)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if 1 <= a <= b <= 4094 and (b - a) <= 256:
                vlans.update(range(a, b + 1))
        elif tok.isdigit():
            v = int(tok)
            if 1 <= v <= 4094:
                vlans.add(v)
        i += 1
    return sorted(vlans)


def _norm_eltex_if(name: str) -> str:
    n = name.strip()
    m = re.match(r"^(?:HundredGigabitEthernet|hu)(\d+/\d+/\d+)$", n, re.I)
    if m:
        return f"Hu{m.group(1)}"
    m = re.match(r"^(?:Port-Channel|Po)(\d+)$", n, re.I)
    if m:
        return f"Port-Channel{m.group(1)}"
    m = re.match(r"^(?:TenGigabitEthernet|te)(\d+/\d+/\d+)$", n, re.I)
    if m:
        return f"Te{m.group(1)}"
    return n


def _norm_huawei_if(name: str) -> str:
    n = name.strip()
    m = re.match(r"^(?:XGigabitEthernet|XGE)(\d+/\d+/\d+)$", n, re.I)
    if m:
        return f"XG{m.group(1)}"
    m = re.match(r"^(40GE\d+/\d+/\d+)$", n, re.I)
    if m:
        return m.group(1).upper()
    m = re.match(r"^(Eth-Trunk\d+)$", n, re.I)
    if m:
        return "Eth-Trunk" + re.search(r"\d+$", n).group(0)
    return n


def _norm_switch_port_ref(ref: str) -> tuple[str, str] | None:
    if not ref or ":" not in ref:
        return None
    sw_raw, p_raw = ref.split(":", 1)
    sw_key = sw_raw.strip().lower()
    if sw_key == "sw-iep":
        return sw_key, _norm_eltex_if(p_raw)
    if sw_key == "sw-int-01":
        return sw_key, _norm_huawei_if(p_raw)
    return sw_key, p_raw.strip()


def _norm_mac(mac: str) -> str:
    clean = re.sub(r"[^0-9a-fA-F]", "", mac).lower()
    if len(clean) == 12:
        return ":".join(clean[i:i + 2] for i in range(0, 12, 2))
    return mac.lower()


def _load_lss_mapping(stand_cfg: dict) -> tuple[dict[tuple[str, str], dict], dict[str, dict], list[dict], str]:
    """
    Собирает привязку портов LSS (a1..d2) из stand.yml + port_map.tsv.
    Возвращает:
      - by_switch_port: {(sw_key, port_id): peer_dict}
      - by_mac: {mac: {"label": ..., "sw_key": ..., "port_id": ...}}
      - stand_ip_allocs: [{"ip": ..., "role": ..., "node": ..., "source": ...}]
      - active_mode: str
    """
    live_mode = _read_text(MODE_FILE).strip()
    active_mode = live_mode or str(stand_cfg.get("stand_mode") or "unknown")
    profiles = stand_cfg.get("stand_profiles") or {}
    cur_prof = profiles.get(active_mode) or {}
    l7_enabled = bool(cur_prof.get("jm_enabled", cur_prof.get("l7_enabled", True)))
    l7_ns = stand_cfg.get("l7_namespaces") or {}

    # 1. Парсим port_map.tsv (MAC, NUMA, LSS transceiver)
    tsv_by_chassis: dict[str, dict] = {}
    tsv_txt = _read_text(PORT_MAP_TSV)
    for idx, raw_line in enumerate(tsv_txt.splitlines()):
        line = raw_line.strip()
        if not line or line.startswith("#") or (idx == 0 and line.upper().startswith("CHASSIS_PORT")):
            continue
        cols = [c.strip() for c in raw_line.split("\t")] if "\t" in raw_line else re.split(r"\s{2,}", line)
        if len(cols) < 7:
            continue
        chassis = cols[0]
        tsv_by_chassis[chassis] = {
            "switch_port": cols[1],
            "iface": cols[2],
            "netns": cols[3],
            "mac": _norm_mac(cols[4]),
            "pci": cols[5],
            "numa": int(cols[6]) if cols[6].isdigit() else cols[6],
            "driver": cols[7] if len(cols) > 7 else None,
            "lss_trx": cols[9] if len(cols) > 9 else None,
        }

    # 2. Определяем активные роли по PCI/iface в текущем stand_mode
    role_by_pci: dict[str, dict] = {}
    stand_ip_allocs: list[dict] = []

    slots_by_id = {int(s["slot"]): s for s in (stand_cfg.get("lab_trex_slots") or [])}
    for p_idx, raw_pair in enumerate(cur_prof.get("pairs") or []):
        pair = {**slots_by_id.get(int(raw_pair["slot"]), {}), **raw_pair} if "slot" in raw_pair else raw_pair
        if0, if1 = pair.get("if0"), pair.get("if1")
        ip0, ip1 = pair.get("ip0"), pair.get("ip1")
        if if0:
            role_by_pci[if0] = {"role": f"TRex P{p_idx}-C", "active": True, "ip": ip0}
        if if1:
            role_by_pci[if1] = {"role": f"TRex P{p_idx}-S", "active": True, "ip": ip1}

    l7_by_iface: dict[str, dict] = {}
    if l7_enabled:
        for role_k, cfg in l7_ns.items():
            iface = cfg.get("iface")
            addr = (cfg.get("address") or "").split("/")[0]
            if iface:
                l7_by_iface[iface] = {
                    "role": f"L7 {role_k}",
                    "active": True,
                    "ip": addr or None,
                    "netns": cfg.get("ns"),
                }

    # 3. Склеиваем nic_ports из stand.yml + port_map.tsv
    by_switch_port: dict[tuple[str, str], dict] = {}
    by_mac: dict[str, dict] = {}

    nic_ports = list(stand_cfg.get("nic_ports") or [])
    seen_chassis = set()

    for np in nic_ports:
        ch = str(np.get("chassis") or "")
        seen_chassis.add(ch)
        tsv = tsv_by_chassis.get(ch, {})
        sw_ref = _norm_switch_port_ref(np.get("switch_port") or tsv.get("switch_port") or "")
        if not sw_ref:
            continue
        pci = np.get("pci") or tsv.get("pci")
        iface = np.get("iface") or tsv.get("iface")
        mac = tsv.get("mac")
        numa = tsv.get("numa")

        rinfo = role_by_pci.get(pci) or l7_by_iface.get(iface) or {"role": "standby", "active": False, "ip": None}
        peer = {
            "source": "stand.yml",
            "host": "netstorm-lss",
            "chassis": ch,
            "iface": iface,
            "pci": pci,
            "numa": numa,
            "netns": rinfo.get("netns") or np.get("netns") or tsv.get("netns") or "root",
            "role": rinfo["role"],
            "active_in_mode": rinfo["active"],
            "ip": rinfo.get("ip"),
            "mac": mac,
            "lss_fec": np.get("fec"),
            "lss_trx": tsv.get("lss_trx"),
        }
        by_switch_port[sw_ref] = peer

        if mac:
            by_mac[mac] = {
                "label": f"netstorm-lss:{ch} ({iface}, {rinfo['role']})",
                "sw_key": sw_ref[0],
                "port_id": sw_ref[1],
                "chassis": ch,
            }
        if rinfo.get("ip"):
            stand_ip_allocs.append({
                "ip": rinfo["ip"],
                "role": rinfo["role"],
                "node": f"netstorm-lss:{ch} ({iface})",
                "source": f"stand.yml ({active_mode})",
            })

    # Если в port_map.tsv есть порты, которых нет в nic_ports
    for ch, tsv in tsv_by_chassis.items():
        if ch in seen_chassis:
            continue
        sw_ref = _norm_switch_port_ref(tsv.get("switch_port") or "")
        if not sw_ref:
            continue
        by_switch_port[sw_ref] = {
            "source": "port_map.tsv",
            "host": "netstorm-lss",
            "chassis": ch,
            "iface": tsv.get("iface"),
            "pci": tsv.get("pci"),
            "numa": tsv.get("numa"),
            "netns": tsv.get("netns") or "root",
            "role": "standby",
            "active_in_mode": False,
            "mac": tsv.get("mac"),
            "lss_trx": tsv.get("lss_trx"),
        }
        if tsv.get("mac"):
            by_mac[tsv["mac"]] = {
                "label": f"netstorm-lss:{ch} ({tsv.get('iface')})",
                "sw_key": sw_ref[0],
                "port_id": sw_ref[1],
                "chassis": ch,
            }

    return by_switch_port, by_mac, stand_ip_allocs, active_mode


def _infer_scope(desc: str, override_scope: str | None = None, is_lss_port: bool = False) -> str:
    if override_scope in ("managed_active", "owned_hold", "shared_uplink"):
        return override_scope
    if is_lss_port:
        return "managed_active"
    d = (desc or "").lower()
    if any(k in d for k in ("lss-", "iep-lss-mgmt", "lss-ge1")):
        return "managed_active"
    if any(k in d for k in ("uplink", "cont4")):
        return "shared_uplink"
    return "owned_hold"


def _infer_occupancy(admin_state: str, oper_state: str, desc: str, mode: str, lag: str | None, vlans: list[int]) -> str:
    if admin_state == "down":
        return "admin_shutdown"
    d = (desc or "").strip().lower()
    has_meaningful_desc = bool(d and "specify interface description" not in d)
    if oper_state == "up":
        if not has_meaningful_desc and not lag:
            return "untracked_active"
        return "in_use"
    if has_meaningful_desc or lag or any(v != 1 for v in vlans) or mode not in ("none", ""):
        return "configured_down"
    return "free_candidate"


def _parse_eltex(sw_key: str, raw_dir: Path, fallback_cfg: Path, overrides: dict, lss_by_swp: dict, lss_by_mac: dict) -> dict:
    cfg_txt = _read_text(raw_dir / "running.cfg") or _read_text(fallback_cfg)
    status_txt = _read_text(raw_dir / "status.txt")
    trx_txt = _read_text(raw_dir / "transceiver.txt")
    lldp_txt = _read_text(raw_dir / "lldp.txt")
    mac_txt = _read_text(raw_dir / "mac.txt")

    vlan_names: dict[int, str] = {}
    svis: list[dict] = []
    routes: list[dict] = []
    vrfs = {"default"}
    cfg_ifaces: dict[str, dict] = {}

    cur_if = None
    cur_vlan = None
    for raw_line in cfg_txt.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("!"):
            cur_if = None
            cur_vlan = None
            continue

        m_vrf = re.match(r"^ip vrf\s+(\S+)", line)
        if m_vrf:
            vrfs.add(m_vrf.group(1))

        m_rt = re.match(r"^ip route\s+(?:vrf\s+(\S+)\s+)?(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+|/\d+)\s+(\d+\.\d+\.\d+\.\d+)(?:\s+name\s+(.+))?", line)
        if m_rt:
            vrf = m_rt.group(1) or "default"
            vrfs.add(vrf)
            mask = m_rt.group(3)
            try:
                net = ipaddress.IPv4Network(f"{m_rt.group(2)}{mask}" if mask.startswith("/") else f"{m_rt.group(2)}/{mask}", strict=False)
                prefix = str(net)
            except Exception:
                prefix = f"{m_rt.group(2)} {mask}"
            routes.append({"vrf": vrf, "prefix": prefix, "next_hop": m_rt.group(4), "description": (m_rt.group(5) or "").strip() or None})
            continue

        m_vl = re.match(r"^vlan\s+(\d+)$", line)
        if m_vl and not raw_line.startswith(" "):
            cur_vlan = int(m_vl.group(1))
            cur_if = None
            continue
        if cur_vlan is not None:
            m_vn = re.match(r"^name\s+(.+)$", line)
            if m_vn:
                vlan_names[cur_vlan] = m_vn.group(1).strip()
            continue

        m_if = re.match(r"^interface\s+(.+)$", line)
        if m_if:
            cur_if = m_if.group(1).strip()
            cfg_ifaces[cur_if] = {"body": []}
            continue

        if cur_if is not None:
            cfg_ifaces[cur_if]["body"].append(line)

    lags: dict[str, dict] = {}
    phys_cfg: dict[str, dict] = {}
    for if_name, data in cfg_ifaces.items():
        body = data["body"]
        desc = ""
        is_shut = False
        mode = "none"
        vlans: list[int] = []
        lag = None
        fec = None
        vrf = "default"
        cidr = None
        for ln in body:
            if ln.startswith("description "):
                desc = ln[len("description "):].strip()
            elif ln == "shutdown":
                is_shut = True
            elif ln == "no shutdown":
                is_shut = False
            elif ln.startswith("switchport access vlan "):
                mode = "access"
                vlans = _parse_vlan_list(ln[len("switchport access vlan "):])
            elif ln.startswith("switchport mode trunk"):
                mode = "trunk"
            elif ln.startswith("switchport trunk allowed vlan "):
                mode = "trunk"
                part = re.sub(r"^(?:add|remove)\s+", "", ln[len("switchport trunk allowed vlan "):])
                vlans = sorted(set(vlans) | set(_parse_vlan_list(part)))
            elif ln.startswith("channel-group "):
                m_cg = re.match(r"^channel-group\s+(\d+)", ln)
                if m_cg:
                    mode = "lag_member"
                    lag = f"Port-Channel{m_cg.group(1)}"
            elif ln.startswith("fec "):
                fec = ln[4:].strip()
            elif ln.startswith("ip vrf forwarding "):
                vrf = ln[len("ip vrf forwarding "):].strip()
                vrfs.add(vrf)
            elif ln.startswith("ip vrf "):
                vrf = ln[len("ip vrf "):].strip()
                vrfs.add(vrf)
            elif ln.startswith("ip address "):
                m_ip = re.match(r"^ip address\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+|/\d+)", ln)
                if m_ip:
                    try:
                        iface_ip = ipaddress.IPv4Interface(f"{m_ip.group(1)}{m_ip.group(2)}" if m_ip.group(2).startswith("/") else f"{m_ip.group(1)}/{m_ip.group(2)}")
                        cidr = str(iface_ip)
                    except Exception:
                        cidr = m_ip.group(1)

        m_svi = re.match(r"^vlan\s+(\d+)$", if_name, re.I)
        if m_svi and cidr:
            vid = int(m_svi.group(1))
            svis.append({"vlan": vid, "name": vlan_names.get(vid, desc or f"VLAN-{vid}"), "vrf": vrf, "cidr": cidr, "admin_state": "down" if is_shut else "up"})
            continue

        norm = _norm_eltex_if(if_name)
        entry = {"name": if_name, "desc": desc, "is_shut": is_shut, "mode": mode, "vlans": vlans, "lag": lag, "fec": fec}
        if norm.startswith("Port-Channel"):
            lags[norm] = entry
        elif norm.startswith(("Hu", "Te", "Gi")):
            phys_cfg[norm] = entry

    live_status: dict[str, dict] = {}
    for line in status_txt.splitlines():
        m = re.match(r"^\s*(hu\d+/\d+/\d+|te\d+/\d+/\d+|Po\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(Up|Down(?:\s*\([^)]+\))?)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.*)$", line, re.I)
        if not m:
            continue
        pid = _norm_eltex_if(m.group(1))
        spd_raw = m.group(4)
        spd_gbps = int(spd_raw) // 1000 if spd_raw.isdigit() else 0
        st_raw = m.group(7)
        oper = "up" if st_raw.lower() == "up" else "down"
        live_status[pid] = {
            "oper_state": oper,
            "raw_state": st_raw,
            "oper_speed_gbps": spd_gbps,
            "uptime": None if m.group(8) == "--" else m.group(8),
            "port_mode_live": m.group(11).strip(),
        }

    trx_map: dict[str, dict] = {}
    cur_trx = None
    for line in trx_txt.splitlines():
        m = re.match(r"^\s*(hu\d+/\d+/\d+|te\d+/\d+/\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)", line, re.I)
        if m:
            pid = _norm_eltex_if(m.group(1))
            temp, volt, curr, out_p, in_p, los, ttype = m.group(2), m.group(3), m.group(4), m.group(5), m.group(6), m.group(7), m.group(8)
            if ttype.upper() == "N/A":
                trx_map[pid] = {"present": False}
                cur_trx = None
            else:
                bad = any(x.upper() not in ("OK", "N/A") for x in (temp, volt, curr, out_p, in_p)) or los.lower() == "yes"
                trx_map[pid] = {
                    "present": True,
                    "type": ttype,
                    "temp": temp,
                    "tx_power": out_p,
                    "rx_power": in_p,
                    "los": los.lower() == "yes",
                    "lanes": 1,
                    "health": "warn" if bad else "ok",
                }
                cur_trx = pid
            continue
        if cur_trx:
            mc = re.match(r"^\s{15,}(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$", line)
            if mc:
                curr, out_p, in_p, los = mc.groups()
                t = trx_map[cur_trx]
                t["lanes"] += 1
                if los.lower() == "yes":
                    t["los"] = True
                    t["health"] = "warn"
                if any(x.upper() not in ("OK", "N/A") for x in (curr, out_p, in_p)):
                    t["health"] = "warn"
            elif line.strip():
                cur_trx = None

    lldp_map: dict[str, dict] = {}
    for line in lldp_txt.splitlines():
        m = re.match(r"^\s*(hu\d+/\d+/\d+|te\d+/\d+/\d+|oob)\s+([0-9a-fA-F:.-]+)\s+(\S+)\s+(\S+)\s+(.+?)\s+(\d+)\s*$", line, re.I)
        if m:
            pid = _norm_eltex_if(m.group(1))
            lldp_map[pid] = {"source": "lldp", "device_id": m.group(2), "port": m.group(3), "sysname": m.group(4)}

    mac_rows: list[dict] = []
    macs_by_port: dict[str, list[str]] = {}
    for line in mac_txt.splitlines():
        m = re.match(r"^\s*(\d+)\s+([0-9a-fA-F:]{17})\s+(\S+)\s+(\S+)", line)
        if not m:
            continue
        vid, mac, iface, mtype = int(m.group(1)), _norm_mac(m.group(2)), _norm_eltex_if(m.group(3)), m.group(4).lower()
        if iface == "0" or mtype == "self":
            continue
        known = lss_by_mac.get(mac)
        mac_rows.append({"mac": mac, "vendor": known["label"] if known else None, "switch": sw_key, "port": iface, "vlan": vid, "type": mtype})
        macs_by_port.setdefault(iface, []).append(mac)

    all_ids = sorted(
        set(phys_cfg.keys()) | {k for k in live_status.keys() if k.startswith("Hu")} | {f"Hu1/0/{i}" for i in range(1, 33)},
        key=lambda x: int(re.search(r"(\d+)$", x).group(1)) if re.search(r"(\d+)$", x) else 999,
    )

    ports: list[dict] = []
    for pid in all_ids:
        num = int(re.search(r"(\d+)$", pid).group(1))
        c = phys_cfg.get(pid, {})
        st = live_status.get(pid, {})
        lag_id = c.get("lag")
        lag_cfg = lags.get(lag_id, {}) if lag_id else {}

        admin_down = bool(c.get("is_shut")) or bool(lag_cfg.get("is_shut")) or ("adm" in (st.get("raw_state") or "").lower())
        admin_state = "down" if admin_down else "up"
        oper_state = st.get("oper_state", "down")
        desc = c.get("desc", "")
        mode = c.get("mode", "none")
        vlans = c.get("vlans") or lag_cfg.get("vlans") or []

        lss_peer = lss_by_swp.get((sw_key, pid))
        ov = (overrides.get("ports", {}).get(sw_key, {}) or {}).get(pid, {})
        scope = _infer_scope(desc, ov.get("scope"), is_lss_port=bool(lss_peer))
        occ = _infer_occupancy(admin_state, oper_state, desc, mode, lag_id, vlans)
        trx = dict(trx_map.get(pid, {"present": False}))
        if lss_peer and lss_peer.get("lss_trx"):
            trx["lss_cable"] = lss_peer["lss_trx"]

        peer = lss_peer or lldp_map.get(pid)
        pmacs = sorted(set(macs_by_port.get(pid, []) + (macs_by_port.get(lag_id, []) if lag_id else [])))

        note_parts = []
        if c.get("fec"):
            note_parts.append(f"FEC {c['fec']}")
        if ov.get("note"):
            note_parts.append(ov["note"])

        ports.append({
            "num": num,
            "id": pid,
            "name": c.get("name") or f"HundredGigabitEthernet1/0/{num}",
            "group": "100G",
            "speed_gbps": 100,
            "oper_speed_gbps": st.get("oper_speed_gbps", 0),
            "admin_state": admin_state,
            "oper_state": oper_state,
            "uptime": st.get("uptime"),
            "description": desc,
            "scope": scope,
            "occupancy": occ,
            "mode": mode,
            "lag": lag_id,
            "vlans": vlans,
            "peer": peer,
            "transceiver": trx,
            "in_errors": 0,
            "out_errors": 0,
            "mac_count": len(pmacs),
            "macs": pmacs[:20],
            "note": " · ".join(note_parts) if note_parts else None,
            "drift": [],
        })

    return {
        "name": "SW-IEP",
        "vendor": "Eltex",
        "mgmt_ip": "10.207.128.21",
        "port_groups": ["100G"],
        "vrfs": sorted(vrfs),
        "vlan500_vrf": next((x["vrf"] for x in svis if x["vlan"] == 500), None),
        "ports": ports,
        "svis": svis,
        "routes": routes,
        "vlan_names": vlan_names,
        "mac_rows": mac_rows,
    }


def _parse_huawei(sw_key: str, raw_dir: Path, fallback_cfg: Path, overrides: dict, lss_by_swp: dict, lss_by_mac: dict) -> dict:
    cfg_txt = _read_text(raw_dir / "running.cfg") or _read_text(fallback_cfg)
    brief_txt = _read_text(raw_dir / "brief.txt")
    trx_txt = _read_text(raw_dir / "transceiver.txt")
    dom_txt = _read_text(raw_dir / "dom.txt")
    lldp_txt = _read_text(raw_dir / "lldp.txt")
    mac_txt = _read_text(raw_dir / "mac.txt")

    vlan_names: dict[int, str] = {}
    svis: list[dict] = []
    routes: list[dict] = []
    cfg_ifaces: dict[str, list[str]] = {}

    cur_if = None
    cur_vlan = None
    for raw_line in cfg_txt.splitlines():
        line = raw_line.strip()
        if not line or line == "#":
            cur_if = None
            cur_vlan = None
            continue

        m_rt = re.match(r"^ip route-static\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+|\d+)\s+(\d+\.\d+\.\d+\.\d+)(?:\s+description\s+(.+))?", line)
        if m_rt:
            try:
                net = ipaddress.IPv4Network(f"{m_rt.group(1)}/{m_rt.group(2)}", strict=False)
                prefix = str(net)
            except Exception:
                prefix = f"{m_rt.group(1)}/{m_rt.group(2)}"
            routes.append({"vrf": "default", "prefix": prefix, "next_hop": m_rt.group(3), "description": (m_rt.group(4) or "").strip() or None})
            continue

        m_vl = re.match(r"^vlan\s+(\d+)$", line)
        if m_vl and not raw_line.startswith(" "):
            cur_vlan = int(m_vl.group(1))
            cur_if = None
            continue
        if cur_vlan is not None:
            m_vd = re.match(r"^(?:description|name)\s+(.+)$", line)
            if m_vd:
                vlan_names[cur_vlan] = m_vd.group(1).strip()
            continue

        m_if = re.match(r"^interface\s+(.+)$", line)
        if m_if:
            cur_if = m_if.group(1).strip()
            cfg_ifaces[cur_if] = []
            continue

        if cur_if is not None:
            cfg_ifaces[cur_if].append(line)

    lags: dict[str, dict] = {}
    phys_cfg: dict[str, dict] = {}
    for if_name, body in cfg_ifaces.items():
        desc = ""
        is_shut = False
        mode = "none"
        vlans: list[int] = []
        lag = None
        cidr = None
        for ln in body:
            if ln.startswith("description "):
                desc = ln[len("description "):].strip()
            elif ln == "shutdown":
                is_shut = True
            elif ln == "undo shutdown":
                is_shut = False
            elif ln.startswith("port link-type "):
                mode = ln[len("port link-type "):].strip()
            elif ln.startswith("port default vlan "):
                mode = "access"
                vlans = _parse_vlan_list(ln[len("port default vlan "):])
            elif ln.startswith("port trunk allow-pass vlan "):
                mode = "trunk"
                vlans = sorted(set(vlans) | set(_parse_vlan_list(ln[len("port trunk allow-pass vlan "):])))
            elif ln.startswith("undo port trunk allow-pass vlan "):
                rem = set(_parse_vlan_list(ln[len("undo port trunk allow-pass vlan "):]))
                vlans = [v for v in vlans if v not in rem]
            elif ln.startswith("eth-trunk "):
                m_et = re.match(r"^eth-trunk\s+(\d+)", ln)
                if m_et:
                    mode = "lag_member"
                    lag = f"Eth-Trunk{m_et.group(1)}"
            elif ln.startswith("ip address "):
                m_ip = re.match(r"^ip address\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+|\d+)", ln)
                if m_ip:
                    try:
                        cidr = str(ipaddress.IPv4Interface(f"{m_ip.group(1)}/{m_ip.group(2)}"))
                    except Exception:
                        cidr = m_ip.group(1)

        m_svi = re.match(r"^Vlanif(\d+)$", if_name, re.I)
        if m_svi and cidr:
            vid = int(m_svi.group(1))
            svis.append({"vlan": vid, "name": vlan_names.get(vid, desc or f"VLAN-{vid}"), "vrf": "default", "cidr": cidr, "admin_state": "down" if is_shut else "up"})
            continue

        norm = _norm_huawei_if(if_name)
        entry = {"name": if_name, "desc": desc, "is_shut": is_shut, "mode": mode, "vlans": vlans, "lag": lag}
        if norm.startswith("Eth-Trunk"):
            lags[norm] = entry
        elif norm.startswith(("XG", "40GE")):
            phys_cfg[norm] = entry

    live_brief: dict[str, dict] = {}
    for line in brief_txt.splitlines():
        m = re.match(r"^\s*(Eth-Trunk\d+|XGigabitEthernet\d+/\d+/\d+|40GE\d+/\d+/\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\d+)\s+(\d+)", line)
        if not m:
            continue
        pid = _norm_huawei_if(m.group(1))
        phy, proto = m.group(2).lower(), m.group(3).lower()
        live_brief[pid] = {
            "admin_down": phy.startswith("*"),
            "oper_state": "up" if phy == "up" else "down",
            "protocol": proto,
            "in_util": m.group(4),
            "out_util": m.group(5),
            "in_errors": int(m.group(6)),
            "out_errors": int(m.group(7)),
        }

    trx_map: dict[str, dict] = {}
    cur_p = None
    for line in trx_txt.splitlines():
        m_abs = re.match(r"^Info:\s+Port\s+(\S+),\s+transceiver is absent", line.strip())
        if m_abs:
            trx_map[_norm_huawei_if(m_abs.group(1))] = {"present": False}
            cur_p = None
            continue
        m_hdr = re.match(r"^(\S+)\s+transceiver information:", line.strip())
        if m_hdr:
            cur_p = _norm_huawei_if(m_hdr.group(1))
            trx_map[cur_p] = {"present": True, "health": "ok"}
            continue
        if cur_p:
            kv = re.match(r"^\s*([^:]+?)\s*:\s*(.*)$", line)
            if kv:
                k, v = kv.group(1).strip().lower(), kv.group(2).strip()
                if k == "transceiver type":
                    trx_map[cur_p]["type"] = v
                elif k == "transfer distance(m)":
                    trx_map[cur_p]["distance"] = v
                elif k == "vendor name" and "vendor" not in trx_map[cur_p]:
                    trx_map[cur_p]["vendor"] = v
                elif k == "vendor part number":
                    trx_map[cur_p]["part_number"] = v
                elif k == "digital diagnostic monitoring":
                    trx_map[cur_p]["ddm"] = v

    cur_dp = None
    for line in dom_txt.splitlines():
        m_dh = re.match(r"^Port\s+(\S+)\s+transceiver diagnostic information:", line.strip())
        if m_dh:
            cur_dp = _norm_huawei_if(m_dh.group(1))
            continue
        if cur_dp and cur_dp in trx_map and trx_map[cur_dp].get("present"):
            m_rx = re.search(r"RxPower\(dBm\)\s*[:\s]+(-?\d+(?:\.\d+)?)", line, re.I)
            if m_rx:
                trx_map[cur_dp]["rx_power"] = f"{m_rx.group(1)} dBm"
            m_tx = re.search(r"TxPower\(dBm\)\s*[:\s]+(-?\d+(?:\.\d+)?)", line, re.I)
            if m_tx:
                trx_map[cur_dp]["tx_power"] = f"{m_tx.group(1)} dBm"
            m_tm = re.search(r"Temperature\([^)]*\)\s*[:\s]+(-?\d+(?:\.\d+)?)", line, re.I)
            if m_tm:
                trx_map[cur_dp]["temp"] = f"{m_tm.group(1)} °C"

    lldp_map: dict[str, dict] = {}
    for line in lldp_txt.splitlines():
        m = re.match(r"^\s*(XGE\d+/\d+/\d+|40GE\d+/\d+/\d+|MEth\d+/\d+/\d+)\s+(\S+)\s+(\S+)\s+(\d+)", line)
        if m:
            pid = _norm_huawei_if(m.group(1))
            lldp_map[pid] = {"source": "lldp", "sysname": m.group(2), "port": m.group(3)}

    mac_rows: list[dict] = []
    macs_by_port: dict[str, list[str]] = {}
    for line in mac_txt.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4})\s+(\d+)/\S*\s+(\S+)\s+(\S+)", line)
        if not m:
            continue
        mac, vid, iface, mtype = _norm_mac(m.group(1)), int(m.group(2)), _norm_huawei_if(m.group(3)), m.group(4).lower()
        known = lss_by_mac.get(mac)
        mac_rows.append({"mac": mac, "vendor": known["label"] if known else None, "switch": sw_key, "port": iface, "vlan": vid, "type": mtype})
        macs_by_port.setdefault(iface, []).append(mac)

    all_ids = [f"XG0/0/{i}" for i in range(1, 49)] + [f"40GE0/0/{i}" for i in range(1, 7)]
    ports: list[dict] = []
    for pid in all_ids:
        is_40g = pid.startswith("40GE")
        num = int(re.search(r"(\d+)$", pid).group(1))
        c = phys_cfg.get(pid, {})
        br = live_brief.get(pid, {})
        lag_id = c.get("lag")
        lag_cfg = lags.get(lag_id, {}) if lag_id else {}

        admin_down = bool(c.get("is_shut")) or bool(lag_cfg.get("is_shut")) or bool(br.get("admin_down"))
        admin_state = "down" if admin_down else "up"
        oper_state = br.get("oper_state", "down")
        desc = c.get("desc", "")
        mode = c.get("mode", "none")
        vlans = c.get("vlans") or lag_cfg.get("vlans") or []

        lss_peer = lss_by_swp.get((sw_key, pid))
        ov = (overrides.get("ports", {}).get(sw_key, {}) or {}).get(pid, {})
        scope = _infer_scope(desc, ov.get("scope"), is_lss_port=bool(lss_peer))
        occ = _infer_occupancy(admin_state, oper_state, desc, mode, lag_id, vlans)
        trx = trx_map.get(pid, {"present": False})
        peer = lss_peer or lldp_map.get(pid)
        pmacs = sorted(set(macs_by_port.get(pid, []) + (macs_by_port.get(lag_id, []) if lag_id else [])))

        ports.append({
            "num": num,
            "id": pid,
            "name": c.get("name") or (pid if is_40g else f"XGigabitEthernet0/0/{num}"),
            "group": "40G" if is_40g else "10G",
            "speed_gbps": 40 if is_40g else 10,
            "oper_speed_gbps": (40 if is_40g else 10) if oper_state == "up" else 0,
            "admin_state": admin_state,
            "oper_state": oper_state,
            "uptime": None,
            "description": desc,
            "scope": scope,
            "occupancy": occ,
            "mode": mode,
            "lag": lag_id,
            "vlans": vlans,
            "peer": peer,
            "transceiver": trx,
            "in_errors": br.get("in_errors", 0),
            "out_errors": br.get("out_errors", 0),
            "mac_count": len(pmacs),
            "macs": pmacs[:20],
            "note": ov.get("note"),
            "drift": [],
        })

    return {
        "name": "SW-INT-01",
        "vendor": "Huawei",
        "mgmt_ip": "10.207.128.20",
        "port_groups": ["10G", "40G"],
        "vrfs": ["default"],
        "ports": ports,
        "svis": svis,
        "routes": routes,
        "vlan_names": vlan_names,
        "mac_rows": mac_rows,
    }


def _build_ipam(switches: dict, global_cfg: dict, stand_ip_allocs: list[dict]) -> list[dict]:
    vlan_map: dict[int, dict] = {}

    for sw_key, sw in switches.items():
        vnames = sw.get("vlan_names", {})
        for svi in sw.get("svis", []):
            vid = svi["vlan"]
            iface = ipaddress.IPv4Interface(svi["cidr"])
            net = iface.network
            rec = vlan_map.setdefault(vid, {
                "vlan": vid,
                "name": svi.get("name") or vnames.get(vid) or f"VLAN-{vid}",
                "vrf": svi.get("vrf", "default"),
                "subnet": str(net),
                "gateway": str(iface.ip),
                "usable_total": max(0, net.num_addresses - 2),
                "allocations": [],
                "free_ips": [],
                "endpoints": [],
                "_net": net,
                "_used": set(),
            })
            ip_s = str(iface.ip)
            if ip_s not in rec["_used"]:
                rec["_used"].add(ip_s)
                rec["allocations"].append({"ip": ip_s, "role": "gateway", "node": f"{sw['name']} (SVI {vid})", "source": f"{sw_key}.cfg"})

        for p in sw.get("ports", []):
            for vid in p.get("vlans", []):
                if vid == 1:
                    continue
                rec = vlan_map.setdefault(vid, {
                    "vlan": vid,
                    "name": vnames.get(vid) or f"VLAN-{vid}",
                    "vrf": "default",
                    "subnet": "L2 / без SVI на свитчах",
                    "gateway": "—",
                    "usable_total": 0,
                    "allocations": [],
                    "free_ips": [],
                    "endpoints": [],
                    "_net": None,
                    "_used": set(),
                })
                tag = f"{sw_key}:{p['id']}"
                if p.get("description"):
                    tag += f" ({p['description']})"
                rec["endpoints"].append(tag)

    # Приоритет 1: точные IP активного режима из stand.yml
    for alloc in stand_ip_allocs:
        try:
            ip_obj = ipaddress.IPv4Address(alloc["ip"])
        except Exception:
            continue
        for rec in vlan_map.values():
            net = rec.get("_net")
            if net and ip_obj in net and alloc["ip"] not in rec["_used"]:
                rec["_used"].add(alloc["ip"])
                rec["allocations"].append(alloc)

    # Приоритет 2: IP из global.yaml
    flat_ips: list[tuple[str, str]] = []
    def _walk(obj, prefix=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                _walk(v, f"{prefix}.{k}" if prefix else str(k))
        elif isinstance(obj, list):
            for idx, v in enumerate(obj):
                _walk(v, f"{prefix}[{idx}]")
        elif isinstance(obj, str):
            m = re.match(r"^(\d+\.\d+\.\d+\.\d+)(?:/\d+)?$", obj.strip())
            if m:
                flat_ips.append((m.group(1), prefix))

    _walk(global_cfg)
    for ip_s, path_k in flat_ips:
        try:
            ip_obj = ipaddress.IPv4Address(ip_s)
        except Exception:
            continue
        for rec in vlan_map.values():
            net = rec.get("_net")
            if net and ip_obj in net and ip_s not in rec["_used"]:
                rec["_used"].add(ip_s)
                rec["allocations"].append({"ip": ip_s, "role": path_k.split(".")[-1], "node": path_k, "source": "global.yaml"})

    # Приоритет 3: next-hop адреса из статических маршрутов (DUT и т.д.)
    for sw_key, sw in switches.items():
        for rt in sw.get("routes", []):
            nh = rt.get("next_hop")
            try:
                ip_obj = ipaddress.IPv4Address(nh)
            except Exception:
                continue
            for rec in vlan_map.values():
                net = rec.get("_net")
                if net and ip_obj in net and nh not in rec["_used"]:
                    rec["_used"].add(nh)
                    rec["allocations"].append({"ip": nh, "role": "route_nexthop", "node": f"next-hop ({rt['prefix']})", "source": f"{sw_key} routes"})

    result = []
    for vid in sorted(vlan_map.keys()):
        rec = vlan_map[vid]
        net = rec.pop("_net")
        used = rec.pop("_used")
        if net and net.num_addresses <= 256:
            rec["free_ips"] = [str(h) for h in net.hosts() if str(h) not in used]
        rec["allocations"].sort(key=lambda x: ipaddress.IPv4Address(x["ip"]))
        rec["endpoints"] = rec["endpoints"][:40]
        result.append(rec)
    return result


def main():
    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    overrides = _read_yaml(OVERRIDES_FILE)
    stand_cfg = {**_read_yaml(LAB_YML), **_read_yaml(LSS_YML)}
    global_cfg = _read_yaml(GLOBAL_YAML)
    prev_state = _read_json(PREV_FILE) or _read_json(STATE_FILE)

    lss_by_swp, lss_by_mac, stand_ip_allocs, active_mode = _load_lss_mapping(stand_cfg)

    sw_iep = _parse_eltex("sw-iep", RAW_DIR / "sw-iep", REPO_CFG_DIR / "sw-iep.cfg", overrides, lss_by_swp, lss_by_mac)
    sw_int = _parse_huawei("sw-int-01", RAW_DIR / "sw-int-01", REPO_CFG_DIR / "sw-int-01.cfg", overrides, lss_by_swp, lss_by_mac)

    switches_raw = {"sw-iep": sw_iep, "sw-int-01": sw_int}
    ipam = _build_ipam(switches_raw, global_cfg, stand_ip_allocs)

    mac_table = sw_iep["mac_rows"] + sw_int["mac_rows"]
    alerts: list[dict] = []

    # Проверка: не переехал ли MAC порта LSS (a1-d2) на другой порт свитча
    for mrow in mac_table:
        known = lss_by_mac.get(mrow["mac"])
        if known and (mrow["switch"] != known["sw_key"] or mrow["port"] != known["port_id"]):
            alerts.append({
                "severity": "crit",
                "switch": mrow["switch"],
                "object": mrow["port"],
                "code": "lss_port_moved",
                "message": f"MAC порта LSS:{known['chassis']} ({mrow['mac']}) замечен на {mrow['switch']}:{mrow['port']}, а по stand.yml/port_map.tsv должен быть на {known['sw_key']}:{known['port_id']}",
            })

    prev_oper: dict[tuple[str, str], str] = {}
    for sk, sv in (prev_state.get("switches") or {}).items():
        for p in sv.get("ports", []):
            prev_oper[(sk, p["id"])] = p.get("oper_state", "")

    all_ports = []
    lss_matched = 0
    for sw_key, sw in switches_raw.items():
        for p in sw["ports"]:
            all_ports.append(p)
            if (p.get("peer") or {}).get("chassis"):
                lss_matched += 1
            if p["occupancy"] == "untracked_active":
                p["drift"].append("untracked_active")
                alerts.append({
                    "severity": "crit", "switch": sw_key, "object": p["id"], "code": "untracked_active",
                    "message": f"Линк UP, но описание пустое или шаблонное ('{p['description'] or '—'}')",
                })
            if p["scope"] == "managed_active" and p["oper_state"] != "up":
                p["drift"].append("managed_port_down")
                alerts.append({
                    "severity": "crit", "switch": sw_key, "object": p["id"], "code": "managed_port_down",
                    "message": f"Управляемый порт LSS ({p['description']}) в состоянии {p['oper_state'].upper()}",
                })
            if (p.get("in_errors", 0) + p.get("out_errors", 0)) > 0:
                p["drift"].append("port_errors")
                alerts.append({
                    "severity": "warn", "switch": sw_key, "object": p["id"], "code": "port_errors",
                    "message": f"Счётчики ошибок на порту: in={p['in_errors']}, out={p['out_errors']}",
                })
            trx = p.get("transceiver") or {}
            if trx.get("present") and (trx.get("health") == "warn" or (trx.get("los") and p["admin_state"] == "up")):
                p["drift"].append("optical_warn")
                alerts.append({
                    "severity": "warn", "switch": sw_key, "object": p["id"], "code": "optical_warn",
                    "message": f"Предупреждение по оптике/DOM (type={trx.get('type')}, LOS={trx.get('los')}, Rx={trx.get('rx_power')})",
                })
            old_op = prev_oper.get((sw_key, p["id"]))
            if old_op and old_op != p["oper_state"]:
                alerts.append({
                    "severity": "info", "switch": sw_key, "object": p["id"], "code": "link_state_changed",
                    "message": f"Статус линка изменился с прошлого снимка: {old_op.upper()} -> {p['oper_state'].upper()} ({p['description'] or 'без описания'})",
                })

    sources_meta = {}
    for sw_key, sw in switches_raw.items():
        m = _read_json(RAW_DIR / sw_key / "meta.json")
        sources_meta[sw_key] = {
            "status": m.get("status", "ok"),
            "mgmt_ip": sw["mgmt_ip"],
            "vendor": sw["vendor"],
            "fetched_at": m.get("fetched_at", now_iso),
            "error": m.get("error"),
        }

    switches_out = {}
    for sw_key, sw in switches_raw.items():
        switches_out[sw_key] = {
            "name": sw["name"],
            "vendor": sw["vendor"],
            "mgmt_ip": sw["mgmt_ip"],
            "port_groups": sw["port_groups"],
            "vrfs": sw["vrfs"],
            "ports": sw["ports"],
            "routes": sw["routes"],
        }

    sw_iep_v500_vrf = switches_raw.get("sw-iep", {}).get("vlan500_vrf")
    if sources_meta.get("sw-iep", {}).get("status") == "ok" and sw_iep_v500_vrf:
        sw_iep_calibration = (sw_iep_v500_vrf == "VRF-INT-IEP")
    else:
        sw_iep_calibration = None

    state = {
        "schema_version": 1,
        "is_mock": False,
        "meta": {
            "generated_at": now_iso,
            "collector_host": os.uname().nodename,
            "active_stand_mode": active_mode,
            "sw_iep_calibration": sw_iep_calibration,
            "sw_iep_vlan500_vrf": sw_iep_v500_vrf,
            "sources": sources_meta,
        },
        "summary": {
            "ports_total": len(all_ports),
            "ports_up": sum(1 for p in all_ports if p["oper_state"] == "up"),
            "free_candidates": sum(1 for p in all_ports if p["occupancy"] == "free_candidate"),
            "ports_shutdown": sum(1 for p in all_ports if p["occupancy"] == "admin_shutdown"),
            "alerts_count": len(alerts),
        },
        "switches": switches_out,
        "ipam": ipam,
        "mac_table": mac_table,
        "alerts": alerts,
    }

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if STATE_FILE.is_file():
        try:
            PREV_FILE.write_text(STATE_FILE.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:
            pass
    tmp = STATE_DIR / "state.json.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, STATE_FILE)
    print(f"OK: wrote {STATE_FILE} (mode={active_mode}, lss_ports={lss_matched}, ports={len(all_ports)}, vlans={len(ipam)}, macs={len(mac_table)}, alerts={len(alerts)})")


if __name__ == "__main__":
    main()
