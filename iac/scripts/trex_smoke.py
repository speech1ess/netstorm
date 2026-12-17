#!/usr/bin/env python3
"""Quick ASTF smoke-test across all active TRex port pairs (/10 pools) + L1 ethtool delta."""
import argparse
import glob
import os
import subprocess
import sys

sys.path.insert(0, "/opt/trex/automation/trex_control_plane/interactive")
from trex.astf.api import (  # noqa: E402
    ASTFAssociationRule,
    ASTFClient,
    ASTFIPGen,
    ASTFIPGenDist,
    ASTFIPGenGlobal,
    ASTFProfile,
    ASTFProgram,
    ASTFTCPClientTemplate,
    ASTFTCPServerTemplate,
    ASTFTemplate,
)

L1_KEYS = ("rx_crc_errors_phy", "rx_pcs_symbol_err_phy", "rx_discards_phy", "tx_discards_phy", "rx_out_of_buffer")


def pci_to_netdev(pci: str) -> str | None:
    paths = glob.glob(f"/sys/bus/pci/devices/{pci}/net/*")
    return os.path.basename(paths[0]) if paths else None


def snap_ethtool(devs: list[str]) -> dict[str, dict[str, int]]:
    res = {}
    for d in devs:
        out = subprocess.check_output(["ethtool", "-S", d], text=True)
        vals = {}
        for line in out.splitlines():
            for k in L1_KEYS:
                if f" {k}:" in line:
                    vals[k] = int(line.split(":")[1].strip())
        res[d] = vals
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="127.0.0.1")
    ap.add_argument("--sync-port", type=int, default=4503)
    ap.add_argument("--async-port", type=int, default=4502)
    ap.add_argument("--mult", type=int, default=100)
    ap.add_argument("--duration", type=int, default=10)
    args = ap.parse_args()

    req = b"GET / HTTP/1.1\r\nHost: netstorm.local\r\nConnection: close\r\n\r\n"
    resp = b"HTTP/1.1 200 OK\r\nContent-Length: 1024\r\n\r\n" + b"A" * 1024

    prog_c = ASTFProgram()
    prog_c.send(req)
    prog_c.recv(len(resp))

    prog_s = ASTFProgram()
    prog_s.recv(len(req))
    prog_s.send(resp)

    ip_gen = ASTFIPGen(
        glob=ASTFIPGenGlobal(ip_offset="0.64.0.0"),
        dist_client=ASTFIPGenDist(ip_range=["15.0.0.1", "15.0.255.254"], distribution="seq"),
        dist_server=ASTFIPGenDist(ip_range=["47.0.0.1", "47.0.0.254"], distribution="seq"),
    )
    profile = ASTFProfile(
        default_ip_gen=ip_gen,
        templates=[
            ASTFTemplate(
                client_template=ASTFTCPClientTemplate(program=prog_c, ip_gen=ip_gen, port=80),
                server_template=ASTFTCPServerTemplate(program=prog_s, assoc=ASTFAssociationRule(port=80)),
            )
        ],
    )

    c = ASTFClient(server=args.server, sync_port=args.sync_port, async_port=args.async_port)
    c.connect()
    failed = False
    try:
        ports = sorted(c.get_all_ports())
        devs = [d for d in (pci_to_netdev(c.get_port(pid).info.get("pci_addr", "")) for pid in ports) if d]
        before = snap_ethtool(devs)

        c.acquire(force=True)
        c.reset()
        c.load_profile(profile)
        c.clear_stats()
        c.start(mult=args.mult, duration=args.duration)
        c.wait_on_traffic()
        st = c.get_stats()

        print("=== Per-port stats ===")
        for pid in ports:
            ps = st[pid]
            print(f"port {pid}: tx_pkts={ps['opackets']} rx_pkts={ps['ipackets']} tx_err={ps['oerrors']} rx_err={ps['ierrors']}")
            if ps["opackets"] == 0 or ps["ipackets"] == 0 or ps["oerrors"] > 0 or ps["ierrors"] > 0:
                failed = True

        t_c = st["traffic"]["client"]
        t_s = st["traffic"]["server"]
        drops = t_c.get("tcps_drops") or 0
        print(f"TCP client: attempt={t_c.get('tcps_connattempt')} connects={t_c.get('tcps_connects')} closed={t_c.get('tcps_closed')} drops={drops}")
        print(f"TCP server: accepts={t_s.get('tcps_accepts')} closed={t_s.get('tcps_closed')}")
        if drops > 0 or t_c.get("tcps_connects", 0) == 0:
            failed = True
    finally:
        c.disconnect()

    after = snap_ethtool(devs)
    print("=== L1 ethtool delta ===")
    for d in devs:
        delta = {k: after[d][k] - before[d][k] for k in L1_KEYS if after[d][k] != before[d][k]}
        print(f"{d}: {delta if delta else '0 errors'}")
        if delta:
            failed = True

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
