#!/usr/bin/env python3
"""Diff-based NetOps applier for Eltex MES5500-32 (SW-IEP)."""
import argparse
import json
import os
import pty
import re
import select
import sys
import time


def parse_running(text: str) -> dict:
    blocks = {}
    cur_iface = None
    routes = {"VRF-EXT-IEP": set(), "VRF-INT-IEP": set()}

    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("interface "):
            cur_iface = line.split("interface ", 1)[1].strip()
            blocks[cur_iface] = []
            continue
        if cur_iface is not None:
            if line == "exit":
                cur_iface = None
            else:
                blocks[cur_iface].append(line.strip())
            continue
        m = re.match(r"^ip route\s+(\S+\s+/\d+\s+\S+)\s+vrf\s+(VRF-(?:EXT|INT)-IEP)$", line)
        if m:
            routes[m.group(2)].add(m.group(1))

    return {"blocks": blocks, "routes": routes}


def build_plan(running: dict, base: dict, dut: dict) -> list:
    blocks = running["blocks"]
    cur_routes = running["routes"]
    cmds = []

    target_v500_vrf = dut["vlan500_vrf"]
    v500_lines = blocks.get("vlan 500", [])
    cur_v500_vrf = next((l.split()[2] for l in v500_lines if l.startswith("ip vrf ")), None)
    cur_v500_ip = next((l for l in v500_lines if l.startswith("ip address ")), "")
    want_v500_ip = f"ip address {base['vlan500_ip']} {base['vlan500_mask']}"

    # Целевые таблицы маршрутизации в обоих VRF
    want_routes = {"VRF-EXT-IEP": set(), "VRF-INT-IEP": set()}
    want_routes[target_v500_vrf].update(base["client_side_routes"])
    want_routes["VRF-INT-IEP"].update(base["server_side_routes"])
    want_routes["VRF-EXT-IEP"].update(dut.get("ext_dut_routes", []))
    want_routes["VRF-INT-IEP"].update(dut.get("int_dut_routes", []))

    # 1. Удалить лишние статические маршруты ДО переключения VRF
    for vrf in ("VRF-EXT-IEP", "VRF-INT-IEP"):
        for r in sorted(cur_routes[vrf] - want_routes[vrf]):
            cmds.append(f"no ip route {r} vrf {vrf}")

    # 2. Проверить порты генератора (base)
    for iface, cfg in base["generator_ports"].items():
        lines = blocks.get(iface, [])
        sub = []
        want_desc = f"description {cfg['description']}"
        want_vlan = f"switchport access vlan {cfg['access_vlan']}"
        if want_desc not in lines:
            sub.append(f" {want_desc}")
        if "spanning-tree portfast" not in lines:
            sub.append(" spanning-tree portfast")
        if want_vlan not in lines:
            sub.append(f" {want_vlan}")
        if cfg.get("fec") and f"fec {cfg['fec']}" not in lines:
            sub.append(f" fec {cfg['fec']}")
        if sub:
            cmds.append(f"interface {iface}")
            cmds.extend(sub)
            cmds.append("exit")

    # 3. Управление shutdown / no shutdown на DUT Port-Channel
    active_pos = set(dut.get("active_port_channels", []))
    for po_num in base["managed_dut_port_channels"]:
        po_name = f"Port-Channel{po_num}"
        if po_name not in blocks:
            continue
        is_shut = "shutdown" in blocks[po_name]
        want_shut = po_num not in active_pos
        if is_shut != want_shut:
            cmds.append(f"interface {po_name}")
            cmds.append(" shutdown" if want_shut else " no shutdown")
            cmds.append("exit")

    # 4. Перенос SVI vlan 500 между VRF (если нужно)
    if cur_v500_vrf != target_v500_vrf or cur_v500_ip != want_v500_ip:
        cmds.append("interface vlan 500")
        if cur_v500_vrf != target_v500_vrf:
            cmds.append(" no ip address")
            if cur_v500_vrf:
                cmds.append(" no ip vrf")
            cmds.append(f" ip vrf {target_v500_vrf}")
        cmds.append(f" {want_v500_ip}")
        cmds.append("exit")

    # 5. Добавить недостающие маршруты
    for vrf in ("VRF-EXT-IEP", "VRF-INT-IEP"):
        for r in sorted(want_routes[vrf] - cur_routes[vrf]):
            cmds.append(f"ip route {r} vrf {vrf}")

    return cmds


def _read_until(fd: int, pattern: re.Pattern, timeout: float = 15.0, nudge: bool = True) -> str:
    buf = ""
    now = time.time()
    end = now + timeout
    last_rx = now
    nudged = False
    while time.time() < end:
        r, _, _ = select.select([fd], [], [], 0.25)
        if not r:
            if nudge and not nudged and buf and (time.time() - last_rx) >= 2.0:
                os.write(fd, b"\n")
                nudged = True
                last_rx = time.time()
            continue
        last_rx = time.time()
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk.decode("utf-8", errors="replace").replace("\r", "")
        if pattern.search(buf):
            return buf
    raise TimeoutError(f"Timeout waiting for switch prompt. Tail:\n{buf[-400:]}")


def apply_eltex(host: str, user: str, pass_file: str, cmds: list, save: bool) -> str:
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp(
            "sshpass",
            [
                "sshpass", "-f", pass_file,
                "ssh", "-tt", "-o", "StrictHostKeyChecking=accept-new",
                f"{user}@{host}",
            ],
        )

    prompt_re = re.compile(r"(?m)^SW-IEP(?:\([^)]+\))?#\s*$")
    yn_or_prompt_re = re.compile(r"(?m)(?:\(Y/N\)\[N\]\s*\?|^SW-IEP#\s*)$")
    err_re = re.compile(r"(?:Unrecognized|Illegal|Invalid|Cannot|Incomplete|%\s*Error|locked by)", re.I)
    transcript = []

    try:
        out = _read_until(fd, prompt_re, timeout=20.0)
        transcript.append(out)

        seq = ["configure terminal"] + cmds + ["end"]
        for c in seq:
            os.write(fd, (c + "\n").encode("utf-8"))
            out = _read_until(fd, prompt_re, timeout=15.0)
            transcript.append(out)
            clean_lines = [l for l in out.splitlines() if not re.search(r"%[A-Z0-9_-]+-[A-Z]-", l)]
            if err_re.search("\n".join(clean_lines)):
                raise RuntimeError(f"Switch rejected command '{c}':\n{out}")

        if save:
            saved = False
            for attempt in range(1, 6):
                os.write(fd, b"write\n")
                out = _read_until(fd, yn_or_prompt_re, timeout=20.0)
                transcript.append(out)
                if "(Y/N)" in out:
                    os.write(fd, b"Y\n")
                    out2 = _read_until(fd, prompt_re, timeout=30.0)
                    transcript.append(out2)
                    if "Copy succeeded" in out2 or "completed successfully" in out2:
                        saved = True
                        break
                if "locked" in out.lower():
                    time.sleep(3)
                    continue
            if not saved:
                raise RuntimeError("Failed to save startup-config after 5 attempts")

        os.write(fd, b"exit\n")
        time.sleep(0.5)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass

    return "".join(transcript)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--running", required=True)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--host", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--pass-file", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args()

    running_text = open(args.running, encoding="utf-8").read()
    spec = json.loads(open(args.spec, encoding="utf-8").read())

    running = parse_running(running_text)
    cmds = build_plan(running, spec["base"], spec["dut"])

    if not cmds:
        print(json.dumps({"changed": False, "commands": []}, ensure_ascii=False))
        return

    if not args.apply:
        print(json.dumps({"changed": True, "dry_run": True, "commands": cmds}, ensure_ascii=False))
        return

    log = apply_eltex(args.host, args.user, args.pass_file, cmds, save=not args.no_save)
    print(json.dumps({"changed": True, "dry_run": False, "commands": cmds, "transcript_tail": log[-1200:]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
