#!/usr/bin/env bash
# trade_notify.sh — cron every 1 min. Telegram on TRADE TAKEN (entry fills only).
# Creds: /root/fx6v2/etc/tg.env. No creds -> log-only.
# Entry detection: terminal journal 'deal #N <side> <vol> <sym> at <px> done'
# lines, paired by (symbol, volume, side): a deal that closes an open entry
# (opposite side, same sym+vol) is an EXIT -> no notification.
#
# ACCOUNT. The journal is shared across logins and still holds deals from a
# previous account (10013468270), so every line must carry this account's id.
# Without the filter a replay after a log rotation - which resets the byte
# offset to 0 and re-reads the whole file - would announce TRADE TAKEN for a
# deal this system never placed.
set -u
ACCT="${TS_ACCOUNT:-}"
FX6_HOME="${FX6_HOME:-$HOME/fx6v2}"
STATE="$FX6_HOME/logs/notify.state"
mkdir -p "$STATE" "$FX6_HOME/logs"

[ -f "$FX6_HOME/etc/tg.env" ] && . "$FX6_HOME/etc/tg.env"
send() {
    [ -n "${TG_BOT_TOKEN:-}" ] && [ -n "${TG_CHAT_ID:-}" ] && \
        curl -s -m 10 "https://api.telegram.org/bot${TG_BOT_TOKEN}/sendMessage" \
             -d chat_id="$TG_CHAT_ID" --data-urlencode text="fx6v2: $1" >/dev/null
    return 0
}

WINEPREFIX="${WINEPREFIX:-$HOME/.mt5}"
JLOG_DIR="$WINEPREFIX/drive_c/Program Files/MetaTrader 5/logs"
OPEN="$STATE/open.positions"     # lines: <symbol> <volume> <side>
touch "$OPEN"

is_entry() {  # is_entry <symbol> <volume> <side>  — returns 0 if this is an
              # entry (no matching opposite-side open), 1 if it closes one
    local sym="$1" vol="$2" side="$3" opp
    if [ "$side" = buy ]; then opp=sell; else opp=buy; fi
    # one open position of same symbol+volume+opposite side -> this is its exit
    if grep -qE "^$sym $vol $opp\$" "$OPEN" 2>/dev/null; then
        # remove one instance
        grep -vE "^$sym $vol $opp\$" "$OPEN" > "$OPEN.tmp" 2>/dev/null
        mv "$OPEN.tmp" "$OPEN"
        return 1
    fi
    echo "$sym $vol $side" >> "$OPEN"
    return 0
}

newest="$(ls -t "$JLOG_DIR"/*.log 2>/dev/null | head -1)"
[ -z "$newest" ] && exit 0
ino="$(stat -c %i "$newest")"; size="$(stat -c %s "$newest")"
read -r oino ooff < "$STATE/journal" 2>/dev/null || true
oino="${oino:-0}"; ooff="${ooff:-0}"
[ "$ino" != "$oino" ] && ooff=0
[ "$size" -le "$ooff" ] && { echo "$ino $size" > "$STATE/journal"; exit 0; }

slice="$(tail -c +"$((ooff + 1))" "$newest" 2>/dev/null | \
         iconv -f UTF-16LE -t UTF-8 2>/dev/null | tr -d '\0')"
slice="$(printf '%s\n' "$slice" | grep -aF "'$ACCT':")"
echo "$ino $size" > "$STATE/journal"
deals="$(printf '%s' "$slice" | \
         grep -aE "deal #[0-9]+ (buy|sell) [0-9.]+ [A-Z]+ at [0-9.]+ done" | tail -40)"
# pending placements: final broker ack 'order #N buy|sell limit R / Q SYM at px done'
# (cancel lines lack the requested/quoted volume pair and/or the trailing 'done')
orders="$(printf '%s' "$slice" | \
          grep -aE "order #[0-9]+ (buy|sell) limit [0-9.]+ / [0-9.]+ [A-Z]+ at [0-9.]+ done" | tail -20)"
[ -z "$deals" ] && [ -z "$orders" ] && exit 0

msg=""
while IFS= read -r line; do
    d="$(printf '%s' "$line" | sed -E 's/^[^\t]*\t[0-9]+\t//')"
    sym="$(printf '%s' "$line" | sed -nE 's/.*deal #[0-9]+ (buy|sell) [0-9.]+ ([A-Z]+) at.*/\2/p')"
    vol="$(printf '%s' "$line" | sed -nE 's/.*deal #[0-9]+ (buy|sell) ([0-9.]+) [A-Z]+ at.*/\2/p')"
    side="$(printf '%s' "$line" | sed -nE 's/.*deal #[0-9]+ (buy|sell) [0-9.]+ [A-Z]+ at.*/\1/p')"
    [ -z "$sym" ] && continue
    if is_entry "$sym" "$vol" "$side"; then
        msg="$msg TRADE TAKEN ON $sym$(printf '\n')"
    fi
done <<EOF2
$deals
EOF2
# pending placements — dedupe by order id (journal replay after restart/rotation)
SEEN="$STATE/orders.seen"
while IFS= read -r line; do
    oid="$(printf '%s' "$line" | sed -nE 's/.*order #([0-9]+) (buy|sell) limit.*/\1/p')"
    sym="$(printf '%s' "$line" | sed -nE 's/.*order #[0-9]+ (buy|sell) limit [0-9.]+ \/ [0-9.]+ ([A-Z]+) at.*/\2/p')"
    if [ -z "$oid" ] || [ -z "$sym" ]; then continue; fi
    if grep -qE "^$oid\$" "$SEEN" 2>/dev/null; then continue; fi
    echo "$oid" >> "$SEEN"
    [ "$(wc -l < "$SEEN" 2>/dev/null || echo 0)" -gt 1000 ] && tail -500 "$SEEN" > "$SEEN.tmp" && mv "$SEEN.tmp" "$SEEN"
    msg="$msg LIMIT ORDER PLACED ON $sym$(printf '\n')"
done <<EOF2
$orders
EOF2
[ -n "$msg" ] && send "$msg"
exit 0
