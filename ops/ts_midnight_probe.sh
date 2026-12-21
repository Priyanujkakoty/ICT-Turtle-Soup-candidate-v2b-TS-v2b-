#!/bin/bash
# One-shot probe: capture the first UTC-midnight anchor roll on the live account.
# Read-only. Writes to /root/fx6v2/logs/midnight_probe.log and exits.
set -u
C="/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files"
MT5="/root/.mt5/drive_c/Program Files/MetaTrader 5"
OUT=/root/fx6v2/logs/midnight_probe.log

# MT5 opens a new log file on its first write after midnight, so just after
# 00:00 today's file may not exist yet. Both days are concatenated in
# chronological order so the snapshot never reads an empty file and calls it
# "no AG activity".
both() { cat "$MT5/$1/$(date -u -d yesterday +%Y%m%d).log" "$MT5/$1/$(date -u +%Y%m%d).log" 2>/dev/null | tr -d '\000'; }

snap() {
  local tag="$1"
  {
    echo "===== $tag  $(date -u +%FT%TZ) ====="
    echo "--- AG state files ---"
    for f in "$C"/aquaguard_v1_state_*.csv; do
      [ -f "$f" ] || continue
      echo "  [$(basename "$f")]"
      sed 's/^/    /' "$f"
    done
    echo "--- AG log lines, last 20 (yesterday+today) ---"
    both "MQL5/logs" | grep -a "AG: " | tail -20 | tr -d '\r' | sed 's/^/  /'
    echo "--- newest signal row per symbol ---"
    for f in "$C"/ts_v2_signals_*.csv; do
      [ -f "$f" ] || continue
      printf "  %-26s %s\n" "$(basename "$f")" "$(tail -1 "$f" | awk -F, '{print "phase="$40" accepted="$15" prob="$13}')"
    done
    echo "--- positions ---"
    both "logs" | grep -a "terminal synchronized" | tail -1 | tr -d '\r' | sed 's/^/  /'
    echo "--- terminal log file for the new day exists? ---"
    [ -f "$MT5/logs/$(date -u +%Y%m%d).log" ] && echo "  yes" || echo "  not yet (MT5 opens it on first write)"
    echo
  } >> "$OUT"
}

D0=$(date -u +%Y%m%d)
echo "probe armed $(date -u +%FT%TZ), waiting for the UTC date to change from $D0" > "$OUT"
while [ "$(date -u +%Y%m%d)" = "$D0" ]; do sleep 15; done
snap "T0  first snapshot after the UTC date change"
sleep 900
snap "T+15m  second snapshot"
echo "PROBE COMPLETE $(date -u +%FT%TZ)" >> "$OUT"