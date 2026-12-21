#!/bin/bash
# ts_verify.sh - one command that re-checks the entire armed state.
#
# Read-only: never writes a ledger, never touches a chart, never sends an order.
# Prints one PASS/FAIL line per check and exits non-zero if any check fails, so
# it can be run by hand before a restart or by cron after a fill.
#
# The expected hashes are the deployed artefacts. A mismatch is not
# automatically wrong - it means something changed and the report is stale.
set -u

MT5="${TS_MT5_ROOT:-/root/.mt5/drive_c/Program Files/MetaTrader 5}"
C="${TS_FILE_ROOT:-/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files}"
H="${TS_HOME:-/root/fx6v2}"
ACCT="${TS_ACCOUNT:-}"

EXP_EX5=1d0b639476cc410b5773f7bcd77e169cbf3d13e7013e082d004950532dd3a54b
# The previous build stays acceptable inside a nightly archive for one
# cycle: the archive predates the deploy, and a rollback target is still
# a known-good binary. It is never acceptable as the live file.
EXP_EX5_PREV=117bba50dd22a172d07572d6c4a7fa51a14595e347cb559b4e9b8f1bd49737ac
EXP_MQH="28bea8a5f7f8414979867f020ace532ab41c9798c74f6ab9cd5fe7e640787b07"
EXP_CAP="a55202b771bdad1e49ea81e069be51f89da9dc90ed6b69f209cc7eec4d41c558"
EXP_ROLL="9c9a1e84c35b46340e0a456f66483a5ead3617536d500743c3f3232f95939f5d"
EXP_POST="2c56a04f432c9e817bc429578757b190615e76daa972bc0756501754f0f1b944"
EXP_BAK="e52068377a609f8bfc99777fa59d456ebecc62a072854b4a2c15f5e82f054f8b"
EXP_NOT="6300b2c33dd780c7dc7a596f02b5f8abe06c2db158df9165a26b32c47e6e5ad3"
# Effective gate after InpThresholdOverride; the model file still says 0.6783854775.
THRESHOLD="0.647100"

D=$(date -u +%Y%m%d)
Y=$(date -u -d yesterday +%Y%m%d)
JL="$MT5/logs/$D.log"; JY="$MT5/logs/$Y.log"
EL="$MT5/MQL5/logs/$D.log"; EY="$MT5/MQL5/logs/$Y.log"

fails=0
ok()   { printf "  PASS  %-28s %s\n" "$1" "$2"; }
bad()  { printf "  FAIL  %-28s %s\n" "$1" "$2"; fails=$((fails + 1)); }
note() { printf "  ..    %-28s %s\n" "$1" "$2"; }
jrn()  { cat "$JY" "$JL" 2>/dev/null | tr -d '\000'; }
elog() { cat "$EY" "$EL" 2>/dev/null | tr -d '\000'; }
# Build number, filling mode, EA init and the switch transition are written once
# per terminal start. A terminal that stays up longer than two days pushes them
# out of the today+yesterday window entirely, and the checks then report their
# own staleness as a system fault. Everything that is not inherently daily is
# read from the whole history; the numeric globs exclude metaeditor.log, and
# because the files are named by date the concatenation is chronological.
jrnall() { cat "$MT5"/logs/2*.log     2>/dev/null | tr -d '\000'; }
elall()  { cat "$MT5"/MQL5/logs/2*.log 2>/dev/null | tr -d '\000'; }

echo "=== ts_verify  $(date -u +%FT%TZ) ==="
echo

echo "-- artefacts --"
h=$(sha256sum "$MT5/MQL5/Experts/TS_AquaGuard_v1.ex5" 2>/dev/null | cut -d' ' -f1)
[ "$h" = "$EXP_EX5" ] && ok "expert binary" "${h:0:16}" || bad "expert binary" "${h:0:16} != ${EXP_EX5:0:16}"
h=$(sha256sum "$MT5/MQL5/Include/AquaGuard.mqh" 2>/dev/null | cut -d' ' -f1)
[ "$h" = "$EXP_MQH" ] && ok "aquaguard library" "${h:0:16}" || bad "aquaguard library" "${h:0:16} != ${EXP_MQH:0:16}"
h=$(sha256sum "$H/bin/ts_fill_capture.sh" 2>/dev/null | cut -d' ' -f1)
[ "$h" = "$EXP_CAP" ] && ok "fill capture v6" "${h:0:16}" || bad "fill capture v6" "${h:0:16} != ${EXP_CAP:0:16}"
h=$(sha256sum "$H/bin/backup.sh" 2>/dev/null | cut -d' ' -f1)
[ "$h" = "$EXP_BAK" ] && ok "nightly backup script" "${h:0:16}" || bad "nightly backup script" "${h:0:16} != ${EXP_BAK:0:16}"
h=$(sha256sum "$H/bin/ts_rollwatch.sh" 2>/dev/null | cut -d' ' -f1)
[ "$h" = "$EXP_ROLL" ] && ok "rollover change-detector" "${h:0:16}" || bad "rollover change-detector" "${h:0:16} != ${EXP_ROLL:0:16}"
h=$(sha256sum "$H/bin/ts_postfill.sh" 2>/dev/null | cut -d' ' -f1)
[ "$h" = "$EXP_POST" ] && ok "post-fill verifier" "${h:0:16}" || bad "post-fill verifier" "${h:0:16} != ${EXP_POST:0:16}"
h=$(sha256sum "$H/bin/trade_notify.sh" 2>/dev/null | cut -d' ' -f1)
[ "$h" = "$EXP_NOT" ] && ok "trade notify (account-scoped)" "${h:0:16}" || bad "trade notify (account-scoped)" "${h:0:16} != ${EXP_NOT:0:16}"
echo

# The nightly archive is the only rollback path that exists without a human.
# Assert it carries the deployed binary, not merely that a file exists.
BK=$(ls -1t "$H"/backups/fx6v2-*.tar.gz 2>/dev/null | head -1)
if [ -n "${BK:-}" ]; then
  bkh=$(tar xzf "$BK" -O "root/.mt5/drive_c/Program Files/MetaTrader 5/MQL5/Experts/TS_AquaGuard_v1.ex5" 2>/dev/null | sha256sum | cut -d' ' -f1)
  bkn=$(tar tzf "$BK" 2>/dev/null | wc -l)
  bka=$(( ( $(date -u +%s) - $(stat -c %Y "$BK") ) / 3600 ))
  if { [ "$bkh" = "$EXP_EX5" ] || [ "$bkh" = "$EXP_EX5_PREV" ]; } && [ "$bka" -le 26 ]; then
    ok "nightly backup" "$(basename "$BK") $bkn members, EA matches, ${bka}h old"
  elif [ "$bka" -gt 26 ]; then
    bad "nightly backup" "$(basename "$BK") is ${bka}h old - cron stopped running"
  else
    bad "nightly backup" "$(basename "$BK") EA ${bkh:0:16} is neither current nor previous"
  fi
else
  bad "nightly backup" "no archive in $H/backups"
fi

echo "-- process --"
svc=$(systemctl is-active fx6v2-mt5.service 2>/dev/null)
[ "$svc" = "active" ] && ok "service" "$svc" || bad "service" "$svc"
ps_ts=$(systemctl show fx6v2-mt5.service -p ExecMainStartTimestamp --value 2>/dev/null)
ps_day=$(date -u -d "$ps_ts" +%Y%m%d 2>/dev/null)
ps_time=$(date -u -d "$ps_ts" +%H:%M:%S 2>/dev/null)
# Count only the inits belonging to the running process. The log holds every
# start of the day, so a plain grep counts all of them (36 at one point).
experts=0
if [ -f "$MT5/MQL5/logs/$ps_day.log" ] && [ -n "$ps_time" ]; then
  experts=$(tr -d '\000' < "$MT5/MQL5/logs/$ps_day.log" \
            | awk -v t="$ps_time" '$0 ~ /TSF: trade flags/ && $3 >= t' | wc -l)
fi
[ "$experts" -eq 3 ] && ok "experts loaded" "3 since $ps_time" || bad "experts loaded" "${experts:-0} since ${ps_time:-?}"
build=$(jrnall | grep -aoE "MetaTrader 5 x64 build [0-9]+" | tail -1 | grep -oE "[0-9]+$")
[ "$build" = "6320" ] && ok "terminal build" "$build" || bad "terminal build" "${build:-unknown}"
echo

echo "-- execution path --"
filling=$(elall | grep -a "TSF: filling" | tail -3 | grep -c "modes=2 fok=0 ioc=1")
[ "$filling" -ge 3 ] && ok "filling mode (IOC)" "$filling/3 symbols" || bad "filling mode (IOC)" "$filling/3"
# The init line always reports terminal=0 on a cold start; the switch is then
# flipped by the boot guard and the EA logs the transition at the next M15 bar.
# So the newest evidence wins, whichever stream it came from.
ea_stream=$(elall)
init_pos=$(printf '%s\n' "$ea_stream" | grep -an "TSF: trade flags"        | tail -1 | cut -d: -f1)
sw_pos=$(printf '%s\n' "$ea_stream"   | grep -an "TSF: auto trading switch" | tail -1 | cut -d: -f1)
if [ -n "$sw_pos" ] && { [ -z "$init_pos" ] || [ "$sw_pos" -gt "$init_pos" ]; }; then
  sw=$(printf '%s\n' "$ea_stream" | sed -n "${sw_pos}p")
  case "$sw" in
    *"switch ON"*)  ok "algo trading switch (EA)" "logged ON at $(printf '%s' "$sw" | awk '{print $3}')" ;;
    *"switch OFF"*) bad "algo trading switch (EA)" "logged OFF" ;;
    *)              bad "algo trading switch (EA)" "$sw" ;;
  esac
else
  arm=$(printf '%s\n' "$ea_stream" | grep -a "TSF: trade flags" | tail -1)
  case "$arm" in
    *terminal=1*) ok "algo trading switch (EA)" "terminal=1 at init" ;;
    *)            bad "algo trading switch (EA)" "no transition logged, ${arm:-no line}" ;;
  esac
fi
mk=$(jrnall | grep -a "automated trading is" | tail -1)
case "$mk" in
  *enabled*)  ok "algo trading switch (journal)" "enabled" ;;
  *disabled*) bad "algo trading switch (journal)" "disabled" ;;
  *)          note "algo trading switch (journal)" "no line today" ;;
esac
sync=$(jrnall | grep -a "terminal synchronized" | tail -1)
pos=$(printf '%s' "$sync" | grep -oE "[0-9]+ positions" | grep -oE "^[0-9]+")
ord=$(printf '%s' "$sync" | grep -oE "[0-9]+ orders" | grep -oE "^[0-9]+")
if [ -n "${pos:-}" ]; then
  ok "positions / orders" "${pos} positions, ${ord:-?} orders"
else
  bad "positions / orders" "no sync line"
fi
echo

echo "-- risk state --"
# State files are CRLF; a bare cut leaves the \r on the value and every
# comparison against "0" silently fails.
agf=0; blocked=0
for s in EURUSD GBPUSD AUDUSD; do
  f="$C/aquaguard_v1_state_$s.csv"
  [ -f "$f" ] && agf=$((agf + 1))
  b=$(grep -a '^blocked=' "$f" 2>/dev/null | cut -d= -f2 | tr -d '\r')
  [ "$b" = "0" ] || blocked=$((blocked + 1))
done
[ "$agf" -eq 3 ] && ok "aquaguard state files" "$agf/3" || bad "aquaguard state files" "$agf/3"
[ "$blocked" -eq 0 ] && ok "blocked flags" "all clear" || bad "blocked flags" "$blocked symbol(s) blocked"
anchor=$(grep -a '^day_anchor=' "$C/aquaguard_v1_state_EURUSD.csv" 2>/dev/null | cut -d= -f2 | tr -d '\r')
adday=$(grep -a '^day_anchor_day=' "$C/aquaguard_v1_state_EURUSD.csv" 2>/dev/null | cut -d= -f2 | tr -d '\r')
note "day anchor" "${anchor:-?} @ ${adday:-?} ($(date -u -d "@${adday:-0}" +%F 2>/dev/null))"
agline=$(elall | grep -a "AG: equity" | tail -1)
note "equity / floors" "$(printf '%s' "$agline" | sed -E 's/.*AG: //')"
echo

echo "-- evidence streams --"
n=$(ls -1 "$H/logs/fills" 2>/dev/null | wc -l)
note "fill evidence files" "$n"
n=$(jrn | grep -ac "deal #")
note "journal deal lines today" "$n"
n=$(for f in "$C"/ts_v2_exec_*.csv; do echo -n "$(( $(wc -l < "$f") - 1 )) "; done)
note "exec ledger rows" "$n"
bad47=0
for f in "$C"/ts_v2_signals_*.csv; do
  [ -f "$f" ] || continue
  a=$(awk -F, 'NF!=47{c++} END{print c+0}' "$f")
  [ "$a" -eq 0 ] || bad47=$((bad47 + a))
done
[ "$bad47" -eq 0 ] && ok "signal ledger shape" "47 fields on every row" || bad "signal ledger shape" "$bad47 malformed row(s)"
last=$(for f in "$C"/ts_v2_signals_*.csv; do
         [ -f "$f" ] || continue
         awk -F, -v s="$(basename "$f" | sed -E 's/^ts_v2_signals_//; s/\.csv$//')" \
           'NR>1{l=$0} END{if(l!=""){n=split(l,a,","); printf "    %-7s %s prob=%s accepted=%s phase=%s\n", s, a[4], substr(a[13],1,8), a[15], a[40]}}' "$f"
       done)
[ -n "$last" ] && { echo "  ..    latest signal rows"; echo "$last"; }
echo

echo "-- monitors --"
cron=$(crontab -l 2>/dev/null | grep -cE "ts_fill_capture|trade_notify|ts_health")
[ "$cron" -ge 3 ] && ok "cron entries" "$cron" || bad "cron entries" "$cron"
p=$(pgrep -f ts_midnight_probe.sh | wc -l)
if [ "$p" -gt 0 ]; then note "midnight probe" "armed, waiting for 00:00 UTC"
elif [ -f "$H/logs/midnight_probe.log" ] && grep -q "PROBE COMPLETE" "$H/logs/midnight_probe.log"; then note "midnight probe" "completed, see midnight_probe.log"
else note "midnight probe" "not running"; fi
h=$(tail -1 "$H/logs/ts_health.log" 2>/dev/null)
note "health heartbeat" "$h"
echo

if [ "$fails" -eq 0 ]; then
  echo "RESULT: PASS  (0 failures)"
  exit 0
fi
echo "RESULT: FAIL  ($fails failure(s))"
exit 1