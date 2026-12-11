#!/usr/bin/env bash
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: Run as root." >&2
    exit 1
fi

echo "=== NetStorm IaC Bootstrap ==="

if command -v ansible-playbook >/dev/null 2>&1; then
    echo "[OK] Ansible already installed: $(ansible-playbook --version | head -n 1)"
else
    echo "[*] Updating apt cache..."
    apt-get update -y || true

    echo "[*] Installing base packages & Ansible..."
    apt-get install -y curl git python3 python3-pip jq || true

    if ! apt-get install -y ansible; then
        CODENAME=$(. /etc/os-release && echo "${VERSION_CODENAME:-bullseye}")
        echo "[WARN] Default apt install failed, trying release branch '${CODENAME}'..."
        apt-get install -y "ansible/${CODENAME}" "python3-cryptography/${CODENAME}"
    fi
fi

echo "[*] Verifying Ansible controller..."
ansible-playbook --version | head -n 2
echo "=== Bootstrap complete ==="
