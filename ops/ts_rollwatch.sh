#!/usr/bin/env bash
# ts_rollwatch.sh — capture the exact instant the 00:00 UTC anchor rolls.
#
# ts_midnight_probe.sh takes two snapshots, T0 and T+15m. That proves the roll
# happened but not when, and not that the other fields were untouched at the
# moment it moved. This polls the three state files every 10 s until 00:30 UTC
# and writes a snapshot every time a file's content changes, so the transition
# is timestamped to the second.
#
# Read-only. It never writes a state file, never touches a chart, never trades.
set -u
C="${TS_FILE_ROOT:-/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files}"
MT5="${TS_MT5_ROOT:-/root/.mt5/drive_c/Program Files/MetaTrader 5}"
OUT="${TS_ROLLWATCH_LOG:-/root/fx6v2/logs/rollwatch.log}"
SYMS="EURUSD GBPUSD AUDUSD"
DEADLINE="${1:-0030}"   # HHMM UTC on the next day; default 00:30

today=$(date -u +%Y%m%d)
# Deadline is HH:MM UTC. Use today's if it is still ahead, else tomorrow's.
# (A bare "tomorrow HH:MM" runs 24 h when started just after midnight.)
if [ -n "${TS_ROLLWATCH_STOP:-}" ]; then
  stop="$TS_ROLLWATCH_STOP"
else
  stop=$(date -u -d "$(date -u +%Y-%m-%d) $DEADLINE" +%s 2>/dev/null) || stop=0
  [ "$stop" -le "$(date -u +%s)" ] && stop=$(date -u -d "tomorrow $DEADLINE" +%s 2>/dev/null) || true
  [ "${stop:-0}" -gt 0 ] || stop=$(( $(date -u +%s) + 3600 ))
fi

{
  echo "rollwatch armed $(date -u +%FT%TZ), deadline $(date -u -d "@$stop" +%FT%TZ)"
  echo "polling every 10s, snapshot on content change"
  echo
} > "$OUT"

declare -A last
for s in $SYMS; do
  f="$C/aquaguard_v1_state_$s.csv"
  last[$s]=$(sha256sum "$f" 2>/dev/null | cut -d' ' -f1)
done

jlines() { cat "$MT5/MQL5/logs/$today.log" "$MT5/MQL5/logs/$(date -u +%Y%m%d).log" 2>/dev/null | tr -d '\000'; }
seen_ag=$(jlines | grep -ac "AG: " 2>/dev/null); seen_ag=${seen_ag:-0}

while [ "$(date -u +%s)" -lt "$stop" ]; do
  for s in $SYMS; do
    f="$C/aquaguard_v1_state_$s.csv"
    [ -f "$f" ] || continue
    h=$(sha256sum "$f" 2>/dev/null | cut -d' ' -f1)
    [ "$h" = "${last[$s]}" ] && continue
    {
      echo "===== $(date -u +%FT%TZ)  $s  changed ====="
      sed 's/^/  /' "$f" | tr -d '\r'
      echo
    } >> "$OUT"
    last[$s]="$h"
  done

  # New AG: lines are the EA's own account of what it did at the roll.
  now_ag=$(jlines | grep -ac "AG: " 2>/dev/null); now_ag=${now_ag:-0}
  if [ "${now_ag:-0}" -gt "${seen_ag:-0}" ]; then
    {
      echo "----- $(date -u +%FT%TZ)  new AG lines -----"
      jlines | grep -a "AG: " | tail -n $(( now_ag - seen_ag )) | tr -d '\r' | sed 's/^/  /'
      echo
    } >> "$OUT"
    seen_ag=$now_ag
  fi

  sleep 10
done

echo "ROLLWATCH COMPLETE $(date -u +%FT%TZ)" >> "$OUT"
