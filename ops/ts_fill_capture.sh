#!/bin/bash
# ts_fill_capture.sh - record the broker's acknowledgement the minute it lands.
#
# Three evidence streams appear at three different times and need three triggers:
#
#   FILL   journal "deal #N buy 0.25 EURUSD at 1.08500 done"   - at entry
#   CLOSE  exec ledger row                                      - at exit
#   AG     "AG: filled|refused|BLOCK"                           - at the gate
#
# The exec ledger is a CLOSED-TRADE record: it carries close_time, close_price,
# exit_reason and r_net, so it is only written when the position closes. Using
# it as the fill trigger means a trade that runs for six hours leaves the broker
# acknowledgement uncaptured for six hours, and the journal rotates daily in the
# meantime. The deal line is the only artefact that exists at the moment of the
# fill, so that is what FILL triggers on.
#
# Deal ids are monotonic per account, so a high-water mark on the id survives
# log rotation, a terminal restart and the UTC midnight file change - none of
# which a row count or a byte offset survives cleanly.
#
# ENTRY vs EXIT. Entry and exit deals have the same text shape:
#
#   deal #38196967 buy  0.41 EURUSD at 1.08712 done (based on order #43569011)
#   deal #38200958 sell 0.41 EURUSD at 1.08589 done (based on order #43573224)
#
# The first is an entry, the second is that position hitting its stop. A deal-id
# trigger alone therefore fires twice per trade and writes a second "entry fill"
# evidence file describing an exit. The discriminator is the client order line,
# which only a submitted order produces:
#
#   order #43569011 buy 0.41 / 0.41 EURUSD at 1.08712 done in 389.165 ms
#
# Server-side SL/TP executions print the deal and nothing else. So: deal whose
# "based on order #M" has a matching "order #M ... done in X ms" = ENTRY,
# otherwise EXIT. Verified against real journal lines from this account.
#
# ACCOUNT. The journal is shared across logins and still holds deals from a
# previous account (10013468270), so every line must carry this account's id.
#
# Read-only against the terminal: it never writes a ledger, never touches a chart.
set -u

C="${TS_CAPTURE_ROOT:-/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files}"
MT5="${TS_MT5_ROOT:-/root/.mt5/drive_c/Program Files/MetaTrader 5}"
H="${TS_HOME:-/root/fx6v2}"
ACCT="${TS_ACCOUNT:-}"
STATE="$H/logs/fill_capture.state"
OUT="$H/logs/fills"
LOG="$H/logs/fill_capture.log"
LOCK="${TS_LOCK:-/tmp/ts_fill_capture.lock}"

TODAY=$(date -u +%Y%m%d)
YDAY=$(date -u -d yesterday +%Y%m%d)
JN="$MT5/logs/$TODAY.log";  JY="$MT5/logs/$YDAY.log"
EL="$MT5/MQL5/logs/$TODAY.log"; EY="$MT5/MQL5/logs/$YDAY.log"
AGKEY="ag_events_$TODAY"

mkdir -p "$OUT" "$H/logs"
[ -f "$STATE" ] || : > "$STATE"
[ -f "$H/etc/tg.env" ] && . "$H/etc/tg.env"

exec 9>"$LOCK"
flock -n 9 || exit 0

send() {
  [ "${TS_NO_SEND:-0}" = "1" ] && return 0
  [ -n "${TG_BOT_TOKEN:-}" ] && [ -n "${TG_CHAT_ID:-}" ] && \
    curl -s -m 10 "https://api.telegram.org/bot${TG_BOT_TOKEN}/sendMessage" \
      -d chat_id="$TG_CHAT_ID" --data-urlencode text="TS $1" >/dev/null 2>&1
  return 0
}
say() { echo "[$(date -u +%FT%TZ)] $*" >> "$LOG"; }
get() { grep -E "^$1=" "$STATE" 2>/dev/null | tail -1 | cut -d= -f2; }
setv() {
  local k="$1" v="$2" t
  t=$(mktemp)
  grep -vE "^$k=" "$STATE" 2>/dev/null > "$t" || true
  echo "$k=$v" >> "$t"
  mv "$t" "$STATE"
}
rows() { if [ -f "$1" ]; then echo $(( $(wc -l < "$1") - 1 )); else echo 0; fi; }
agcount() { if [ -f "$EL" ]; then tr -d '\000' < "$EL" | grep -acE "AG: (filled|refused|BLOCK)"; else echo 0; fi; }
jrn() { cat "$JY" "$JN" 2>/dev/null | tr -d '\000'; }

# Every deal this account has executed, oldest file first, capped so a long
# history cannot turn this into a slow scan. Symbols may carry digits or a
# suffix (US30, EURUSD.pro), so the symbol class is not letters-only.
deals_raw() {
  jrn | grep -aF "'$ACCT':" \
       | grep -aE "deal #[0-9]+ (buy|sell) [0-9.]+ [A-Za-z0-9._#-]+ at [0-9.]+ done" | tail -200
}
deal_ids() { deals_raw | sed -nE 's/.*deal #([0-9]+) .*/\1/p'; }

# ENTRY if the deal's originating order also printed a client-order line.
classify() {
  local dline="$1" oid
  oid=$(printf '%s' "$dline" | sed -nE 's/.*\(based on order #([0-9]+)\).*/\1/p')
  [ -n "$oid" ] || { echo "UNKNOWN"; return; }
  if jrn | grep -aqE "order #$oid .*done in [0-9.]+ ms"; then
    echo "ENTRY"
  else
    echo "EXIT"
  fi
}

sig_row() {  # sig_row <SYM> - latest gate decision for that symbol, header-labelled
  local f="$C/ts_v2_signals_$1.csv"
  [ -f "$f" ] || { echo "  (no signal ledger)"; return; }
  # A header-only ledger must not print its own column names as values: the
  # END block reads $i from the last record, and on a fresh install that
  # record is the header.
  awk -F, 'NR==1{for(i=1;i<=NF;i++) h[i]=$i; next}
           {for(i=1;i<=NF;i++) v[i]=$i; got=1}
           END{ if(!got){ print "  (no signal rows yet)"; exit }
                for(i=1;i<=NF;i++)
                  if(h[i] ~ /signal_time|direction|entry_price|sl_price|tp_price|risk_pips|prob|threshold|accepted|reject_reason|stop_pips|stops_level_pts|spread_pips|phase/)
                    printf "  %-16s %s\n", h[i], v[i] }' "$f"
}

#--------------------------------------------------------------- baseline
if [ ! -s "$STATE" ]; then
  for f in "$C"/ts_v2_signals_*.csv; do
    [ -f "$f" ] || continue
    setv "signals_$(basename "$f" | sed -E 's/^ts_v2_signals_//; s/\.csv$//')" "$(rows "$f")"
  done
  for f in "$C"/ts_v2_exec_*.csv; do
    [ -f "$f" ] || continue
    setv "exec_$(basename "$f" | sed -E 's/^ts_v2_exec_//; s/\.csv$//')" "$(rows "$f")"
  done
  setv "$AGKEY" "$(agcount)"
  setv deals_last_id "$(deal_ids | sort -n | tail -1)"
  say "baseline seeded (signal/exec/ag counts + deal high-water mark adopted, no alerts)"
  exit 0
fi

#--------------------------------------------------------------- FILL / EXIT
last=$(get deals_last_id); last=${last:-0}
maxid=$(deal_ids | sort -n | tail -1); maxid=${maxid:-0}

if [ "$maxid" -gt "$last" ]; then
  deals_raw | awk -v last="$last" '
    { if (match($0, /deal #[0-9]+/)) {
        id = substr($0, RSTART+6, RLENGTH-6) + 0
        if (id > last) print
      } }' > /tmp/ts_newdeals.$$
  while IFS= read -r dline; do
    [ -n "$dline" ] || continue
    sym=$(printf '%s' "$dline" | sed -nE 's/.*deal #[0-9]+ (buy|sell) [0-9.]+ ([A-Za-z0-9._#-]+) at.*/\2/p')
    [ -n "$sym" ] || sym="UNKNOWN"
    kind=$(classify "$dline")
    ts=$(date -u +%Y%m%dT%H%M%SZ)
    # The deal id is in the filename, not just the timestamp: two deals of the
    # same kind on the same symbol inside one cron minute would otherwise
    # share a name and the second would overwrite the first, silently.
    did=$(printf '%s' "$dline" | sed -nE 's/.*deal #([0-9]+) .*/\1/p')
    ev="$OUT/${ts}_${kind}_${sym}_${did}.txt"
    {
      if [ "$kind" = "ENTRY" ]; then
        echo "BROKER ACKNOWLEDGEMENT - entry fill"
      elif [ "$kind" = "EXIT" ]; then
        echo "BROKER ACKNOWLEDGEMENT - exit (server-side SL/TP execution)"
      else
        echo "BROKER ACKNOWLEDGEMENT - deal (entry/exit undetermined)"
      fi
      echo "utc:        $(date -u +%FT%TZ)"
      echo "account:    $ACCT"
      echo "symbol:     $sym"
      echo "classified: $kind  (ENTRY = the originating order printed 'done in X ms')"
      echo
      echo "--- terminal journal: the deal ---"
      echo "$dline"
      echo
      echo "--- terminal journal: order and deal context ---"
      jrn | grep -aF "'$ACCT':" | grep -aE "deal #|order #" | tail -8
      echo
      echo "--- EA log: gate decision ---"
      cat "$EY" "$EL" 2>/dev/null | tr -d '\000' \
        | grep -aE "AG: |TSF: " | tail -12
      echo
      echo "--- signal row that produced it ---"
      sig_row "$sym"
      echo
      echo "--- exec ledger now (closed-trade record; empty until the position closes) ---"
      f="$C/ts_v2_exec_$sym.csv"
      if [ -f "$f" ]; then head -1 "$f"; tail -n +2 "$f"; else echo "  (no ledger yet)"; fi
      echo
      echo "--- positions after the fill ---"
      jrn | grep -a "terminal synchronized" | tail -1
    } > "$ev"
    say "$kind $sym deal=$did evidence=$ev"
    send "$kind $sym $(printf '%s' "$dline" | sed -E 's/^.*deal/deal/') evidence $ev"
  done < /tmp/ts_newdeals.$$
  rm -f /tmp/ts_newdeals.$$
  setv deals_last_id "$maxid"
fi

#--------------------------------------------------------------- CLOSE
for f in "$C"/ts_v2_exec_*.csv; do
  [ -f "$f" ] || continue
  sym=$(basename "$f" | sed -E 's/^ts_v2_exec_//; s/\.csv$//')
  n=$(rows "$f"); key="exec_$sym"; prev=$(get "$key"); prev=${prev:-0}
  [ "$n" -gt "$prev" ] || continue
  delta=$((n - prev))
  ts=$(date -u +%Y%m%dT%H%M%SZ)
  ev="$OUT/${ts}_CLOSE_$sym.txt"
  {
    echo "CLOSED TRADE - outcome record"
    echo "utc:       $(date -u +%FT%TZ)"
    echo "symbol:    $sym"
    echo "new rows:  $delta"
    echo
    echo "--- exec ledger: header + new rows ---"
    head -1 "$f"
    tail -n "$delta" "$f"
    echo
    echo "--- terminal journal: closing deals ---"
    jrn | grep -aE "deal #|order #" | tail -8
  } > "$ev"
  say "CLOSE $sym rows+$delta evidence=$ev"
  send "CLOSE $sym rows+$delta evidence $ev"
  setv "$key" "$n"
done

#--------------------------------------------------------------- gate rows
for f in "$C"/ts_v2_signals_*.csv; do
  [ -f "$f" ] || continue
  sym=$(basename "$f" | sed -E 's/^ts_v2_signals_//; s/\.csv$//')
  n=$(rows "$f"); key="signals_$sym"; prev=$(get "$key"); prev=${prev:-0}
  [ "$n" -gt "$prev" ] || continue
  delta=$((n - prev))
  line=$(tail -n "$delta" "$f" | awk -F, '{printf "%s prob=%.6f thr=%.6f accepted=%s reason=%s phase=%s", $4, $13, $14, $15, ($16==""?"-":$16), $40}')
  say "GATE $sym signals+$delta :: $line"
  send "GATE $sym $line"
  setv "$key" "$n"
done

#--------------------------------------------------------------- AG events
agen=$(agcount); agprev=$(get "$AGKEY"); agprev=${agprev:-0}
if [ "$agen" -gt "$agprev" ]; then
  new=$(tr -d '\000' < "$EL" | grep -aE "AG: (filled|refused|BLOCK)" | tail -n $((agen - agprev)) | tr -d '\r')
  ev="$OUT/$(date -u +%Y%m%dT%H%M%SZ)_AG_EVENT.txt"
  {
    echo "AquaGuard gate events"
    echo "utc: $(date -u +%FT%TZ)"
    echo
    echo "$new"
  } > "$ev"
  say "AG EVENT +$((agen - agprev)) evidence=$ev"
  send "AG EVENT $(printf '%s' "$new" | head -3 | tr '\n' ' ')"
  setv "$AGKEY" "$agen"
fi

exit 0
