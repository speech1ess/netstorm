#!/usr/bin/env python3
"""Standalone Zabbix trapper sender (ZBXD v1 protocol over TCP)."""
import argparse
import json
import socket
import struct
import sys


def send_trap(zabbix_ip: str, zabbix_port: int, target_host: str, key: str, value: str, timeout: float = 3.0) -> None:
    payload = {
        "request": "sender data",
        "data": [{"host": target_host, "key": key, "value": value}],
    }
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    packet = b"ZBXD\x01" + struct.pack("<Q", len(raw)) + raw
    with socket.create_connection((zabbix_ip, zabbix_port), timeout=timeout) as sock:
        sock.sendall(packet)
        hdr = b""
        while len(hdr) < 13:
            chunk = sock.recv(13 - len(hdr))
            if not chunk:
                break
            hdr += chunk
        body = b""
        if len(hdr) == 13 and hdr[:5] == b"ZBXD\x01":
            body_len = struct.unpack("<Q", hdr[5:])[0]
            while len(body) < body_len:
                chunk = sock.recv(min(4096, body_len - len(body)))
                if not chunk:
                    break
                body += chunk
        if body:
            try:
                info = json.loads(body.decode("utf-8", errors="replace"))
                print(f"[Zabbix] {target_host} {key}={value} -> {info.get('info', body)}")
            except Exception:
                print(f"[Zabbix] {target_host} {key}={value} -> {body!r}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zabbix-ip", default="10.207.87.13")
    ap.add_argument("--zabbix-port", type=int, default=10051)
    ap.add_argument("--host", required=True, dest="target_host")
    ap.add_argument("--key", required=True)
    ap.add_argument("--value", required=True)
    args = ap.parse_args()

    try:
        send_trap(args.zabbix_ip, args.zabbix_port, args.target_host, args.key, args.value)
    except Exception as exc:
        print(f"[WARN] Zabbix trap failed ({args.key}): {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
