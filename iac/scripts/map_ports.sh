#!/usr/bin/env bash
set -u

ONLY_MLX5=0
LIST_ONLY=0
OUT_FILE="/opt/pmi/iac/configs/port_map.tsv"
BLINK_SEC=15

for arg in "$@"; do
  case "$arg" in
    --mlx5) ONLY_MLX5=1 ;;
    --list) LIST_ONLY=1 ;;
    -h|--help)
      echo "Usage: sudo netstorm-map-ports [--mlx5] [--list] [output.tsv]"
      exit 0
      ;;
    *) OUT_FILE="$arg" ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  echo "Запускай от root: sudo $0 $*" >&2
  exit 1
fi

BLINK_PID=""
stop_blink() {
  if [ -n "${BLINK_PID:-}" ]; then
    kill "$BLINK_PID" 2>/dev/null || true
    wait "$BLINK_PID" 2>/dev/null || true
    BLINK_PID=""
  fi
}
trap stop_blink EXIT INT TERM

run_in_ns() {
  local ns="$1"; shift
  if [ "$ns" = "root" ]; then
    "$@"
  else
    ip netns exec "$ns" "$@"
  fi
}

start_blink() {
  local ns="$1" iface="$2"
  run_in_ns "$ns" ethtool -p "$iface" "$BLINK_SEC" >/dev/null 2>&1 &
  BLINK_PID=$!
}

get_xcvr() {
  local ns="$1" iface="$2" raw vendor pn len smf
  raw=$(run_in_ns "$ns" ethtool -m "$iface" 2>/dev/null || true)
  if [ -z "$raw" ]; then
    echo "-"
    return
  fi
  vendor=$(awk -F': ' '/Vendor name/{gsub(/^[ \t]+|[ \t]+$/, "", $2); print $2; exit}' <<< "$raw")
  pn=$(awk -F': ' '/Vendor PN/{gsub(/^[ \t]+|[ \t]+$/, "", $2); print $2; exit}' <<< "$raw")
  len=$(awk -F': ' '/Length \(Copper or Active cable\)/{gsub(/^[ \t]+|[ \t]+$/, "", $2); print $2; exit}' <<< "$raw")
  if [ -z "$len" ] || [ "$len" = "0m" ]; then
    smf=$(awk -F': ' '/Length \(SMF,km\)/{gsub(/^[ \t]+|[ \t]+$/, "", $2); print $2; exit}' <<< "$raw")
    [ -n "$smf" ] && [ "$smf" != "0km" ] && len="$smf"
  fi
  printf "%s %s (%s)" "${vendor:-?}" "${pn:-?}" "${len:-?}" | tr '\t\n' '  '
}

collect_ns() {
  local ns="$1"
  run_in_ns "$ns" bash -c '
    ns="$1"; only_mlx5="$2"
    for nic in /sys/class/net/*; do
      [ -e "$nic/device" ] || continue
      iface=$(basename "$nic")
      drv=$(basename "$(readlink -f "$nic/device/driver" 2>/dev/null)" 2>/dev/null || echo "-")
      if [ "$only_mlx5" -eq 1 ] && [ "$drv" != "mlx5_core" ]; then
        continue
      fi
      pci=$(basename "$(readlink -f "$nic/device")")
      numa=$(cat "$nic/device/numa_node" 2>/dev/null || echo "-")
      mac=$(cat "$nic/address" 2>/dev/null || echo "-")
      state=$(cat "$nic/operstate" 2>/dev/null || echo "-")
      alias=$(cat "$nic/ifalias" 2>/dev/null | tr "\t\n" "  ")
      [ -z "$alias" ] && alias="-"
      printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
        "$pci" "$iface" "$ns" "$mac" "$numa" "$drv" "$state" "$alias"
    done
  ' _ "$ns" "$ONLY_MLX5"
}

mapfile -t PORTS < <(
  {
    collect_ns "root"
    while read -r ns _; do
      [ -n "${ns:-}" ] && collect_ns "$ns"
    done < <(ip netns list)
  } | sort -t$'\t' -k1,1
)

if [ "${#PORTS[@]}" -eq 0 ]; then
  echo "Физические сетевые интерфейсы не найдены." >&2
  exit 1
fi

if [ "$LIST_ONLY" -eq 1 ]; then
  {
    printf "IFACE\tNETNS\tPCI\tNUMA\tDRV\tSTATE\tMAC\tIFALIAS\tTRANSCEIVER\n"
    for line in "${PORTS[@]}"; do
      IFS=$'\t' read -r pci iface ns mac numa drv state alias <<< "$line"
      xcvr=$(get_xcvr "$ns" "$iface")
      printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
        "$iface" "$ns" "$pci" "$numa" "$drv" "$state" "$mac" "$alias" "$xcvr"
    done
  } | column -t -s $'\t'
  exit 0
fi

mkdir -p "$(dirname "$OUT_FILE")"
if [ ! -f "$OUT_FILE" ]; then
  printf "CHASSIS_PORT\tSWITCH_PORT\tIFACE\tNETNS\tMAC\tPCI\tNUMA\tDRIVER\tSTATE\tTRANSCEIVER\n" > "$OUT_FILE"
fi

total="${#PORTS[@]}"
idx=0

for line in "${PORTS[@]}"; do
  idx=$((idx + 1))
  IFS=$'\t' read -r pci iface ns mac numa drv state alias <<< "$line"
  xcvr=$(get_xcvr "$ns" "$iface")

  echo "================================================================"
  printf "[%d/%d] %s  (netns: %s | ifalias: %s)\n" "$idx" "$total" "$iface" "$ns" "$alias"
  printf "  PCI: %s (NUMA %s) | drv: %s | state: %s\n" "$pci" "$numa" "$drv" "$state"
  printf "  MAC: %s | xcvr: %s\n" "$mac" "$xcvr"

  chassis=""
  while true; do
    stop_blink
    echo "  >>> Мигаю диодом $iface (${BLINK_SEC} сек)..."
    start_blink "$ns" "$iface"

    read -r -p "  Имя порта на морде [r=ещё ${BLINK_SEC}с, s=пропустить, q=выход]: " chassis < /dev/tty || chassis="q"
    stop_blink

    case "$chassis" in
      r|R) continue ;;
      q|Q)
        echo "Выход. Всё пройденное сохранено в $OUT_FILE"
        break 2
        ;;
      s|S|"")
        echo "  Пропущен."
        chassis=""
        break
        ;;
      *) break ;;
    esac
  done

  [ -z "$chassis" ] && continue

  read -r -p "  Порт на свитче (напр. SW-IEP:hu1/0/21, Enter=потом): " sw_port < /dev/tty || sw_port=""
  sw_port="${sw_port:--}"

  chassis="${chassis//$'\t'/ }"
  sw_port="${sw_port//$'\t'/ }"

  printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
    "$chassis" "$sw_port" "$iface" "$ns" "$mac" "$pci" "$numa" "$drv" "$state" "$xcvr" >> "$OUT_FILE"
  echo "  Записано."
done

echo ""
echo "=== Итоговая таблица ($OUT_FILE) ==="
column -t -s $'\t' "$OUT_FILE"
