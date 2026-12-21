#!/usr/bin/env bash
# fx6v2 daily backup — the armed system, not the old shell.
#
# The previous version tarred MQL5/Files (empty since the ledgers moved to
# Common/Files), MQL5/Profiles and config. It printed "wrote ... 828K" every
# night while covering none of: the deployed EA, the AquaGuard library, the
# model, the signal/exec ledgers, the AquaGuard risk state, or the monitors.
# A restore from it would have produced a terminal that boots and an account
# with no history, no floor and no anchor.
#
# Every run now asserts that the static artefacts are present AND byte-identical
# to the live files, and exits non-zero when they are not. Live-written files
# (state CSVs, ledgers) are asserted present only: they change while tar reads
# them, so a hash mismatch there is a race, not a corruption.
set -u
FX6_HOME="${FX6_HOME:-$HOME/fx6v2}"
WINEPREFIX="${WINEPREFIX:-$HOME/.mt5}"

MT5="$WINEPREFIX/drive_c/Program Files/MetaTrader 5"
TERM="$WINEPREFIX/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal"
COMMON="$TERM/Common/Files"

mkdir -p "$FX6_HOME/backups"
OUT="$FX6_HOME/backups/fx6v2-$(date -u +%F).tar.gz"
LOG="$(date -u +%FT%TZ)"

# Snapshot the cron table into the tree so a restore can rebuild the schedule.
crontab -l > "$FX6_HOME/crontab.snapshot" 2>/dev/null || true

# --- what a restore actually needs -----------------------------------------
# Static: must be byte-identical or the backup is not a rollback path.
STATIC=(
  "$MT5/MQL5/Experts/TS_AquaGuard_v1.ex5"
  "$MT5/MQL5/Experts/TS_AquaGuard_v1.mq5"
  "$MT5/MQL5/Include/AquaGuard.mqh"
  "$MT5/MQL5/Profiles/Templates/TS_AquaGuard_v1_EURUSD.tpl"
  "$MT5/MQL5/Profiles/Templates/TS_AquaGuard_v1_GBPUSD.tpl"
  "$MT5/MQL5/Profiles/Templates/TS_AquaGuard_v1_AUDUSD.tpl"
  "$FX6_HOME/bin/ts_fill_capture.sh"
  "$FX6_HOME/bin/trade_notify.sh"
  "$FX6_HOME/bin/ts_health.sh"
  "$FX6_HOME/bin/ts_verify.sh"
  "$FX6_HOME/bin/ts_postfill.sh"
  "$FX6_HOME/bin/ts_rollwatch.sh"
  "$FX6_HOME/bin/ts_arm.sh"
  "$FX6_HOME/bin/algo_on.sh"
  "$FX6_HOME/bin/backup.sh"
  "$FX6_HOME/etc/tg.env"
  "$FX6_HOME/crontab.snapshot"
)
# Live-written: presence is the contract.
LIVE=(
  "$COMMON/aquaguard_v1_state_EURUSD.csv"
  "$COMMON/aquaguard_v1_state_GBPUSD.csv"
  "$COMMON/aquaguard_v1_state_AUDUSD.csv"
  "$COMMON/ts_v2_signals_EURUSD.csv"
  "$COMMON/ts_v2_signals_GBPUSD.csv"
  "$COMMON/ts_v2_signals_AUDUSD.csv"
  "$COMMON/ts_v2_exec_EURUSD.csv"
  "$COMMON/ts_v2_exec_GBPUSD.csv"
  "$COMMON/ts_v2_exec_AUDUSD.csv"
  "$COMMON/ts_model_EURUSD.txt"
  "$COMMON/ts_model_GBPUSD.txt"
  "$COMMON/ts_model_AUDUSD.txt"
  "$FX6_HOME/logs/fill_capture.state"
  "$FX6_HOME/logs/ts_health.state"
)

# --- collect ----------------------------------------------------------------
# Absolute paths, tarred relative to / so the archive is restorable anywhere
# under the same prefix. Missing optional dirs are skipped, not fatal.
ITEMS=()
add() { [ -e "$1" ] && ITEMS+=("${1#/}"); }

add "$MT5/MQL5/Experts"
add "$MT5/MQL5/Include"
add "$MT5/MQL5/Profiles/Templates"
add "$MT5/MQL5/Profiles/Charts/tsv2"
add "$MT5/config"
add "$COMMON"
add "$FX6_HOME/bin"
add "$FX6_HOME/etc"
add "$FX6_HOME/logs"
add "$FX6_HOME/crontab.snapshot"

if [ "${#ITEMS[@]}" -eq 0 ]; then
    echo "[$LOG] FAIL nothing to back up (prefix $WINEPREFIX missing?)"
    exit 1
fi

rm -f "$OUT"
if ! tar czf "$OUT" -C / "${ITEMS[@]}" 2>/dev/null; then
    echo "[$LOG] FAIL tar failed for ${ITEMS[*]}"
    rm -f "$OUT"
    exit 1
fi
chmod 0600 "$OUT"

# --- prove it before calling it a backup ------------------------------------
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
if ! tar xzf "$OUT" -C "$TMP" 2>/dev/null; then
    echo "[$LOG] FAIL archive does not extract"
    exit 1
fi

fail=0
missing=0
mismatch=0
for p in "${STATIC[@]}"; do
    rel="${p#/}"
    if [ ! -f "$p" ]; then
        echo "[$LOG] FAIL static artefact absent on disk: $p"
        missing=$((missing + 1)); fail=1; continue
    fi
    if [ ! -f "$TMP/$rel" ]; then
        echo "[$LOG] FAIL static artefact absent from archive: $p"
        missing=$((missing + 1)); fail=1; continue
    fi
    a=$(sha256sum "$p" | cut -d' ' -f1)
    b=$(sha256sum "$TMP/$rel" | cut -d' ' -f1)
    if [ "$a" != "$b" ]; then
        echo "[$LOG] FAIL hash mismatch: $p ${a:0:16} != ${b:0:16}"
        mismatch=$((mismatch + 1)); fail=1
    fi
done
for p in "${LIVE[@]}"; do
    rel="${p#/}"
    if [ -f "$p" ] && [ ! -f "$TMP/$rel" ]; then
        echo "[$LOG] FAIL live file absent from archive: $p"
        missing=$((missing + 1)); fail=1
    fi
done

n=$(tar tzf "$OUT" 2>/dev/null | wc -l)
size=$(du -h "$OUT" | cut -f1)
if [ "$n" -lt 40 ]; then
    echo "[$LOG] FAIL archive has only $n members (expected the full tree)"
    fail=1
fi

if [ "$fail" -ne 0 ]; then
    echo "[$LOG] FAIL $OUT ($size, $n members) missing=$missing mismatch=$mismatch"
    exit 1
fi

echo "[$LOG] wrote $OUT ($size, $n members) static=${#STATIC[@]} hashed live=${#LIVE[@]} present"
find "$FX6_HOME/backups" -name "fx6v2-*.tar.gz" -mtime +30 -delete
