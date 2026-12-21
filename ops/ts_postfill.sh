#!/usr/bin/env bash
# ts_postfill.sh — cron every minute. Verifies every new ENTRY evidence file.
#
# ts_fill_capture.sh writes the evidence and pings Telegram. Nothing verifies
# it. This asserts the elements requirement 12 asks for are actually in the
# file, runs the full armed-state check, records the verdict next to the
# evidence, and pings the same channel with PASS or FAIL.
#
# Every unprocessed ENTRY file is handled, not just the newest: a burst of
# deals must not leave evidence unverified because the state only remembered
# one name.
#
# Read-only against the trading system: it never touches the EA, the charts or
# the account. It writes one verdict file per evidence file and one state line.
set -u
H="${TS_HOME:-$HOME/fx6v2}"
FILLS="$H/logs/fills"
STATE="$H/logs/postfill.state"
OUT="$H/logs/postfill"
ACCT="${TS_ACCOUNT:-}"
VERIFY="${TS_VERIFY:-$H/bin/ts_verify.sh}"

mkdir -p "$OUT" "$FILLS"

[ -f "$H/etc/tg.env" ] && . "$H/etc/tg.env"
send() {
    [ -n "${TG_BOT_TOKEN:-}" ] && [ -n "${TG_CHAT_ID:-}" ] && \
        curl -s -m 10 "https://api.telegram.org/bot${TG_BOT_TOKEN}/sendMessage" \
             -d chat_id="$TG_CHAT_ID" --data-urlencode text="fx6v2 postfill: $1" >/dev/null
    return 0
}

mapfile -t ALL < <(ls -1 "$FILLS"/*_ENTRY_*.txt 2>/dev/null | sort)
[ "${#ALL[@]}" -eq 0 ] && exit 0

LAST=$(cat "$STATE" 2>/dev/null || true)
start=0
if [ -n "${LAST:-}" ]; then
    for i in "${!ALL[@]}"; do
        [ "${ALL[$i]}" = "$LAST" ] && { start=$((i + 1)); break; }
    done
fi
[ "$start" -ge "${#ALL[@]}" ] && exit 0

overall=0

verify_one() {
    local NEW="$1" BASE SYM V pass fail OID vres VERDICT
    BASE=$(basename "$NEW")
    SYM=$(printf '%s' "$BASE" | sed -nE 's/.*_ENTRY_([A-Z]+)(_[0-9]+)?\.txt$/\1/p')
    V="$OUT/${BASE%.txt}.verify.txt"

    pass=0; fail=0
    chk() { # chk <label> <extended-regex>
        if grep -qaE -- "$2" "$NEW" 2>/dev/null; then
            printf '  PASS  %s\n' "$1"
            pass=$((pass + 1))
        else
            printf '  FAIL  %s\n' "$1"
            fail=$((fail + 1))
        fi
    }
    note() { # note <label> <extended-regex>  — corroboration, not scored
        if grep -qaE -- "$2" "$NEW" 2>/dev/null; then
            printf '  ..    %s\n' "$1"
        else
            printf '  ..    %s (absent; deal line already proves the fill)\n' "$1"
        fi
    }

    # The order id the deal was based on, used to pair the acknowledgement line.
    OID=$(grep -aoE "deal #[0-9]+ (buy|sell) [0-9.]+ [A-Z]+ at [0-9.]+ done \(based on order #[0-9]+\)" "$NEW" 2>/dev/null \
          | head -1 | sed -nE 's/.*order #([0-9]+)\)/\1/p')

    {
        echo "POST-FILL VERIFICATION"
        echo "utc:        $(date -u +%FT%TZ)"
        echo "evidence:   $NEW"
        echo "symbol:     ${SYM:-?}"
        echo "account:    $ACCT"
        echo
        echo "--- requirement 12 elements ---"
    } > "$V"

    chk  "broker acknowledgement header" "BROKER ACKNOWLEDGEMENT - entry fill" >> "$V"
    chk  "account tag on the evidence"   "account: +$ACCT"                    >> "$V"
    chk  "deal line"                     "deal #[0-9]+ (buy|sell) [0-9.]+ [A-Z]+ at" >> "$V"
    if [ -n "${OID:-}" ]; then
        chk "order #$OID acknowledged" "order #$OID .*done in [0-9.]+ ms" >> "$V"
    else
        printf '  FAIL  %s\n' "order acknowledgement (no '(based on order #N)' in the deal line)" >> "$V"
        fail=$((fail + 1))
    fi
    chk  "AG: filled gate line"          "AG: filled"                        >> "$V"
    chk  "signal row (prob/threshold)"   "threshold"                         >> "$V"
    note "position count after fill"     "terminal synchronized"             >> "$V"

    # The armed-state check, appended so one file answers the whole question.
    {
        echo
        echo "--- ts_verify ---"
    } >> "$V"
    if [ -x "$VERIFY" ]; then
        # Always check the real armed system, never the sandbox this script may
        # be running against, so a rehearsal cannot report a healthy verdict for
        # a fixture that is not deployed.
        env -u TS_HOME -u TS_MT5_ROOT -u TS_FILE_ROOT "$VERIFY" >> "$V" 2>&1
        vres=$(grep -a '^RESULT' "$V" | tail -1)
    else
        vres="RESULT: SKIPPED (no ts_verify.sh at $VERIFY)"
        echo "$vres" >> "$V"
    fi

    {
        echo
        if [ "$fail" -eq 0 ] && printf '%s' "${vres:-}" | grep -q 'PASS'; then
            echo "RESULT: PASS  ($pass elements present, armed state verified)"
        else
            echo "RESULT: FAIL  ($fail element(s) missing, $pass present, ${vres:-no verify})"
        fi
    } >> "$V"

    VERDICT=$(tail -1 "$V")
    echo "$NEW" > "$STATE"
    echo "$(date -u +%FT%TZ) $BASE $VERDICT" >> "$H/logs/postfill.log"
    send "$BASE ${SYM:-?} $VERDICT  $(basename "$V")"

    case "$VERDICT" in
        *"RESULT: PASS"*) ;;
        *) overall=1 ;;
    esac
}

for f in "${ALL[@]:$start}"; do
    verify_one "$f"
done

exit "$overall"
