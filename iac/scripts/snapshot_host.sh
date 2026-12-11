#!/usr/bin/env bash
set -u

TS=$(date +%Y%m%d_%H%M%S)
SNAP_DIR="/opt/pmi/iac/snapshots/${TS}"
mkdir -p "${SNAP_DIR}"/{os,systemd,trex,nginx,monitoring,pmi_config,hw,custom}

echo "=== NetStorm Host Snapshot -> ${SNAP_DIR} ==="

copy_if_exists() {
    local src="$1" dst="$2"
    if [ -e "$src" ]; then
        cp -a "$src" "$dst" 2>/dev/null || true
    fi
}

# 1. OS, ядро, сеть, автозапуск
copy_if_exists /etc/default/grub                  "${SNAP_DIR}/os/"
copy_if_exists /proc/cmdline                      "${SNAP_DIR}/os/proc_cmdline.txt"
copy_if_exists /etc/sysctl.conf                   "${SNAP_DIR}/os/"
copy_if_exists /etc/sysctl.d                      "${SNAP_DIR}/os/"
copy_if_exists /etc/security/limits.d             "${SNAP_DIR}/os/"
copy_if_exists /etc/modules-load.d                "${SNAP_DIR}/os/"
copy_if_exists /etc/network                       "${SNAP_DIR}/os/"
copy_if_exists /etc/netplan                       "${SNAP_DIR}/os/"
copy_if_exists /etc/rc.local                      "${SNAP_DIR}/os/"
copy_if_exists /etc/crontab                       "${SNAP_DIR}/os/"
copy_if_exists /etc/cron.d                        "${SNAP_DIR}/os/"
crontab -l > "${SNAP_DIR}/os/root_crontab.txt" 2>/dev/null || true

# 2. Все кастомные systemd-юниты (реальные файлы, не симлинки)
find /etc/systemd/system -maxdepth 2 -type f \( -name "*.service" -o -name "*.timer" -o -name "*.conf" \) \
    -exec cp --parents -a {} "${SNAP_DIR}/systemd/" \; 2>/dev/null || true

# 3. TRex, Nginx, конфиги NetStorm
for f in /etc/trex_cfg*.yaml; do copy_if_exists "$f" "${SNAP_DIR}/trex/"; done
copy_if_exists /etc/nginx                         "${SNAP_DIR}/nginx/"
copy_if_exists /opt/pmi/config/global.yaml        "${SNAP_DIR}/pmi_config/"

# 4. Конфиги мониторинга и экспортеров (по типовым путям)
for p in /etc/grafana /etc/victoriametrics /etc/victoria-metrics /etc/vmagent /etc/prometheus /etc/process-exporter /opt/monitoring; do
    copy_if_exists "$p" "${SNAP_DIR}/monitoring/"
done

# 5. Инвентарь /opt, /usr/local/bin и открытых портов (чтобы поймать кастомные экспортеры)
{
    echo "--- /opt ---"
    ls -la /opt
    echo -e "\n--- /usr/local/bin ---"
    ls -la /usr/local/bin
    echo -e "\n--- LISTENING TCP PORTS (HOST) ---"
    ss -tlnp 2>/dev/null || true
} > "${SNAP_DIR}/custom/inventory.txt"

# 6. Железо, Mellanox, NUMA, версии софта
{
    echo "--- LSPCI MELLANOX ---"
    lspci -D | grep -i mellanox
    echo -e "\n--- IBDEV2NETDEV ---"
    ibdev2netdev 2>/dev/null || true
    echo -e "\n--- NETNS LIST ---"
    ip netns list
    echo -e "\n--- HUGEPAGES ---"
    grep -H . /sys/devices/system/node/node*/hugepages/hugepages-*/nr_hugepages 2>/dev/null || true
    echo -e "\n--- OFED / KERNEL ---"
    uname -a
    ofed_info -s 2>/dev/null || true
    echo -e "\n--- TREX / PYTHON ---"
    (cd /opt/trex && ./t-rex-64 --help 2>/dev/null | head -n 2) || true
    python3 --version
} > "${SNAP_DIR}/hw/summary.txt"

for dev in $(lspci -D | grep -i mellanox | awk '{print $1}' | grep '\.0$'); do
    mlxconfig -d "$dev" q > "${SNAP_DIR}/hw/mlxconfig_${dev//:/_}.txt" 2>/dev/null || true
    flint -d "$dev" q > "${SNAP_DIR}/hw/flint_${dev//:/_}.txt" 2>/dev/null || true
done

pip3 freeze > "${SNAP_DIR}/hw/pip_freeze.txt" 2>/dev/null || true

# === КРАТКАЯ СВОДКА В КОНСОЛЬ ===
echo -e "\n[1] Custom systemd units & ExecStart:"
for u in $(find /etc/systemd/system -maxdepth 2 -type f \( -name "*.service" -o -name "*.timer" \) | sort); do
    echo "  * ${u}"
    grep -E "^(ExecStart|WorkingDirectory|EnvironmentFile|Environment)=" "$u" | sed 's/^/      /'
done

echo -e "\n[2] /opt & /usr/local/bin contents:"
ls -1 /opt | sed 's/^/  \/opt\//'
ls -1 /usr/local/bin 2>/dev/null | sed 's/^/  \/usr\/local\/bin\//'

echo -e "\n[3] Where netns / webserver / jmeter / hugepages / exporters are referenced:"
grep -rnE "webserver|vlan500-jmeter|netns|nr_hugepages|cpufreq|no_turbo" \
    /etc/systemd/system/ /etc/rc.local /etc/network/ /etc/cron* /usr/local/bin/ 2>/dev/null \
    | grep -v "Binary file" | head -n 50

echo -e "\n[4] Listening TCP ports (host):"
ss -tlnp 2>/dev/null | awk 'NR==1 || /exporter|victoria|vmagent|grafana|python|uvicorn|nginx|trex/'

echo -e "\nSnapshot saved to: ${SNAP_DIR}"
