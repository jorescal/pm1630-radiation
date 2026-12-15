#!/usr/bin/env bash
# Update the bridge code on gcp-bridge (CT 205) to a pinned commit of jorescal/pm1630-radiation.
# Run as root inside the CT (proxmox-a: `pct enter 205`):  bash bridge_deploy.sh <commit> [local-file]
# If the CT cannot resolve GitHub (it uses DC1 for DNS), fetch on the proxmox-a host instead and pass the file:
#   proxmox-a: curl -fsSLO https://raw.githubusercontent.com/jorescal/pm1630-radiation/<commit>/bridge/pm1630_bridge.py
#              pct push 205 pm1630_bridge.py /tmp/pm1630_bridge.py && pct push 205 bridge_deploy.sh /tmp/bridge_deploy.sh
#              pct exec 205 -- bash /tmp/bridge_deploy.sh <commit> /tmp/pm1630_bridge.py
# Keeps bridge.env and the SQLite queue; backs up the old script; restarts; shows the journal.
set -euo pipefail
C="${1:?usage: bash bridge_deploy.sh <commit>}"
U="https://raw.githubusercontent.com/jorescal/pm1630-radiation/$C/bridge"
D=/opt/pm1630-bridge
TMP=$(mktemp -d)
if [ -n "${2:-}" ]; then cp "$2" "$TMP/pm1630_bridge.py"; else curl -fsSL "$U/pm1630_bridge.py" -o "$TMP/pm1630_bridge.py"; fi
grep -q OFFLINE_GRACE_S "$TMP/pm1630_bridge.py" || { echo "STOP: commit $C has no de-dup code"; exit 1; }
"$D/venv/bin/python" -m py_compile "$TMP/pm1630_bridge.py"
echo "new sha256: $(sha256sum "$TMP/pm1630_bridge.py" | cut -c1-16)…  old: $(sha256sum "$D/pm1630_bridge.py" | cut -c1-16)…"
cp -p "$D/pm1630_bridge.py" "$D/pm1630_bridge.py.bak-$(date +%Y%m%d-%H%M%S)"
install -m 644 -o root -g root "$TMP/pm1630_bridge.py" "$D/pm1630_bridge.py"
systemctl restart pm1630-bridge
sleep 75
systemctl is-active pm1630-bridge
journalctl -u pm1630-bridge --since "-80s" --no-pager -o cat | tail -8
