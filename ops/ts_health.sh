#!/bin/bash
# ts_health.sh - TS AquaGuard v1 operational health check.
#
# Runs every 5 minutes from cron. Sends a Telegram message only on a change of
# problem set, so a healthy system stays silent. Always appends one heartbeat
# line to the log, so silence in Telegram never means silence in the system.
#
# Three sensors, each covering a failure the others cannot see:
#
#   1. switch     the terminal journal records every real toggle but not the
#                 state a cold start comes up in; the EA records its start state
#                 but never repeats. Whichever line is LATER wins.
#   2. liveness   the EA rewrites its AquaGuard state file every M15 bar, so a
#                 file that stops moving means OnTick stopped doing work - the
#                 one failure where service, charts, switch and position count
#                 all still look perfect.
#   3. mode       build, expert count, staged updater.
#
# DAY ROLLOVER. MT5 starts a fresh log file at UTC midnight, so "the last line"
# is not "the last line of today's file": just after midnight today's file is
# empty or nearly so, while the newest real marker is still in yesterday's. Both
# days are concatenated in chronological order and the LATER line is chosen by
# its position in that stream, never by comparing time-of-day strings.
set -u

MT5="${TS_MT5_ROOT:-/root/.mt5/drive_c/Program Files/MetaTrader 5}"
C="${TS_FILE_ROOT:-/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files}"
HOME_DIR="${TS_HOME:-/root/fx6v2}"
STALE_MIN="${TS_STALE_MIN:-25}"

STATE="$HOME_DIR/logs/ts_health.state"
LOG="$HOME_DIR/logs/ts_health.log"

TODAY=$(date -u +%Y%m%d)
YDAY=$(date -u -d yesterday +%Y%m%d)
JY="$MT5/logs/$YDAY.log";  JT="$MT5/logs/$TODAY.log"
EY="$MT5/MQL5/logs/$YDAY.log"; ET="$MT5/MQL5/logs/$TODAY.log"

mkdir -p "$HOME_DIR/logs"
[ -f "$STATE" ] || : > "$STATE"
[ -f "$HOME_DIR/etc/tg.env" ] && . "$HOME_DIR/etc/tg.env"

send() {
  [ "${TS_NO_SEND:-0}" = "1" ] && return 0
  [ -n "${TG_BOT_TOKEN:-}" ] && [ -n "${TG_CHAT_ID:-}" ] && \
    curl -s -m 10 "https://api.telegram.org/bot${TG_BOT_TOKEN}/sendMessage" \
      -d chat_id="$TG_CHAT_ID" --data-urlencode text="TS $1" >/dev/null 2>&1
  return 0
}

problems=""
add() { problems="${problems}$1; "; }

cat2() {
  [ -f "$1" ] && tr -d '\000' < "$1" 2>/dev/null
  [ -f "$2" ] && tr -d '\000' < "$2" 2>/dev/null
  return 0
}

# Newest matching line as "<dayflag>|<line>", 1 = today, 0 = yesterday.
# A line-number comparison inside two separate files is meaningless - the EA log
# and the journal are different streams - so recency is resolved on a real clock:
# dayflag * 86400 + seconds-of-day.
last_rec() {
  local y=$1 t=$2 pat=$3 l
  [ -f "$t" ] && l=$(tr -d '\000' < "$t" 2>/dev/null | grep -a "$pat" | tail -1)
  if [ -n "${l:-}" ]; then printf '1|%s' "$l"; return; fi
  [ -f "$y" ] && l=$(tr -d '\000' < "$y" 2>/dev/null | grep -a "$pat" | tail -1)
  [ -n "${l:-}" ] && printf '0|%s' "$l"
  return 0
}

# Newest matching line across the WHOLE history, as "YYYYMMDD|line".
# Build number, EA init and the switch transition are written once per terminal
# start, so a terminal that stays up longer than two days pushes them outside the
# today+yesterday window. Reading only those two files then reports the monitor's
# own staleness as a system fault - which is what happened at 2026-12-10T00:00Z,
# 157 heartbeats of build=unknown on a perfectly healthy system. Files are named
# by date, so a sorted walk gives chronological order and the last hit wins.
last_all() {
  local dir=$1 pat=$2 f l day="" line=""
  # while-read, not for-over-$(ls): the install path contains a space
  # ("Program Files") and word splitting tore it into three fail-open lookups.
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    l=$(tr -d '\000' < "$f" 2>/dev/null | grep -a "$pat" | tail -1)
    if [ -n "$l" ]; then day=$(basename "$f" .log); line=$l; fi
  done < <(ls -1 "$dir"/2*.log 2>/dev/null | sort)
  [ -n "$day" ] && printf '%s|%s' "$day" "$line"
  return 0
}
rec_key() {
  [ -n "$1" ] || { echo ""; return; }
  local d=${1%%|*} l=${1#*|}
  case "$d" in
    1) d=$(date -u +%s) ;;
    0) d=$(( $(date -u +%s) - 86400 )) ;;
    *) d=$(date -u -d "${d:0:4}-${d:4:2}-${d:6:2}" +%s 2>/dev/null || echo 0) ;;
  esac
  echo $(( d + $(tomsec "$(field "$l")") / 1000 ))
}

svc=$(systemctl is-active fx6v2-mt5.service 2>/dev/null)
[ "$svc" = "active" ] || add "service=$svc"

ps_ts=$(systemctl show fx6v2-mt5.service -p ExecMainStartTimestamp --value 2>/dev/null)
ps_time=$(date -u -d "$ps_ts" +%T 2>/dev/null)
ps_day=$(date -u -d "$ps_ts" +%Y%m%d 2>/dev/null)
ps_ms=0
if [ -n "$ps_time" ]; then
  hh=${ps_time%%:*}; rest=${ps_time#*:}; mm=${rest%%:*}; ss=${rest#*:}; ss=${ss%%.*}
  ps_ms=$(( 10#$hh * 3600000 + 10#$mm * 60000 + 10#$ss * 1000 ))
fi

tomsec() {
  local t="$1"
  [ -n "$t" ] || { echo 0; return; }
  local h=${t%%:*}; t=${t#*:}
  local m=${t%%:*}; t=${t#*:}
  local s=${t%%.*} ms=0
  case "$t" in *.*) ms=${t#*.} ;; esac
  echo $(( 10#$h * 3600000 + 10#$m * 60000 + 10#$s * 1000 + 10#$ms ))
}
field() { printf '%s' "$1" | grep -aoE '[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}'; }

build=$(cat "$MT5"/logs/2*.log 2>/dev/null | tr -d '\000' | grep -aoE "MetaTrader 5 x64 build [0-9]+" | tail -1 | grep -oE "[0-9]+$")
[ -n "$build" ] || build="unknown"
[ "$build" = "6320" ] || add "build=$build"

# EAs loaded for the running process. Init lines live in the log of the day the
# process started, so that is the only file worth reading for this check.
experts=0
PF="$MT5/MQL5/logs/$ps_day.log"
if [ -f "$PF" ]; then
  while IFS= read -r l; do
    [ -n "$l" ] || continue
    [ "$(tomsec "$(field "$l")")" -ge "$ps_ms" ] && experts=$((experts + 1))
  done < <(tr -d '\000' < "$PF" | grep -a "TSF: trade flags")
fi
[ "$experts" -ge 3 ] || add "experts=$experts"

# Two EA markers carry the switch state: the init line (terminal=0 on a cold
# start, before the boot guard flips it) and the transition the EA logs at the
# next bar. Taking only the init line misses a later "switch OFF" entirely, so
# the newest of the two is used.
ea=$(last_all "$MT5/MQL5/logs" "TSF: trade flags\|TSF: auto trading switch")
mk=$(last_all "$MT5/logs"      "automated trading is")
k_ea=$(rec_key "$ea")
k_mk=$(rec_key "$mk")
if [ -n "$k_ea" ] && { [ -z "$k_mk" ] || [ "$k_ea" -gt "$k_mk" ]; }; then
  case "$ea" in
    *"terminal=1"*|*"switch ON"*)  armed=on ;;
    *"terminal=0"*|*"switch OFF"*) armed=off ;;
    *)                             armed=unknown ;;
  esac
elif [ -n "$mk" ]; then
  case "$mk" in *"is enabled"*) armed=on ;; *"is disabled"*) armed=off ;; *) armed=unknown ;; esac
else
  armed=unknown
fi
[ "$armed" = "on" ] || add "autotrading=$armed"

# The broker writes "terminal synchronized" only on connect, not daily, so
# today+yesterday is often empty and the monitor raised a false alarm.
# Scan every journal in chronological order and take the newest line.
sync=$(for _jf in "$MT5"/logs/2*.log; do [ -f "$_jf" ] && tr -d '\000' < "$_jf"; done | grep -a "terminal synchronized" | tail -1)
pos=$(printf '%s' "$sync" | grep -oE "[0-9]+ positions" | head -1 | grep -oE "^[0-9]+")
ord=$(printf '%s' "$sync" | grep -oE "[0-9]+ orders" | head -1 | grep -oE "^[0-9]+")
[ -n "${pos:-}" ] || { pos="?"; add "positions=unknown"; }

ag_files=0
for s in EURUSD GBPUSD AUDUSD; do
  [ -f "$C/aquaguard_v1_state_$s.csv" ] && ag_files=$((ag_files + 1))
done
[ "$ag_files" -eq 3 ] || add "ag_state_files=$ag_files"

# Bar-loop liveness. Judged only while the market is open: from Friday 22:00 UTC
# to Sunday 22:00 UTC the state files are supposed to stand still.
dow=$(date -u +%u); hh=$(date -u +%H)
market=open
[ "$dow" = "6" ] && market=closed
[ "$dow" = "7" ] && [ "$((10#$hh))" -lt 22 ] && market=closed
[ "$dow" = "5" ] && [ "$((10#$hh))" -ge 22 ] && market=closed

bar_age=""
if [ "$ag_files" -gt 0 ]; then
  newest=0
  for s in EURUSD GBPUSD AUDUSD; do
    f="$C/aquaguard_v1_state_$s.csv"
    [ -f "$f" ] || continue
    m=$(date -u -r "$f" +%s 2>/dev/null) || continue
    [ "$m" -gt "$newest" ] && newest="$m"
  done
  [ "$newest" -gt 0 ] && bar_age=$(( $(date -u +%s) - newest ))
fi

if [ "$market" = "open" ]; then
  if [ -z "$bar_age" ]; then
    add "ea_liveness=unknown"
  elif [ "$bar_age" -gt $((STALE_MIN * 60)) ]; then
    add "ea_stalled=${bar_age}s"
  fi
fi

lu="/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/D0E8209F77C8CF37AD8BF550E51FF075/liveupdate"
if [ -d "$lu" ] && [ -n "$(ls -A "$lu" 2>/dev/null)" ]; then add "updater_staged"; fi

now=$(date -u +%FT%TZ)
echo "$now svc=$svc build=$build experts=$experts autotrading=$armed pos=$pos ord=${ord:-?} ag=$ag_files bar=${bar_age:-?}s market=$market ${problems}" >> "$LOG"

snapshot="svc=$svc build=$build experts=$experts autotrading=$armed pos=$pos ord=${ord:-?} ag=$ag_files bar=${bar_age:-?} market=$market problems=$problems"
prev=$(cat "$STATE" 2>/dev/null)

if [ -n "$problems" ]; then
  if [ "$snapshot" != "$prev" ]; then
    send "HEALTH $problems ($snapshot)"
    echo "$snapshot" > "$STATE"
  fi
else
  if [ -n "$prev" ]; then
    send "HEALTH recovered: build=$build autotrading=$armed experts=$experts bar=${bar_age:-?}s"
    : > "$STATE"
  fi
fi
exit 0
