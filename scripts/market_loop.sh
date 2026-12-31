#!/usr/bin/env bash
# Runs the option-selling engine, the option-buy engine and the buy/sell alert engine every 15 minutes (2 min after each candle closes) until END (IST HH:MM).
# Used because GitHub's cron skips most scheduled runs. State is restored/saved to its branch around every scan;
# Telegram is sent only after the save. A failed iteration is reported and the loop continues.
set -uo pipefail
END="$1"                                  # e.g. 14:50
[ "${MARKET_LOOP_DRY:-0}" = "1" ] || { git config user.name "option-bot loop"; git config user.email "bot@users.noreply.github.com"; }   # not in the offline test

restore() {  # $1 branch  $2 subdir
  rm -rf "state/$2"; mkdir -p "state/$2"
  if git ls-remote --exit-code --heads origin "$1" > /dev/null 2>&1; then
    git fetch -q origin "$1" && git archive FETCH_HEAD "$2" | tar -x -C state || return 1
    test -f "state/$2/state.json" || return 1
    echo 0
  else
    echo 1
  fi
}

save() {     # $1 branch  $2 subdir  files...
  local br="$1" sub="$2"; shift 2
  for attempt in 1 2 3; do
    rm -rf /tmp/sv && git worktree prune
    if git ls-remote --exit-code --heads origin "$br" > /dev/null 2>&1; then
      git fetch -q origin "$br" && git worktree add -q /tmp/sv FETCH_HEAD
    else
      git worktree add -q --detach /tmp/sv && (cd /tmp/sv && git checkout -q --orphan "$br" && git rm -rqf --ignore-unmatch .)
    fi
    mkdir -p "/tmp/sv/$sub"
    for f in "$@"; do
      if [ -f "state/$sub/$f" ]; then cp "state/$sub/$f" "/tmp/sv/$sub/"; else rm -f "/tmp/sv/$sub/$f"; fi
    done
    (cd /tmp/sv && git add "$sub" && (git diff --cached --quiet || git commit -qm "$sub state $(date -u +%F_%H%M)") \
       && git push -q origin "HEAD:refs/heads/$br") && return 0
    sleep 5
  done
  return 1
}

options() {
  # ---- option-selling engine (runner.py auto, same as the Option Selling Bot workflow; state on main: state/*.json) ----
  # Runs in a fresh worktree of the latest main, so it always uses the newest code and state; the instrument list cache is shared.
  rm -rf /tmp/opt; git worktree prune
  if ! (git fetch -q origin main && git worktree add -q --detach /tmp/opt FETCH_HEAD); then echo "::error::option engine checkout failed"; return; fi
  mkdir -p .cache && ln -sfn "$PWD/.cache" /tmp/opt/.cache
  # 10-Nov: option engines parked (config.OPTIONS_PARKED) – the worktree above is still made (the alerts scan runs from it)
  (cd /tmp/opt && python -c "import config,sys; sys.exit(1 if getattr(config,'OPTIONS_PARKED',False) else 0)") 2>/dev/null \
    || { echo "option engine parked (config.OPTIONS_PARKED)"; return; }
  (cd /tmp/opt && ANGEL_DEADLINE=$(( $(date +%s) + 540 )) timeout 600 python runner.py auto); local rc=$?   # a hung API call can never block the loop
  (cd /tmp/opt && git add state/*.json 2>/dev/null
   if ! git diff --cached --quiet; then
     git commit -qm "state $(date -u +%F_%H%M)"
     for a in 1 2 3; do git pull -q --rebase origin main && git push -q origin HEAD:main && break; sleep 5; done
   fi)
  echo "option engine exit $rc"
}

save_shallow() {   # $1 branch  $2 subdir  file – add one file on top of the branch tip without fetching its history
  local br="$1" sub="$2" f="$3"
  for attempt in 1 2 3; do
    rm -rf /tmp/svs && git worktree prune
    if git ls-remote --exit-code --heads origin "$br" > /dev/null 2>&1; then
      git fetch -q --depth 1 origin "$br" && git worktree add -q /tmp/svs FETCH_HEAD
    else
      git worktree add -q --detach /tmp/svs && (cd /tmp/svs && git checkout -q --orphan "$br" && git rm -rqf --ignore-unmatch .)
    fi
    mkdir -p "/tmp/svs/$sub/$(TZ=Asia/Kolkata date +%Y-%m)" && cp "state/$sub/$f" "/tmp/svs/$sub/$(TZ=Asia/Kolkata date +%Y-%m)/"
    (cd /tmp/svs && git add "$sub" && (git diff --cached --quiet || git commit -qm "$sub $(date -u +%F_%H%M)") \
       && git push -q origin "HEAD:refs/heads/$br") && return 0
    sleep 5
  done
  return 1
}

obuy() {
  # ---- option-BUY alerts – OFF 4-Nov-2026 (config.OBUY_ENABLED); history stays on branch obuy-state ----
  python -c "import config,sys,datetime as d; t=(d.datetime.now(d.timezone.utc)+d.timedelta(hours=5,minutes=30)).strftime('%Y-%m-%d'); sys.exit(0 if getattr(config,'OBUY_ENABLED',True) or t in getattr(config,'OBUY_DAYS',()) else 1)" 2>/dev/null || { echo "option-buy engine off (config.OBUY_ENABLED / OBUY_DAYS)"; return; }
  if n=$(restore obuy-state obuy); then
    export OBUY_NEW_STATE=$n
    # run the latest code (fresh worktree made by options()), state stays in this job's state/obuy
    if [ -d /tmp/opt ]; then (cd /tmp/opt && OBUY_STATE_DIR="$OLDPWD/state/obuy" timeout 420 python -m obuy.run scan); else timeout 420 python -m obuy.run scan; fi; local rc=$?
    if [ -f state/obuy/state.json ] && save obuy-state obuy state.json; then SAVE_OK=success; else SAVE_OK=failure; fi
    SAVE_OK=$SAVE_OK OBUY_STATE_DIR="$PWD/state/obuy" python -m obuy.run flush
    echo "option-buy scan exit $rc, save $SAVE_OK"
  else
    echo "::error::option-buy state restore failed"
  fi
}

iteration() {
  # 29-Oct: futures calls run FIRST (they were last and found Angel already rate-limiting -> NIFTY / BANKNIFTY / MCX skipped).
  # The fresh worktree of the latest main is made here (it was made by options()).
  rm -rf /tmp/opt; git worktree prune
  (git fetch -q origin main && git worktree add -q --detach /tmp/opt FETCH_HEAD && mkdir -p .cache && ln -sfn "$PWD/.cache" /tmp/opt/.cache) \
    || { echo "::warning::fresh checkout failed - alerts run on this job's code"; rm -rf /tmp/opt; }
  # ---- buy/sell alerts ----
  if n=$(restore alerts-state alerts); then
    export ALERTS_NEW_STATE=$n
    # run the LATEST main code (fresh worktree made by options()), so fixes pushed during the day apply at the next scan
    # 4-Nov-2026 P0: time budget – after ANGEL_DEADLINE every API call is skipped, so the scan ends and saves its state
    # (before this, slow rate-limited scans were killed at 1200 s: no state saved, no alerts sent)
    export ANGEL_DEADLINE=$(( $(date +%s) + 1020 ))
    seq0=$(python3 -c "import json;print(json.load(open('$PWD/state/alerts/scan.json'))['seq'])" 2>/dev/null || echo 0)
    rm -f state/alerts/scan.json                 # written again only by a scan that finishes
    if [ -d /tmp/opt ]; then (cd /tmp/opt && ALERTS_STATE_DIR="$OLDPWD/state/alerts" OBUY_STATE_FILE="$OLDPWD/state/obuy/state.json" timeout 1200 python -m alerts.run scan); \
    else timeout 1200 python -m alerts.run scan; fi; rc=$?
    unset ANGEL_DEADLINE
    [ "$rc" = "124" ] && echo "::error::alerts scan killed by the 1200 s timeout – no state saved, no alerts sent this slot"   # the 15:30 stock scan (181 futures) can take ~10 min
    # 4-Nov-2026: save only state this scan produced (seq advanced); never re-push the restored old file as a "success"
    seq1=$(python3 -c "import json;print(json.load(open('$PWD/state/alerts/scan.json'))['seq'])" 2>/dev/null || echo none)
    outcome=$(python3 -c "import json;d=json.load(open('$PWD/state/alerts/scan.json'));print(d['status'],'-',d['note'])" 2>/dev/null || echo "FAILED - scan wrote no outcome (exit $rc)")
    if [ "$seq1" = "none" ] || [ "$rc" = "124" ] || [ "$seq1" -le "$seq0" ] 2>/dev/null; then
      SAVE_OK=failure; echo "::error::alerts outcome FAILED (exit $rc) – state NOT saved, last good state kept on alerts-state"
    elif [ -f state/alerts/state.json ] && save alerts-state alerts state.json scan.json; then
      SAVE_OK=success
      back=$(git fetch -q origin alerts-state && git show FETCH_HEAD:alerts/scan.json 2>/dev/null | python3 -c "import json,sys;print(json.load(sys.stdin)['seq'])" 2>/dev/null || echo "?")
      [ "$back" = "$seq1" ] || { echo "::warning::alerts state read-back seq $back != $seq1"; SAVE_OK=failure; }
    else
      SAVE_OK=failure
    fi
    echo "alerts outcome: $outcome · seq $seq1 · save $SAVE_OK"
    [ -n "${GITHUB_STEP_SUMMARY:-}" ] && echo "- $(TZ=Asia/Kolkata date +%H:%M) IST alerts: $outcome · save $SAVE_OK" >> "$GITHUB_STEP_SUMMARY"
    [ -f state/alerts/outbox.json ] && SAVE_OK=$SAVE_OK python -m alerts.run flush
    save alerts-state alerts state.json pending.json delivery.json || echo "::warning::could not save the undelivered-message queue"
    echo "alerts scan exit $rc, save $SAVE_OK"
  else
    echo "::error::alerts state restore failed"
  fi
  [ -f .cache/ws/feed.log ] && { echo "[ws] collector:"; tail -n 2 .cache/ws/feed.log; }
  options
  obuy   # intraday STOCK option buys (VWAP + RSI + OI); positional option buys come with the futures calls (alerts/)
}

# ---- trading-day window (IST). The loop only runs from 08:40 until 00:20 (NSE 09:15-15:30, MCX 09:00-23:30/23:55) on Mon-Fri
# sessions. A run started outside the window (a late backup / queued run) exits at once, so it never sits idle through the night
# and never blocks the next morning's start. ${MARKET_LOOP_NOW} (epoch seconds) is only used by the offline test.
NOW_S="${MARKET_LOOP_NOW:-$(date +%s)}"
ist() { TZ=Asia/Kolkata date -d "@$NOW_S" "$@"; }
h=$(ist +%-H); mi=$(ist +%-M); m=$((h * 60 + mi))
dow=$(TZ=Asia/Kolkata date -d "@$((NOW_S - 18000))" +%u)         # trading day this minute belongs to (00:00-00:20 = still the previous day's MCX session)
if [ "$dow" -ge 6 ]; then echo "weekend – no market session (IST $(ist '+%a %H:%M')) – nothing to do"; exit 0; fi
if [ "$m" -ge 20 ] && [ "$m" -lt 520 ]; then echo "outside the market day (IST $(ist +%H:%M); loop window 08:40-00:20) – nothing to do"; exit 0; fi
if [ "$m" -lt 20 ]; then                                          # after midnight: only the last job (END 00:20) may still run
  [ "$END" = "00:20" ] || { echo "after midnight – earlier job window is over – nothing to do"; exit 0; }
  end_s=$(TZ=Asia/Kolkata date -d "$(ist +%F) $END" +%s)
else
  end_s=$(TZ=Asia/Kolkata date -d "$(ist +%F) $END" +%s)
  [ "${END%%:*}" -lt 6 ] && end_s=$((end_s + 86400))              # 00:20 = after midnight
fi
# never run into GitHub's 6-hour job limit (358 min in the workflow): stop by 345 min after this job started
cap_s=$(( $(date +%s) + 345 * 60 ))
[ -z "${MARKET_LOOP_NOW:-}" ] && [ "$end_s" -gt "$cap_s" ] && end_s=$cap_s
if [ "${MARKET_LOOP_DRY:-0}" = "1" ]; then echo "would run until $(TZ=Asia/Kolkata date -d "@$end_s" '+%d-%b %H:%M') IST"; exit 0; fi
# ---- live 1-minute futures bars from the Angel WebSocket (29-Oct: the candle API rate-limits far below its published limit).
# The engines read today's candles from .cache/ws and call the candle API only for older history (once a day) and as a
# fallback. ANGEL_WS=0 switches this off. The collector is restarted if it exits and stopped when this job ends.
SX_ONLY=0; python -c "import sys; from alerts.sensex_watch import only_today; sys.exit(0 if only_today() else 1)" 2>/dev/null && SX_ONLY=1
[ "$SX_ONLY" = "1" ] && echo "SENSEX-only day (owner 23-Dec): every other scan, open-call tracking and the WebSocket collector are paused"
if [ "${ANGEL_WS:-1}" = "1" ] && [ "$SX_ONLY" = "0" ]; then
  mkdir -p .cache/ws
  # restarts are paced (20 s, and 5 min after 4 restarts within 30 min) so Angel never sees a burst of logins
  ( r=0; t0=$(date +%s); while true; do timeout 21600 python -m wsfeed; rc=$?
      now=$(date +%s); [ $((now - t0)) -gt 1800 ] && { r=0; t0=$now; }; r=$((r + 1))
      if [ "$r" -ge 4 ]; then echo "[ws] collector exited ($rc) - $r restarts in 30 min, pausing 5 min"; sleep 300; r=0; t0=$(date +%s)
      else echo "[ws] collector exited ($rc) - restart in 20 s"; sleep 20; fi
    done ) >> .cache/ws/feed.log 2>&1 &
  WS_LOOP=$!
  ws_end() {
    kill $WS_LOOP 2>/dev/null; pkill -f "python -m wsfeed" 2>/dev/null; sleep 2
    echo "[ws] collector log (last lines):"; tail -n 15 .cache/ws/feed.log 2>/dev/null
    # keep the day's bars (5-min, price / volume / OI incl. MCX OI that Angel has no history for) on the "ws-bars" branch
    f="ws_$(TZ=Asia/Kolkata date +%Y%m%d_%H%M).csv.gz"; mkdir -p state/wsbars
    # 1-minute bars as recorded (futures + options: price, volume, OI); shallow fetch so the growing branch is never cloned
    if n=$(python -c "import wsbars; print(wsbars.export('state/wsbars/$f', step='ONE_MINUTE'))") && [ "${n:-0}" -gt 0 ]; then
      save_shallow ws-bars wsbars "$f" && echo "[ws] saved $n one-minute bars to ws-bars/$f" || echo "::warning::ws bars not saved"
    fi
    # 11-Nov: best-5 depth snapshots (1 per token per minute, research only) -> "ws-depth" branch
    g="depth_$(TZ=Asia/Kolkata date +%Y%m%d_%H%M).csv.gz"; mkdir -p state/wsdepth
    if n=$(python -c "import wsdepth; print(wsdepth.export('state/wsdepth/$g', '.cache/ws'))") && [ "${n:-0}" -gt 0 ]; then
      save_shallow ws-depth wsdepth "$g" && echo "[ws] saved $n depth snapshots to ws-depth/$g" || echo "::warning::depth not saved"
      [ -f "state/wsdepth/${g%.csv.gz}_status.json" ] && echo "[ws] depth status $(cat "state/wsdepth/${g%.csv.gz}_status.json")"
    fi
  }
  trap ws_end EXIT
  echo "[ws] WebSocket collector started"
fi
# Index watcher (owner 23/24-Dec-2026): SENSEX, NIFTY, BANKNIFTY – info-only Telegram CE/PE/WAIT cards with tracked calls,
# every trading day 09:25-15:15 next to the other strategies. Full card every 10 min on that index's expiry day,
# otherwise only when something happens (new call, open-call status, side change) + once an hour. Same job -> shares this
# job's Angel session; one quote request per index per reading (candles optional), indices 1 min apart.
# 25-Dec-2026 (owner): no runs on exchange holidays – Angel's servers time out then and every scan sent a login error.
if [ "$(python -m alerts.holidays all 2>/dev/null)" = "closed" ]; then
  echo "NSE and MCX closed today (holiday) – market loop not started"; exit 0
fi
if [ "$(python -m alerts.holidays nse 2>/dev/null)" = "closed" ]; then
  echo "NSE/BSE holiday – index watcher off (MCX scans continue)"; INDEX_WATCH=0
fi
mkdir -p .cache                                                            # 24-Dec bug: log folder was missing
SX_PID=""
# level-break alerts, LOG-ONLY (owner 29-Dec-2026): NIFTY/BANKNIFTY/SENSEX every minute, records to levelbreak-state, no Telegram
if [ "${INDEX_WATCH:-1}" = "1" ]; then
  ( while [ "$(TZ=Asia/Kolkata date +%H%M)" -lt 1520 ]; do
      timeout 25200 python -m alerts.level_break; rc=$?; [ $rc -eq 0 ] && break
      echo "[levelbreak] stopped (rc $rc) – restart in 30 s"; sleep 30
    done ) >> .cache/level_break.log 2>&1 &
fi
# MCX level-break, LOG-ONLY (owner 31-Dec-2026): SILVER/GOLD/CRUDEOIL each minute, with-trend breaks only -> levelbreak-mcx-state
( while [ "$(TZ=Asia/Kolkata date +%H%M)" -lt 2320 ]; do
    LB_SET=MCX timeout 54000 python -m alerts.level_break; rc=$?; [ $rc -eq 0 ] && break
    echo "[levelbreak-mcx] stopped (rc $rc) – restart in 30 s"; sleep 30
  done ) >> .cache/level_break_mcx.log 2>&1 &
# stock-option expiry momentum scanner (owner 28-Dec-2026) – exits at once unless today is a monthly stock expiry
if [ "${INDEX_WATCH:-1}" = "1" ]; then
  ( while [ "$(TZ=Asia/Kolkata date +%H%M)" -lt 1515 ]; do
      timeout 25200 python -m alerts.stock_momo; rc=$?; [ $rc -eq 0 ] && break
      echo "[stkmomo] stopped (rc $rc) – restart in 30 s"; sleep 30
    done ) >> .cache/stock_momo.log 2>&1 &
fi
MCX_LIST="SILVER GOLD CRUDEOIL NATURALGAS COPPER ZINC"                     # MCX: also on NSE holidays (28-Dec-2026)
WATCH_LIST="$MCX_LIST"
# expiry-engine stocks for the day (one F&O symbol per line in alerts/expiry_watch.txt, prefixed by the date)
EXP_STOCKS=$(awk -v d="$(TZ=Asia/Kolkata date +%F)" '$1==d {print $2}' alerts/expiry_watch.txt 2>/dev/null | tr '\n' ' ')
[ "${INDEX_WATCH:-1}" = "1" ] && WATCH_LIST="SENSEX NIFTY BANKNIFTY $EXP_STOCKS $MCX_LIST"
if [ -n "$WATCH_LIST" ]; then
  off=40
  for ix in $WATCH_LIST; do
    endhm=1515; case " $MCX_LIST " in *" $ix "*) endhm=2300 ;; esac
    ( while [ "$(TZ=Asia/Kolkata date +%H%M)" -lt $endhm ]; do
        SX_INDEX=$ix SX_OFFSET_S=$off timeout 25200 python -m alerts.sensex_watch
        rc=$?; [ $rc -eq 0 ] && break                                       # finished for the day (or holiday / not a trading day)
        echo "[$ix] watcher stopped (rc $rc) – restart in 30 s"; sleep 30
      done ) >> .cache/index_watch_$ix.log 2>&1 &
    SX_PID="$SX_PID $!"
    off=$(( (off + 60) % 600 )); sleep 20                                # 9 watchers spread over the 10 minutes
  done
fi
while true; do
  now_s=$(TZ=Asia/Kolkata date +%s)
  [ "$now_s" -ge "$end_s" ] && { echo "reached $END IST – job done"; break; }
  echo "=== scan at $(TZ=Asia/Kolkata date '+%d-%b %H:%M:%S') IST ==="
  if [ "$SX_ONLY" = "1" ]; then echo "SENSEX-only day – other scans skipped"; tail -n 3 .cache/sensex_watch.log 2>/dev/null; else iteration; fi
  # sleep until the next slot: minute 02, 17, 32 or 47 IST
  m=$(TZ=Asia/Kolkata date +%-M); s=$(TZ=Asia/Kolkata date +%-S)
  next=$(( ( (m + 13) / 15 ) * 15 + 2 )); [ "$next" -le "$m" ] && next=$((next + 15))
  wait=$(( (next - m) * 60 - s )); [ "$wait" -lt 30 ] && wait=$((wait + 900))
  now_s=$(TZ=Asia/Kolkata date +%s)
  [ $((now_s + wait)) -ge "$end_s" ] && { echo "next slot is after $END IST – job done"; break; }
  echo "sleeping ${wait}s"; sleep "$wait"
done
