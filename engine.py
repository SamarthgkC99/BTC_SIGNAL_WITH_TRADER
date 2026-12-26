import math
import re
"""Demo (paper) trading engine. Simulation only: no orders, no accounts, no credentials.

Rules
  * Only the historical study's trading window is traded: Tue/Wed/Thu 19:00-23:00 IST,
    judged by the signal candle's close time. Signals outside it are logged and skipped.
  * The side comes from the level's origin direction, exactly as the Historical event study
    shows it: a Bullish-origin level -> BUY, a Bearish-origin level -> SELL. A signal only exists
    when a defined pattern fires (a strong close through the level, or a rejection off it): the
    pattern decides WHEN the trade happens and never the side, and a bare level touch is not a
    signal at all. So a bearish-origin level can never produce a BUY. Nothing lifts this: no
    setting and not the Force button.
  * Today's levels only. The trader enters only on a level that was MADE on the current IST day
    (the level's own candle), so a level from an earlier day never trades however fresh its signal
    looks, and a restart, a catch-up or a carry-in cannot carry yesterday's level into today (once per
    signal event, so a restart cannot trade the same one twice). A level that already gave a trade
    that is now closed is finished: the trader waits for a signal from another new level. While a
    position is still open the single position is kept, and an opposite signal flips it.
  * Two automatic window trades per IST day. Entries the worker places are capped at two per IST
    date (flips included). The Force button is the unlimited test lane: it is not counted and
    never capped.
  * One position at a time. A new signal in the other direction flips the position at that
    signal's price, win or lose (exit reason REVERSED), and opens the other side.
  * Entry at the signal candle's close (or at the live price for a startup catch-up and
    the Force button). Fixed notional per trade (lot_usd). The stop-loss is the previous structure:
    the lowest low of the last `swing_lookback` candles up to and including the entry candle for a
    BUY, and the highest high of those candles for a SELL. At 1:1 the 75% part is closed, the stop
    of the rest moves to the entry (fee-safe), and the rest runs to the final target `tp_rr`
    (default 1.5R). A trade ends at that stop (STOP), a final target (TARGET), the opposite signal
    (REVERSED), the 23:00 IST close (WINDOW_END), the end of a Force trading hours session
    (FORCE_END), a manual Stop (STOPPED), or the optional max_hold_bars time exit. No moving
    average is used for exits.
  * Every window trade is closed at 23:00 IST, profit or loss, if still open.
  * The Force button is a manual test entry: your click is the consent for the trading hours
    only, so it may trade outside the window (and such a trade has no 23:00 close). Every other
    rule still applies: lane RUNNING, origin direction, level-invalidated, data currency and the
    one-position-at-a-time rule. It is not counted in the two-per-day window cap.
  * Force trading hours (Live P&L tab). Start a session and the clock stops mattering: while it
    runs, today's signals are taken automatically, exactly as if the window were open, with no
    limit on how many. When the session ends, any position it opened is closed at the market
    (reason FORCE_END). Only the hours change: today's levels, a defined pattern, the origin side,
    one position at a time and the exit rules all stay exactly as they are, and the window lane
    must be RUNNING. Inside the real Tue-Thu window the normal rules win (cap and 23:00 close).
  * The window lane is RUNNING / PAUSED / STOPPED. PAUSED = no new entries, open trades
    keep running. STOPPED = no new entries and open trades are closed at the latest price.
Candles are processed in order, so a late or restarted worker never double-trades.
"""
import os
import traceback
import uuid

import numpy as np
import pandas as pd

import providers
import signals
from signals import INTERVAL_MIN, SIDE_LABEL, in_trade_window

DEFAULT_SETTINGS = dict(
    initial_balance=5000.0, lot_usd=20.0, size_lots=1, fee_pct=0.0, usd_inr=0.0,
    window_lane="RUNNING", test_lane="STOPPED", sleep_outside_window=False,   # test_lane: legacy TEST trades only
    max_hold_bars=0,
    allow_usd_fallback=False, allowed_origins="Both",
    skip_invalidated_events=False,
    provider="Auto (fallback chain)", provider_fallback=True,
    interval="5m", bars=500, atr_period=14, impulse_atr=1.2, wick_body_ratio=1.5,
    close_edge_pct=70, min_spacing_atr=1.0, forward_bars=6, cooldown_bars=6, confirm_closes=3,
    rules_mode="Improved (fixes)",
    max_window_trades=4,              # automatic window entries per IST day; 0 = unlimited; Force/test is unlimited
    tp_rr=1.5,                        # final target distance = this multiple of the stop distance (1.5 = 1.5R)
    partial_tp_pct=75.0,              # % of the lot closed at the 1:1 target; 0 = off, the rest runs to tp_rr
    min_profit_after_fees_inr=0.0,    # after the 1:1 part, move the stop so the whole trade nets at least this (₹) after fees
    swing_lookback=10,                # previous structure for the stop: candles back from the entry candle (lowest low / highest high)
    trail_after_1r=True,              # True: after 1:1, trail the stop on the last `trail_candles` closed candles (forward only)
    trail_candles=2,                  # candles used by the trailing stop (lowest low / highest high of the last N closed candles)
    trail_keep_target=True,           # True: the final target stays active with trailing; False: exit by trail, flip or 23:00
    trend_filter_1h=True,             # True: 1h 20-EMA trend filter; above = BUY only, below = SELL only, against-trend signals skipped
    skip_thursday=True,               # trade only Tuesday and Wednesday (no new entries on Thursday)
    carry_in_signal=False,            # use that day's newest signal from before 19:00 at the window's first cycle
    entry_at_level=False,             # OFF: enter at the signal candle (the strong close / rejection). True = enter at the level candle itself
    force_hours_enabled=True,         # the Force trading hours buttons (Live P&L tab)
    force_session_start=None,         # ISO UTC: when the running Force trading hours session started
        force_session_end=None,                 # ISO UTC: when it ends, its open trades are closed at the market
    force_session_demo_only=False,          # True: this session sends orders to Delta Demo only (never LIVE)
    notify_topic="",                        # ntfy.sh topic: one phone message per trade open and close
    notify_telegram_token="",               # Telegram bot token (used instead of ntfy when both are set)
    notify_telegram_chat="",                # Telegram chat ID that receives the messages
    delta_api_key="",                       # Delta Exchange India API key (demo or live); saved settings only
    delta_api_secret="",                    # Delta Exchange India API secret; never shown on the page
    delta_env="demo",                       # "demo" (fake money) or "live" (real money)
    delta_enabled=False,                    # master switch: send real orders to Delta for new trades
    delta_enabled_at=None,                  # ISO UTC time the switch was turned on: older trades are not sent
    delta_entry_mode="market",              # "market" (taker entry) or "limit" (post-only limit entry, maker fee)
)


def merge_settings(saved):
    saved = dict(saved or {})
    saved.pop("test_mode", None)                      # old on/off switch, replaced by the window lane
    saved.pop("tp_pct", None)                         # SL/TP exits were removed: hold until the flip or 23:00 IST
    saved.pop("sl_pct", None)
    saved.pop("allow_counter_origin", None)            # counter-origin trades are no longer possible
    saved.pop("max_signal_age_bars", None)             # the signal-freshness rule was removed
    saved.pop("min_level_gap_pct", None)               # the gap filter was removed (v33)
    saved.pop("max_level_gap_pct", None)
    saved["test_lane"] = "STOPPED"                    # outside-window trading no longer exists
    if saved and not saved.get("pnl_fix_v1"):           # saved settings from before this change:
        saved["carry_in_signal"] = False                # no old carry-in at 19:00
        saved["skip_thursday"] = True                   # Tue-Wed only
        saved["tp_rr"] = 1.5                            # the rest runs to 1.5R
        saved["partial_tp_pct"] = 75.0                  # close 75% at 1:1
    saved["pnl_fix_v1"] = True                          # one time only; a later save keeps what you pick
    if saved and "rules_mode" not in saved:        # settings saved before the rules switch existed:
        saved.pop("cooldown_bars", None)           # use the current defaults for the cooldown/confirm settings
        saved.pop("confirm_closes", None)
    return {**DEFAULT_SETTINGS, **saved}


def new_state(settings):
    return {
        "initial_balance": float(settings["initial_balance"]), "trades": [], "signals": [],
        "next_id": 1, "last_candle_time": None, "last_run_utc": None, "last_source": None,
        "last_quote": None, "last_price": None, "last_error": None,
        "last_signal": None, "notify_last_signal_key": None,
    }


def _pnl(t, exit_price):
    gross = t["qty"] * (exit_price - t["entry_price"]) * t["side_num"]
    fee = (t["lot_usd"] + t["qty"] * exit_price) * t["fee_pct"] / 100.0
    return gross, fee, gross - fee


def _fee_safe_price(qty, entry, side, fee_pct, target_net=0.0, booked_net=0.0):
    """Exit price of the open qty that makes booked_net + this exit's net equal target_net after fees.

    Rounded in the user's favour (up for a BUY, down for a SELL) so fees are fully covered.
    """
    qty = float(qty or 0.0)
    entry = float(entry or 0.0)
    f = max(0.0, float(fee_pct or 0.0)) / 100.0
    if qty <= 0 or entry <= 0 or f >= 1.0 or not side:
        return None
    need = float(target_net or 0.0) - float(booked_net or 0.0)
    if side > 0:
        x = (need / qty + entry * (1.0 + f)) / (1.0 - f)
        return math.ceil(round(x * 100.0, 6)) / 100.0
    x = (entry * (1.0 - f) - need / qty) / (1.0 + f)
    return math.floor(round(x * 100.0, 6)) / 100.0


def lane_of(trade):
    return "window" if trade.get("mode") == "WINDOW" else "test"


def close_trade(t, price, reason, exit_time_iso, bars_held=None, seen=None):
    """Book a trade's exit. `seen` = candles from entry to exit (for the excursion columns)."""
    gross, fee, net = _pnl(t, price)
    # The part closed earlier at the 1:1 target is part of the trade's final result.
    pg = float(t.get("partial_gross_usd") or 0.0)
    pf = float(t.get("partial_fee_usd") or 0.0)
    pn = float(t.get("partial_pnl_usd") or 0.0)
    gross, fee, net = gross + pg, fee + pf, net + pn
    t.update(status="CLOSED", exit_reason=reason, exit_price=float(price), exit_time=exit_time_iso,
             bars_held=bars_held, gross_pnl_usd=gross, fee_usd=fee, pnl_usd=net)
    if t.get("risk_usd"):
        t["r_multiple"] = round(net / float(t["risk_usd"]), 3)   # +1 = the target, -1 = the stop
    if seen is not None and len(seen):
        t["future_high_excursion_pct"] = (float(seen["high"].max()) / t["entry_price"] - 1) * 100
        t["future_low_excursion_pct"] = (float(seen["low"].min()) / t["entry_price"] - 1) * 100


def close_force_trades(state, price, exit_time_iso, reason="FORCE_END", opened_before=None):
    """Close Force trading hours positions at the market once their session is over.

    `opened_before` spares a trade the page placed while this cycle was already reading the
    older settings: it was opened after the cycle started, so the session it belongs to is not
    the one the cycle saw.
    """
    n = 0
    for t in state.get("trades", []):
        if t["status"] != "OPEN" or t.get("trigger") != "force-hours":
            continue
        if (opened_before is not None and t.get("entry_time")
                and pd.Timestamp(t["entry_time"]) >= pd.Timestamp(opened_before)):
            continue
        close_trade(t, price, reason, exit_time_iso)
        n += 1
    return n


def close_lane_trades(state, lane, price, exit_time_iso, reason="STOPPED"):
    """Close every open trade of a lane at `price`. Returns how many were closed."""
    n = 0
    for t in state["trades"]:
        if t["status"] == "OPEN" and lane_of(t) == lane:
            close_trade(t, price, reason, exit_time_iso)
            n += 1
    return n


def _book_partial(t, price, exit_time_iso):
    """Close `partial_tp_pct` of the lot at the 1:1 target and move the stop to the entry price.

    The booked profit is kept on the trade (partial_* fields) and added to its final result when
    the rest closes. `qty` and `lot_usd` become the remaining part.
    """
    frac = max(0.0, min(100.0, float(t.get("partial_tp_pct") or 0.0))) / 100.0
    qty = float(t.get("qty") or 0.0)
    entry = float(t["entry_price"])
    side = int(t.get("side_num") or 0)
    close_qty = qty * frac
    gross = close_qty * (float(price) - entry) * side
    fee = (close_qty * entry + close_qty * float(price)) * float(t.get("fee_pct") or 0.0) / 100.0
    net = gross - fee
    # Move the stop to the price where the whole trade still nets at least the locked profit
    # (₹0 by default) after every fee: entry part, partial exit and rest exit.
    stop = entry
    safe = _fee_safe_price(qty, entry, side, t.get("fee_pct"), float(t.get("lock_profit_usd") or 0.0), net)
    if safe is not None:
        stop = max(safe, entry) if side > 0 else min(safe, entry)
    t.update(partial_done=True, partial_exit_price=float(price), partial_exit_time=exit_time_iso,
             partial_qty=close_qty, partial_gross_usd=gross, partial_fee_usd=fee, partial_pnl_usd=net,
             qty=qty - close_qty, lot_usd=(qty - close_qty) * entry, stop_price=stop)
    if t.get("risk_usd"):
        t["partial_r_multiple"] = round(net / float(t["risk_usd"]), 3)


def _process_exits(state, closed, iv):
    for t in state["trades"]:
        if t["status"] != "OPEN":
            continue
        # Exit only on candles that opened after the ENTRY candle. A carry-in trade is entered at
        # the current price, much later than the signal candle it came from, so using the signal's
        # open time here would let candles from before the entry close the position.
        entry_open, h = pd.Timestamp(t["entry_time"]) - iv, int(t["horizon"])
        wend = pd.Timestamp(t["window_end"]) if t.get("window_end") else None
        if len(closed) and closed["open_time"].iloc[0] > entry_open:      # candles after entry are no longer loaded
            close_trade(t, float(closed["close"].iloc[-1]), "HISTORY", (closed["open_time"].iloc[-1] + iv).isoformat())
            continue
        after = closed[closed["open_time"] > entry_open]
        if h > 0:
            after = after.head(h)
        # No moving-average exit: a position is only closed by the flip (in _consider), the
        # 23:00 IST close (or a Force session's end), Stop, or the optional time exit.
        for k, row in enumerate(after.itertuples(index=False), start=1):
            side = int(t.get("side_num") or 0)
            stop, target = t.get("stop_price"), t.get("target_price")
            first = t.get("first_target_price")
            trail_on = bool(t.get("trail_after_1r"))
            if trail_on and not bool(t.get("trail_keep_target", True)):
                target = None
            hit = None
            if stop is not None:                       # the stop is checked first: the safe assumption
                if (side > 0 and row.low <= stop) or (side < 0 and row.high >= stop):
                    hit = (float(stop), "STOP")
            has_part = float(t.get("partial_tp_pct") or 0.0) > 0.0
            if hit is None and first is not None and not t.get("partial_done") and has_part:
                if (side > 0 and row.high >= first) or (side < 0 and row.low <= first):
                    _book_partial(t, float(first), (row.open_time + iv).isoformat())
                    if trail_on:
                        t["trail_active"] = True       # 75% booked at 1:1: the rest now trails
            if hit is None and first is not None and trail_on and not has_part and not t.get("trail_active"):
                if (side > 0 and row.high >= first) or (side < 0 and row.low <= first):
                    t["trail_active"] = True           # 1:1 reached: the stop now trails the last N closed candles
            if hit is None and target is not None:      # final target stays active (unless trail_keep_target is off)
                if (side > 0 and row.high >= target) or (side < 0 and row.low <= target):
                    hit = (float(target), "TARGET")
            if hit is not None:
                price, reason = hit
            elif wend is not None and row.open_time + iv >= wend:
                # The 23:00 IST close, or the market close at the end of a Force session.
                price = float(row.close)
                reason = "FORCE_END" if t.get("trigger") == "force-hours" else "WINDOW_END"
            elif h > 0 and k >= h:
                price, reason = float(row.close), "TIME"
            else:
                if trail_on and t.get("trail_active"):   # move the stop forward to the last N closed candles
                    tn = max(1, int(t.get("trail_candles") or 2))
                    seg = after.iloc[max(0, k - tn):k]
                    cur = t.get("stop_price")
                    if side > 0:
                        new_stop = float(seg["low"].min())
                        if cur is None or new_stop > cur:
                            t["stop_price"] = new_stop
                    else:
                        new_stop = float(seg["high"].max())
                        if cur is None or new_stop < cur:
                            t["stop_price"] = new_stop
                continue
            close_trade(t, price, reason, (row.open_time + iv).isoformat(), k, after.iloc[:k])
            break


def force_session_end(s, ts_utc=None):
    """The end time of the running Force trading hours session, or None when there is none.

    A session is a temporary trading window: while it runs the trader takes today's signals
    automatically, outside Tue-Thu 19:00-23:00 IST too. It is off when the switch is off, when
    no session was started, or once its end time has passed - so a forgotten session can never
    trade on its own.
    """
    if not s.get("force_hours_enabled", True):
        return None
    start, end = s.get("force_session_start"), s.get("force_session_end")
    if not start or not end:
        return None
    ts = pd.Timestamp(ts_utc if ts_utc is not None else pd.Timestamp.now(tz="UTC"))
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    for t in (start, end):
        if t.tzinfo is None:
            t = t.tz_localize("UTC")
    start, end = start.tz_convert("UTC"), end.tz_convert("UTC")
    return end if start <= ts < end else None


def in_force_hours(s, ts_utc=None):
    """True while a Force trading hours session is running."""
    return force_session_end(s, ts_utc) is not None


def force_session_trades(state, start_iso):
    """Trades opened while a Force / off-hours session has been running.

    Counts every trade whose entry time is at or after the session start time (UTC ISO),
    whatever opened it: automatic entries, the Force button, or the real evening window.
    It is not tied to the IST calendar date, so a session that crosses midnight keeps counting.
    """
    if not start_iso:
        return []
    try:
        start = pd.Timestamp(start_iso)
    except Exception:                                  # noqa: BLE001 - an unreadable start counts nothing
        return []
    if start.tzinfo is None:
        start = start.tz_localize("UTC")
    out = []
    for t in state.get("trades", []):
        et = t.get("entry_time")
        if not et:
            continue
        try:
            ts = pd.Timestamp(et)
        except Exception:                              # noqa: BLE001
            continue
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        if ts >= start:
            out.append(t)
    return out


def force_demo_only(s, ts_utc=None):
    """True while the running Force trading hours session is set to Delta Demo only."""
    return bool(s.get("force_session_demo_only", False)) and in_force_hours(s, ts_utc)


def _in_window(s, ts):
    """True inside the trading window. Thursday is skipped when skip_thursday is on."""
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    if not in_trade_window(t):
        return False
    if s.get("skip_thursday", True) and t.tz_convert(signals.IST).weekday() == 3:
        return False
    return True


def _near_window(now_utc, margin_min=30):
    t = pd.Timestamp(now_utc).tz_convert(signals.IST)
    minutes = t.hour * 60 + t.minute
    return t.weekday() in (1, 2, 3) and 19 * 60 - margin_min <= minutes < 23 * 60 + margin_min


def needs_awake(s, state, now_utc=None):
    """Reason the app should keep Render awake, or None if it may sleep (saves free hours)."""
    now_utc = now_utc if now_utc is not None else pd.Timestamp.now(tz="UTC")
    if any(t["status"] == "OPEN" for t in state.get("trades", [])):
        return "open trades are being managed"
    if str(s.get("notify_telegram_token") or "").strip() and _telegram_chats(s):
        return "Telegram is on (replies to your message, sends new signals)"
    if s["window_lane"] == "PAUSED":
        return "trading is paused (stays awake so Start is instant)"
    if force_session_end(s, now_utc):
        return "force trading hours are running"
    if s["window_lane"] == "RUNNING":
        if not s["sleep_outside_window"] or _near_window(now_utc):
            return "window trading is running"
    return None


def usd_ok(s, quote):
    return quote == "USDT" or bool(s.get("allow_usd_fallback")) or s.get("provider") in providers.USD_PROVIDERS


def is_single(s):
    return True                     # skip-repeats / flip-on-opposite is one position by definition


ORIGIN_SIDE = {"Bullish": 1, "Bearish": -1}


def side_from_origin(origin):
    """The level's own direction: Bullish level -> BUY, Bearish level -> SELL; 0 = no origin.

    Since v26 this is the side for a REJECTION only: a strong close through the level trades the
    pattern's own side instead (see side_from_pattern)."""
    return ORIGIN_SIDE.get(str(origin).strip().title(), 0) if origin is not None else 0


def side_from_pattern(pattern, signal_side=0, origin=None):
    """The v26 direction rule: the side a signal is traded on.

    A STRONG CLOSE through the level is a continuation, so the trade follows the pattern's own
    side: a close above the level is a BUY, a close below it a SELL - even when that goes against
    the level's origin direction. A REJECTION off the level follows the level's origin direction
    (Bullish -> BUY, Bearish -> SELL), because the rejection is the level holding.
    0 means the signal has no trade direction, so there is no trade.
    """
    p = str(pattern or "").strip().lower()
    n = int(signal_side or 0)
    if p.startswith("strong close"):
        return 1 if n > 0 else (-1 if n < 0 else 0)
    if "rejection" in p:
        return side_from_origin(origin)
    return 0


def needs_origin_side(pattern):
    """True when this pattern has to be traded on its level's origin side (rejections only)."""
    return "rejection" in str(pattern or "").strip().lower()


def side_for_event(ev):
    """The side the trader takes for a study row or an event dict (see side_from_pattern)."""
    return side_from_pattern(ev.get("pattern"), ev.get("signal_side", 0), ev.get("origin_direction"))


def hourly_trend(closed, df_1h=None, iv=None):
    """1h 20-EMA trend for each closed candle: +1 above (BUY only), -1 below (SELL only), 0 no data.

    The 1h closes come from the closed 1h candles when given, else from the loaded candles
    resampled to the hour (the same way the backtest did it). A candle's trend is the last 1h
    EMA whose hour has closed by that candle's close time.
    """
    if closed is None or closed.empty:
        return pd.Series(dtype=float)
    iv = pd.Timedelta(minutes=signal_interval_min(iv))
    if df_1h is not None and len(df_1h):
        h1 = df_1h.set_index("open_time")["close"].astype(float).sort_index()
        h1 = h1[~h1.index.duplicated(keep="last")]
    else:
        h1 = closed.set_index("open_time")["close"].astype(float).resample("1h").last().dropna()
    if len(h1) < 2:
        return pd.Series(0, index=closed["open_time"].to_numpy())
    ema = h1.ewm(span=20, adjust=False).mean()
    ema_at = pd.Series(ema.to_numpy(), index=pd.DatetimeIndex(h1.index) + pd.Timedelta(hours=1)).sort_index()
    idx = pd.DatetimeIndex(pd.to_datetime(closed["open_time"], utc=True) + iv)
    e = ema_at.reindex(ema_at.index.union(idx)).ffill().reindex(idx).to_numpy(float)
    c = closed["close"].astype(float).to_numpy(float)
    want = np.where(np.isnan(e), 0, np.where(c > e, 1, np.where(c < e, -1, 0)))
    return pd.Series(want, index=closed["open_time"].to_numpy())


def signal_interval_min(iv):
    """Minutes of a candle interval (a Timedelta or a number of minutes)."""
    if isinstance(iv, pd.Timedelta):
        return int(iv / pd.Timedelta(minutes=1))
    return 5 if iv is None else int(iv)


def filter_trend_events(events, closed, s, df_1h=None):
    """Drop directional signals that go against the 1h 20-EMA trend (auto and Force).

    Above the 1h 20-EMA: BUY only. Below it: SELL only. No reading (no data or price exactly
    at the EMA): no directional trade. The trend is read on the candle that made the signal.
    The side checked is the side the trade would take (a rejection follows its level's origin).
    A bare level touch (no signal) stays.
    """
    if events is None or len(events) == 0 or not s.get("trend_filter_1h", True):
        return events
    iv = pd.Timedelta(minutes=INTERVAL_MIN[s.get("interval", "5m")])
    want = hourly_trend(closed, df_1h, iv)
    wmap = {pd.Timestamp(k): int(v) for k, v in want.items()}
    keep = []
    for _, ev in events.iterrows():
        sd = int(ev.get("signal_side") or 0)
        side = int(side_for_event(ev) or 0)
        if sd == 0 or side == 0:
            keep.append(True)
            continue
        w = wmap.get(pd.Timestamp(ev["event_time"]), 0)
        keep.append(w != 0 and side == w)
    return events[np.array(keep, dtype=bool)]


def signal_age(ev, latest_open, iv):
    """How many candles have closed since the signal's candle closed (display only)."""
    return int((pd.Timestamp(latest_open) - pd.Timestamp(ev["event_time"])) / iv)


MAX_WINDOW_TRADES_PER_DAY = 2        # fallback only: the live limit is the `max_window_trades` setting


def level_made_today(ev, ref_ts):
    """True when the level's own candle falls on the same IST day as `ref_ts`.

    The trader only trades a level MADE today. A level from an earlier day is skipped even when a
    fresh pattern fires on it today, because that level no longer describes today's market.
    """
    try:
        return ist_date(ev["level_time"]) == ist_date(ref_ts)
    except Exception:                                  # noqa: BLE001 - a missing level time is not today
        return False


def max_window_trades(s):
    """The day's automatic window-entry limit from the settings. 0 = unlimited. Force/test is never capped."""
    try:
        n = int(s.get("max_window_trades", MAX_WINDOW_TRADES_PER_DAY))
    except (TypeError, ValueError):
        return MAX_WINDOW_TRADES_PER_DAY
    return 0 if n <= 0 else n


def ist_date(ts):
    """The IST calendar date of a timestamp (a UTC ISO string works too)."""
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return t.tz_convert(signals.IST).date()


def auto_trades_on(state, day):
    """Automatic (worker/startup) window entries opened on that IST date. Forced trades do not count."""
    n = 0
    for t in state.get("trades", []):
        if (t.get("mode") != "WINDOW" or t.get("trigger") in ("manual", "force-hours")
                or not t.get("entry_time")):
            continue
        if ist_date(t["entry_time"]) == day:
            n += 1
    return n


def pick_force_event(events, today_ist):
    """The event the Force button follows: the newest SIGNAL, in world (event) time, among the
    levels made today. Returns (event, why_not) - event is None when no today level has signalled.

    Two filters are required, in this order, before the newest one is picked:
      1. the LEVEL must be made today (IST) - the same rule every other entry uses, so a signal
         that fires today off yesterday's line can never be forced;
      2. only a defined pattern is a signal, so a bare level touch is dropped.
    The remaining rows are then sorted by the SIGNAL time, not the level time: the newest real
    signal wins, whichever level it belongs to. A strong close trades its pattern's side and a
    rejection its level's origin, so both a BUY and a SELL are taken.
    """
    if events is None or len(events) == 0:
        return None, "no levels or signals are loaded yet"
    today = events.copy()
    made = pd.to_datetime(today["level_time"], utc=True).dt.tz_convert(signals.IST).dt.date
    today = today[made == today_ist]
    today = today[pd.to_numeric(today["signal_side"], errors="coerce").fillna(0) != 0]
    if today.empty:
        # Say which of the two filters emptied the list, so the message is actionable.
        had_levels_today = bool((made == today_ist).any())
        if not had_levels_today:
            return None, ("no level was made today yet - a level from an earlier day is never traded")
        return None, ("no level from today has fired a signal yet - a bare level touch is not a "
                      "signal, so wait for a strong close or a rejection")
    return today.sort_values("event_time", ascending=False).iloc[0], None


def manual_entry_reason(state, s, ev, side, latest_open, iv, quote):
    """Everything the Force button checks before it may place a trade.

    Your click is the consent for exactly one rule: the trading hours (the caller ignores them).
    The lane, the origin direction, your settings filters and the one-position-at-a-time rule still
    apply, and the two-per-day window cap does not: the Force lane is the unlimited test lane.
    Returns the blocking reason, or None when the trade may be placed.
    """
    if s["window_lane"] != "RUNNING":
        return f"trading is {s['window_lane'].lower()}"
    if side == 0:
        return "this signal has no trade direction, so no side can be traded"
    if not level_made_today(ev, latest_open):
        return (f"the level was made on {ist_date(ev['level_time']):%a %d %b}, and the trader only trades a "
                f"level made today (IST)")
    return block_reason(state, s, ev["origin_direction"], bool(ev["level_invalidated"]),
                        pd.Timestamp(ev["level_time"]).isoformat(), quote, side, "window", pattern=ev.get("pattern"))


RULES_BUILD = "signal-candle entry + previous-structure stop + 1h 20-EMA trend filter + 75% at 1:1, rest trails last 2 closed candles to 1.5R, no gap filter v35 2026-12-23"   # shown on the page so you can confirm which build is live


def open_in_lane(state, lane):
    return [t for t in state["trades"] if t["status"] == "OPEN" and lane_of(t) == lane]


def open_trades(state):
    """Every open trade. There is only one lane now, so one position at a time is global: a trade
    saved by an older build in the removed TEST lane counts exactly like a window trade."""
    return [t for t in state.get("trades", []) if t["status"] == "OPEN"]


def adopt_legacy_lane(state):
    """Move trades saved by an older build (mode TEST, the removed second lane) into the one lane.

    Without this they are invisible to the flip rule and to the one-position guard, and the legacy
    'test lane is stopped' rule would close them at the next cycle instead of the normal exits
    managing them. Returns how many were adopted.
    """
    n = 0
    for t in state.get("trades", []):
        if t.get("mode") != "WINDOW":
            t["mode"] = "WINDOW"
            n += 1
    return n


def close_opposite(state, lane, side, price, exit_time_iso, closed=None, upto_open_time=None):
    """Flip: close the open trades that point the other way. lane=None means any lane (there is one)."""
    n = 0
    for t in state["trades"]:
        if t["status"] != "OPEN" or (lane is not None and lane_of(t) != lane):
            continue
        if t["side_num"] == side:
            continue
        seen, bars = None, None
        if closed is not None and upto_open_time is not None:
            seen = closed[(closed["open_time"] > pd.Timestamp(t["event_open_time"])) & (closed["open_time"] <= upto_open_time)]
            bars = len(seen)
        close_trade(t, price, "REVERSED", exit_time_iso, bars, seen)
        n += 1
    return n


def close_counter_origin(state, price, exit_time_iso, closed=None):
    """Close any open REJECTION trade whose stored level origin points against its own side.

    A rejection must follow the level's origin (v26), so such a position can only come from an
    older build or a forced entry from before the rule. A strong-close trade follows its
    pattern's side and may legitimately sit against the origin, so it is left to the flip, stop and
    hours-end exits.
    """
    n = 0
    for t in state["trades"]:
        side = int(t.get("side_num") or 0)
        origin = t.get("origin_direction")
        if t["status"] != "OPEN" or not origin or not side:
            continue
        if not needs_origin_side(t.get("pattern")):
            continue
        if ORIGIN_SIDE.get(origin, side) == side:
            continue
        seen = None
        if closed is not None and t.get("event_open_time"):
            seen = closed[(closed["open_time"] > pd.Timestamp(t["event_open_time"]))
                          & (closed["open_time"] <= pd.Timestamp(exit_time_iso))]
        close_trade(t, price, "ORIGIN_FIX", exit_time_iso, None if seen is None else len(seen), seen)
        n += 1
    return n


def level_trade_closed(state, level_time_iso):
    """True when a trade from this level was already opened and is now closed."""
    if not level_time_iso:
        return False
    try:
        key = pd.Timestamp(level_time_iso).isoformat()
    except Exception:                                     # noqa: BLE001
        return False
    for t in state.get("trades", []):
        lt = t.get("level_time")
        if not lt or t.get("status") == "OPEN":
            continue
        try:
            if pd.Timestamp(lt).isoformat() == key:
                return True
        except Exception:                                 # noqa: BLE001
            continue
    return False


def block_reason(state, s, origin, invalidated, level_time_iso, quote, side=None, lane="window", pattern=None):
    """Trader rules, shared by automatic entries and by the Force-trade button.

    The origin filter, the direction rule, the level-invalidated filter, the data-currency rule
    and one-position-at-a-time always apply. There is no signal-freshness rule and no
    repeat-direction rule: a same-direction signal on another new level with no position open is
    a normal trade again. A rejection must be traded on its level's origin side; a strong close
    follows its pattern.
    """
    if side is not None and side == 0:
        return "this signal has no trade direction, so no side can be traded"
    if s["allowed_origins"] != "Both" and origin != s["allowed_origins"]:
        return f"origin filter ({s['allowed_origins']} only)"
    if side is not None and needs_origin_side(pattern) and ORIGIN_SIDE.get(origin, 0) != side:
        return "against the level's origin direction (a rejection must follow it)"
    if s["skip_invalidated_events"] and invalidated:
        return "level-invalidated filter"
    if side is not None and any(int(t["side_num"]) == side for t in open_trades(state)):
        return f"a {SIDE_LABEL[side]} is already open (one position at a time)"
    if not usd_ok(s, quote):
        return "USD fallback data not allowed"
    return None


def _window_end_iso(entry_time_iso):
    """23:00 IST on the IST date of the entry, as a UTC ISO string."""
    t = pd.Timestamp(entry_time_iso).tz_convert(signals.IST)
    return (t.normalize() + pd.Timedelta(hours=23)).tz_convert("UTC").isoformat()


def swing_points(closed, lookback=10):
    """Indices of the confirmed swing highs and lows in `closed`.

    A swing high is a candle whose high is the highest of `lookback` candles on each side of it; a
    swing low is its mirror. The candles on the right side are what make it confirmed, so the last
    `lookback` candles can never produce one.
    """
    w = max(1, int(lookback or 1))
    if closed is None or len(closed) < 2 * w + 1:
        return [], []
    hi = closed["high"].to_numpy(float)
    lo = closed["low"].to_numpy(float)
    highs, lows = [], []
    for i in range(w, len(closed) - w):
        if hi[i] >= hi[i - w:i + w + 1].max() - 1e-9:
            highs.append(i)
        if lo[i] <= lo[i - w:i + w + 1].min() + 1e-9:
            lows.append(i)
    return highs, lows


def stop_and_target(closed, entry_price, entry_open_time, side, s):
    """The previous-structure stop and its target, or (None, None) when no structure is found.

    Previous structure = the range of the last `swing_lookback` candles up to and including the
    entry (signal) candle. A BUY stops at the LOWEST low of that range, a SELL at its HIGHEST
    high, so the stop always sits beyond the whole leg the entry came from (the entry candle
    itself is part of the range). The target is `tp_rr` times the stop distance from the entry
    (default 1.5R); the 1:1 first target is the partial-close level.
    """
    if closed is None or not len(closed) or not side:
        return None, None
    try:
        tp_rr = float(s.get("tp_rr", 1.0) or 1.0)
        look = max(2, int(s.get("swing_lookback", 10) or 10))
        entry = float(entry_price)
        mask = (closed["open_time"] <= pd.Timestamp(entry_open_time)).to_numpy()
        entry_idx = int(mask.sum()) - 1
        if entry_idx < 0:
            return None, None
        upto = closed.iloc[:entry_idx + 1].reset_index(drop=True)
        hi, lo = upto["high"].to_numpy(float), upto["low"].to_numpy(float)
        first = max(0, entry_idx - look + 1)
        if side > 0:                                   # BUY: stop under the lowest low of the leg
            stop = float(lo[first:entry_idx + 1].min())
            if stop >= entry:
                return None, None
        else:                                          # SELL: stop over the highest high of the leg
            stop = float(hi[first:entry_idx + 1].max())
            if stop <= entry:
                return None, None
        risk = abs(entry - stop)
        target = entry + risk * tp_rr if side > 0 else entry - risk * tp_rr
        return stop, float(target)
    except Exception:                                  # noqa: BLE001 - a bad frame must not stop trading
        return None, None


def build_trade(trade_id, s, side, pattern, origin, invalidated, level_time_iso, level_price,
                event_open_time_iso, entry_time_iso, entry, source, mode, trigger="auto",
                stop_price=None, target_price=None):
    entry = float(entry)
    # A source that trades fixed contracts (Delta's BTCUSD perpetual: 1 lot = 0.001 BTC) is sized by
    # a lot count, exactly like the exchange's own quantity box. The stored lot_usd becomes the
    # traded notional, so the simulated fee follows the real position size.
    contract = providers.contract_size(source)
    lots = None
    if contract > 0:
        lots = max(1, int(round(float(s.get("size_lots", 1)))))
        qty = lots * contract
        lot_usd = qty * entry
    else:
        qty, lot_usd = float(s["lot_usd"]) / entry, float(s["lot_usd"])
    trade = {
        "id": trade_id, "uid": uuid.uuid4().hex[:10], "status": "OPEN", "mode": mode, "trigger": trigger,
        "side": SIDE_LABEL[side], "side_num": side, "pattern": pattern,
        "origin_direction": origin, "level_invalidated": bool(invalidated),
        "level_time": level_time_iso, "level_price": float(level_price),
        "event_open_time": event_open_time_iso, "entry_time": entry_time_iso,
        "entry_price": entry, "lot_usd": lot_usd, "qty": qty, "lots": lots, "contract_size": contract or None,
        "horizon": int(s["max_hold_bars"]), "fee_pct": float(s["fee_pct"]), "source": source,
        "window_end": _window_end_iso(entry_time_iso) if mode == "WINDOW" else None,
    }
    if stop_price is not None and target_price is not None:   # previous structure + target
        risk = abs(entry - float(stop_price))
        tp_rr = float(s.get("tp_rr", 1.0) or 1.0)
        part = float(s.get("partial_tp_pct", 0.0) or 0.0)
        rate = 0.0
        try:
            rate = float(s.get("usd_inr") or 0.0)
        except (TypeError, ValueError):
            rate = 0.0
        lock_inr = max(0.0, float(s.get("min_profit_after_fees_inr") or 0.0))
        lock_usd = lock_inr / rate if (lock_inr > 0 and rate > 0) else 0.0
        # The final target must also cover the fees (and the locked profit) on a full exit.
        safe_t = _fee_safe_price(qty, entry, side, s.get("fee_pct"), lock_usd, 0.0)
        target = float(target_price)
        if safe_t is not None:
            target = max(target, safe_t) if side > 0 else min(target, safe_t)
        trade.update(stop_price=float(stop_price), target_price=target,
                     risk_usd=round(qty * risk, 6), tp_rr=tp_rr, lock_profit_usd=round(lock_usd, 6))
        if s.get("trail_after_1r"):                            # trail after 1:1 (with a partial close when partial_tp_pct > 0)
            trade.update(trail_after_1r=True, trail_candles=max(1, int(s.get("trail_candles", 2) or 2)),
                         trail_keep_target=bool(s.get("trail_keep_target", True)), trail_active=False,
                         first_target_price=entry + risk if side > 0 else entry - risk)
            if 0.0 < part < 100.0 and tp_rr > 1.0:
                trade.update(partial_tp_pct=part, partial_done=False)
        elif 0.0 < part < 100.0 and tp_rr > 1.0:                # partial close at 1:1, rest runs to tp_rr
            trade.update(partial_tp_pct=part, partial_done=False,
                         first_target_price=entry + risk if side > 0 else entry - risk)
    return trade


def _consider(state, s, ev, latest_open, iv, source, quote, closed=None, entry_override=None, trigger="auto",
              allow_any_window=False, force_end=None):
    # v26 direction rule: a strong close trades the pattern's own side (continuation), a rejection
    # follows the level's origin.
    side = side_from_pattern(ev.get("pattern"), ev.get("signal_side", 0), ev["origin_direction"])
    close_ts = ev["event_time"] + iv
    in_win = _in_window(s, close_ts)
    # A running Force trading hours session is the clock. Inside the real window the normal rules
    # win, so a Tuesday evening keeps its daily cap and its 23:00 close.
    forced = (not in_win) and force_end is not None
    if in_win:
        force_end = None
    if forced:
        trigger = "force-hours"
    level_iso = pd.Timestamp(ev["level_time"]).isoformat()
    sig = {
        "event_time": ev["event_time"].isoformat(), "pattern": ev["pattern"], "side": SIDE_LABEL.get(side, "none"),
        "price": float(ev["event_price"]), "origin_direction": ev["origin_direction"],
        "level_invalidated": bool(ev["level_invalidated"]), "in_trade_window": bool(in_win),
        "source": source, "trigger": trigger, "action": "",
    }
    entry_iso = (latest_open + iv).isoformat() if entry_override is not None else close_ts.isoformat()
    used_today = auto_trades_on(state, ist_date(entry_iso))
    cap = max_window_trades(s)
    if side == 0:
        reason = "this signal has no trade direction (not a strong close or a rejection with a level origin)"
    elif int(ev.get("signal_side", 1) or 0) == 0:
        reason = ("a bare level touch is not a signal: only a strong close through the level or a "
                  "rejection off it opens a trade")
    elif s.get("entry_at_level", False):
        reason = ("the trader now enters at the level candle (Settings: entry timing), so a later signal "
                  "does not open a second trade")
    elif not level_made_today(ev, latest_open):
        reason = (f"the level was made on {ist_date(ev['level_time']):%a %d %b}, and the trader only trades a "
                  f"level made today (IST)")
    elif not in_win and not allow_any_window and not forced:
        reason = ("outside the Tue-Thu 19:00-23:00 IST trading window (start Force trading hours to "
                  "trade right now)")
    elif level_trade_closed(state, level_iso):
        reason = ("this level already gave a trade and it is closed; the trader waits for a signal "
                  "from another new level")
    elif s["window_lane"] != "RUNNING":
        reason = f"trading is {s['window_lane'].lower()}"
    elif cap and used_today >= cap and not forced:
        reason = (f"the day's {cap} automatic window trades are already used "
                  f"(a Force/test trade still works)")
    else:
        reason = block_reason(state, s, ev["origin_direction"], ev["level_invalidated"], level_iso, quote, side,
                              pattern=ev.get("pattern"))
    if reason:
        sig["action"] = "SKIPPED: " + reason
    else:
        entry = float(entry_override) if entry_override is not None else float(ev["event_price"])
        ref_open = latest_open if entry_override is not None else ev["event_time"]
        stop_px, target_px = stop_and_target(closed, entry, ref_open, side, s)
        flipped = close_opposite(state, None, side, entry, entry_iso, closed, ref_open)
        state["trades"].append(build_trade(
            state["next_id"], s, side, ev["pattern"], ev["origin_direction"], ev["level_invalidated"],
            level_iso, ev["level_price"], ev["event_time"].isoformat(), entry_iso,
            entry, source, "WINDOW", trigger, stop_price=stop_px, target_price=target_px))
        state["next_id"] += 1
        if forced:                                    # the session's end closes it, not 23:00 IST
            state["trades"][-1]["window_end"] = pd.Timestamp(force_end).isoformat()
        state["signal_state"] = {
            "last_traded_event": ev["event_time"].isoformat(),
            "last_entry_time": entry_iso, "last_level_time": level_iso,
        }
        sig["action"] = "TRADED" + (f" (flipped {flipped} opposite position)" if flipped else "")
        if allow_any_window and not in_win:
            sig["action"] += " (carried in from earlier the same day)"
        if forced:
            sig["action"] += " (force trading hours)"
    state["signals"].append(sig)


def _level_entries(state, s, levels, closed, latest_open, last_seen, iv, source, quote, force_end=None):
    """Enter at the candle that makes a new level: the level price, on the level's origin side.

    This is the 'entry at the level candle' mode (Settings: entry timing). Nobody waits for a
    rejection or a strong close: the moment a level is confirmed on a closed candle, the trade
    opens at that level's price, at that candle's close. The stop is still the previous structure
    and the target is still `tp_rr` times the stop distance.

    The rest of the rules stay exactly as they were: only a level made today (IST), only inside
    Tue-Thu 19:00-23:00 IST (or a running Force trading hours session), the day's cap, one position
    at a time, and the flip on an opposite entry.
    """
    if not s.get("entry_at_level", False) or not levels or closed is None or len(closed) < 3:
        return
    if s["window_lane"] != "RUNNING" or open_trades(state):
        return
    cap = max_window_trades(s)
    for lv in sorted(levels, key=lambda x: x["time"]):
        t = pd.Timestamp(lv["time"])
        if t.tzinfo is None:
            t = t.tz_localize("UTC")
        if t <= last_seen or t > latest_open:               # only a level made by this very cycle
            continue
        entry_time = t + iv                                # the level's candle is confirmed at its close
        in_win = _in_window(s, entry_time)
        forced = (not in_win) and force_end is not None
        if not in_win and not forced:
            continue
        if ist_date(t) != ist_date(latest_open):            # yesterday's level is never traded today
            continue
        side = side_from_origin(lv.get("direction"))
        if not side:
            continue
        if cap and auto_trades_on(state, ist_date(entry_time)) >= cap and not forced:
            continue
        price = float(lv["price"])
        stop_px, target_px = stop_and_target(closed, price, t, side, s)
        flipped = close_opposite(state, None, side, price, entry_time.isoformat(), closed, latest_open)
        state["trades"].append(build_trade(
            state["next_id"], s, side, "Level candle (no signal)", lv.get("direction"), False,
            t.isoformat(), price, t.isoformat(), entry_time.isoformat(), price, source, "WINDOW",
            "force-hours" if forced else "auto", stop_price=stop_px, target_price=target_px))
        state["next_id"] += 1
        state["signal_state"] = {"last_traded_event": t.isoformat(),
                                 "last_entry_time": entry_time.isoformat(),
                                 "last_level_time": t.isoformat()}
        state["signals"].append({
            "event_time": t.isoformat(), "pattern": "Level candle (no signal)",
            "side": SIDE_LABEL.get(side, "none"), "price": price,
            "origin_direction": lv.get("direction"), "level_invalidated": False,
            "in_trade_window": bool(in_win), "source": source,
            "trigger": "force-hours" if forced else "auto",
            "action": "TRADED (level candle)" + (f" (flipped {flipped} opposite position)" if flipped else ""),
        })
        break                                              # one position at a time


def _catch_up(state, s, closed, events, iv, source, quote, now=None):
    """Start now = trade now: on startup, or after pressing Start, take the newest signal whose
    own candle is from today and closed inside the trading window, unless it was already
    traded. A signal from an earlier day is never carried in. The two-per-day window cap still applies, and a trade opened while the window is
    shut has no 23:00 close waiting for it."""
    if s["window_lane"] != "RUNNING" or events is None or events.empty:
        return
    directional = events[events["signal_side"] != 0]
    if directional.empty or open_trades(state):
        return
    keep = [level_made_today(ev, closed["open_time"].iloc[-1]) for _, ev in directional.iterrows()]
    directional = directional[pd.Series(keep, index=directional.index).fillna(False).astype(bool)]
    if directional.empty:
        return
    ev = directional.iloc[-1]
    latest_open = closed["open_time"].iloc[-1]
    force_end = force_session_end(s, latest_open)     # a Force trading hours session counts as the window
    if not _in_window(s, ev["event_time"] + iv) and force_end is None:
        return
    if (state.get("signal_state") or {}).get("last_traded_event") == ev["event_time"].isoformat():
        return
    before = len(state["trades"])
    _consider(state, s, ev, latest_open, iv, source, quote, closed,
              entry_override=float(closed["close"].iloc[-1]),
              trigger="force-hours" if force_end is not None else "startup", force_end=force_end)
    if (len(state["trades"]) > before and now is not None and not _in_window(s, now)
            and force_end is None):
        state["trades"][-1]["window_end"] = None      # started late: nothing to close at 23:00


def _carry_in(state, s, closed, events, iv, source, quote, now):
    """The window is open and no automatic trade has been made today: take that day's newest signal,
    even if its own candle closed before 19:00, at the current price.

    The window is four hours long and a qualifying pattern lands inside it on barely one evening in
    three, so this is what turns an evening into a trade. It never doubles up - one carry-in per IST
    day, only before that day's first automatic trade - and the 23:00 close ends it like any other.
    """
    if not s.get("carry_in_signal", True) or s["window_lane"] != "RUNNING":
        return
    if not _in_window(s, now):                      # only inside the trading window (Tue-Wed 19:00-23:00 IST by default)
        return
    if events is None or events.empty or open_trades(state):
        return
    today = ist_date(now)
    if auto_trades_on(state, today) > 0:
        return
    directional = events[events["signal_side"] != 0]
    if directional.empty:
        return
    keep = [level_made_today(ev, now) for _, ev in directional.iterrows()]
    directional = directional[pd.Series(keep, index=directional.index).fillna(False).astype(bool)]
    if directional.empty:
        return
    ev = directional.iloc[-1]
    if ist_date(ev["event_time"] + iv) != today:
        return
    if (state.get("signal_state") or {}).get("last_traded_event") == ev["event_time"].isoformat():
        return
    _consider(state, s, ev, closed["open_time"].iloc[-1], iv, source, quote, closed,
              entry_override=float(closed["close"].iloc[-1]), trigger="carry-in", allow_any_window=True)


def process(state, s, closed, events, source, quote, now=None, levels=None):
    """Pure state transition: apply new closed candles/events to the paper account."""
    now = now if now is not None else pd.Timestamp.now(tz="UTC")
    iv = pd.Timedelta(minutes=INTERVAL_MIN[s["interval"]])
    latest_open = closed["open_time"].iloc[-1]
    state.update(last_run_utc=now.isoformat(), last_source=source, last_quote=quote,
                 last_price=float(closed["close"].iloc[-1]), last_error=None)
    adopted = adopt_legacy_lane(state)
    if adopted:                                           # old TEST-lane trades run under the same rules now
        print(f"[trader] adopted {adopted} trade(s) from the removed test lane", flush=True)
    _process_exits(state, closed, iv)
    fixed = close_counter_origin(state, float(closed["close"].iloc[-1]), (latest_open + iv).isoformat(), closed)
    if fixed:                                             # never leave a counter-origin rejection running
        print(f"[trader] closed {fixed} rejection(s) pointing against their level's origin", flush=True)
    for t in state["trades"]:                              # a STOPPED lane never keeps open trades
        if t["status"] == "OPEN" and s[f"{lane_of(t)}_lane"] == "STOPPED":
            close_trade(t, float(closed["close"].iloc[-1]), "STOPPED", (latest_open + iv).isoformat())
    if not in_force_hours(s, now):                         # a finished session never keeps a position
        ended = close_force_trades(state, float(closed["close"].iloc[-1]), (latest_open + iv).isoformat(),
                                   opened_before=now)
        if ended:
            print(f"[trader] closed {ended} force trading hours position(s) at the market", flush=True)
    prev_lane = state.get("last_lane_state")
    state["last_lane_state"] = s["window_lane"]
    if state["last_candle_time"] is None:                 # first run: baseline history, then catch up
        state["last_candle_time"] = latest_open.isoformat()
        _catch_up(state, s, closed, events, iv, source, quote, now)
        if _in_window(s, now):
            _carry_in(state, s, closed, events, iv, source, quote, now)
        # Entry at the level candle: start with the next new level, never with an old one.
        _level_entries(state, s, levels, closed, latest_open, latest_open, iv, source, quote,
                       force_end=force_session_end(s, latest_open))
        state["signals"] = state["signals"][-100:]
        return state
    last_seen = pd.Timestamp(state["last_candle_time"])
    if events is not None and not events.empty:
        new = events[(events["event_time"] > last_seen) & (events["signal_side"] != 0)]
        for _, ev in new.sort_values("event_time").iterrows():
            _consider(state, s, ev, latest_open, iv, source, quote, closed,
                      force_end=force_session_end(s, ev["event_time"] + iv))
    _level_entries(state, s, levels, closed, latest_open, last_seen, iv, source, quote,
                   force_end=force_session_end(s, latest_open))
    if prev_lane != "RUNNING" and s["window_lane"] == "RUNNING":    # Start pressed mid-window
        _catch_up(state, s, closed, events, iv, source, quote, now)
    if _in_window(s, now):                                           # the window's first cycle
        _carry_in(state, s, closed, events, iv, source, quote, now)
    state["last_candle_time"] = max(last_seen, latest_open).isoformat()
    state["signals"] = state["signals"][-100:]
    state["trades"] = state["trades"][-2000:]
    return state


def _merge_foreign(state, fresh):
    """Keep trades/signals the page added (test trades) while this cycle was running."""
    fresh_by_uid = {t.get("uid"): t for t in fresh.get("trades", []) if t.get("uid")}
    for t in state["trades"]:                              # trades the page closed (Stop / manual) while we ran
        ft = fresh_by_uid.get(t.get("uid"))
        if t["status"] == "OPEN" and ft and ft["status"] == "CLOSED" and ft.get("exit_reason") in ("MANUAL", "STOPPED"):
            t.clear()
            t.update(ft)
    own_uids = {t.get("uid") for t in state["trades"]}
    own_ids = {t["id"] for t in state["trades"]}
    for t in fresh.get("trades", []):
        if t.get("uid") and t["uid"] not in own_uids:
            if t["id"] in own_ids:
                t["id"] = state["next_id"]
            state["next_id"] = max(state["next_id"], t["id"]) + 1
            own_ids.add(t["id"])
            state["trades"].append(t)
    seen = {(x["event_time"], x["side"], x["action"]) for x in state["signals"]}
    for x in fresh.get("signals", []):
        if (x["event_time"], x["side"], x["action"]) not in seen:
            state["signals"].append(x)
    return state


def _friendly_reason(reason):
    """Plain words for an exit reason, for the phone message."""
    return {
        "REVERSED": "the opposite signal came",
        "STOP": "the stop loss was hit",
        "TARGET": "the target was hit",
        "WINDOW_END": "the 11:00 pm IST close",
        "STOPPED": "you stopped the trader",
        "MANUAL": "you closed it",
        "FORCE_END": "the force session ended",
        "ORIGIN_FIX": "the level rule closed it",
        "MAX_HOLD": "the maximum holding time",
        "END": "the end of the data",
        "HISTORY": "the end of the data",
    }.get(str(reason or "").upper(), str(reason or "closed").replace("_", " ").lower())


def _telegram_chats(s):
    """Telegram chat IDs saved in settings. One ID, or more separated by commas or spaces."""
    out = []
    raw = str((s or {}).get("notify_telegram_chat") or "")
    for piece in raw.replace(";", ",").replace(",", " ").split():
        if re.match(r"^-?\d+$", piece) and piece not in out:
            out.append(piece)
    return out


def _notifier(s):
    """Return the phone-message sender for the saved settings, or None when messaging is off."""
    topic = str((s or {}).get("notify_topic") or "").strip()
    tg_token = str((s or {}).get("notify_telegram_token") or "").strip()
    tg_chats = _telegram_chats(s)
    if tg_token and tg_chats:
        def _send_telegram(title, body, priority=3, tags=None):
            errors = []
            for cid in tg_chats:
                try:
                    providers.telegram_send(tg_token, cid, title, body)
                except Exception as exc:                  # noqa: BLE001 - one bad chat must not stop the others
                    errors.append(f"{cid}: {exc}")
            if errors and len(errors) == len(tg_chats):
                raise RuntimeError("; ".join(errors))
            if errors:
                print("[notify] some chats failed: " + "; ".join(errors), flush=True)
            return True
        return _send_telegram
    if topic:
        return lambda title, body, priority=3, tags=None: providers.notify_send(topic, title, body, priority=priority, tags=tags)
    return None


def _usd_inr(s):
    """USD -> INR rate from the saved settings, or 0 when it is missing or not a number."""
    try:
        rate = float((s or {}).get("usd_inr") or 0)
    except (TypeError, ValueError):
        rate = 0.0
    return rate if rate > 0 else 0.0


def _fmt_ist(ts):
    return pd.Timestamp(ts).tz_convert(signals.IST).strftime("%d %b %I:%M %p IST") if ts else "-"


def signal_message(state, s, info):
    """Title and body of the phone message for a newly picked signal."""
    side = info["side"]
    lines = []
    if info.get("level_id"):
        lines.append(f"Level {info['level_id']} (${info['level_price']:,.2f})")
    else:
        lines.append(f"Level ${info['level_price']:,.2f}")
    lines += [f"Signal time: {_fmt_ist(info['signal_time'])}",
              f"Event time: {_fmt_ist(info['event_time'])}",
              f"Event price: ${info['event_price']:,.2f}", ""]
    trade = None
    for t in state.get("trades", []):
        if str(t.get("event_time") or "") == info["event_time"]:
            trade = t
            break
    if trade is None:
        lines.append("Trader: no trade. This signal is outside the trading hours or a rule blocked it.")
        lines.append("Watch only. Do not place an order.")
    elif trade.get("status") == "OPEN":
        lines += [f"Trader: OPEN - {trade.get('side')} {int(trade.get('lots') or 1)} lot at ${float(trade.get('entry_price') or 0):,.2f}",
                  f"Stop: ${float(trade.get('stop_price') or 0):,.2f} - Target: ${float(trade.get('target_price') or 0):,.2f}",
                  "Place this in Delta now."]
    else:
        rate = _usd_inr(s)
        net = float(trade.get("pnl_usd") or 0)
        money = f"₹{net * rate:+,.0f}" if rate else f"${net:+,.2f}"
        lines.append(f"Trader: closed at ${float(trade.get('exit_price') or 0):,.2f}, net {money}")
    return f"New signal: {side}", "\n".join(lines)


def status_text(s, state):
    """Plain-text status for a Telegram reply. Easy to read on a phone."""
    now = pd.Timestamp.now(tz=signals.IST)
    rate = _usd_inr(s)
    out = ["BTC TRADER STATUS", now.strftime("%d %b %Y, %I:%M %p IST"), "", "LATEST SIGNAL (today)"]
    sig = state.get("last_signal")
    if not sig:
        out.append("None. No level made today has fired a valid signal.")
    else:
        lvl = f"Level {sig['level_id']} (${sig['level_price']:,.2f})" if sig.get("level_id") else f"Level ${sig['level_price']:,.2f}"
        out += [f"{sig['side']} - {lvl}",
                f"Signal time: {_fmt_ist(sig['signal_time'])}",
                f"Event time: {_fmt_ist(sig['event_time'])}",
                f"Event price: ${sig['event_price']:,.2f}"]
    out += ["", "OPEN TRADE"]
    opened = [t for t in state.get("trades", []) if t.get("status") == "OPEN"]
    last_px = float(state.get("last_price") or 0)
    if not opened:
        out.append("None")
    for t in opened:
        entry = float(t.get("entry_price") or 0)
        out += [f"{t.get('side')} {int(t.get('lots') or 1)} lot at ${entry:,.2f}",
                f"Stop: ${float(t.get('stop_price') or 0):,.2f} - Target: ${float(t.get('target_price') or 0):,.2f}"]
        if last_px:
            try:
                gross, fee, net = _pnl(t, last_px)
                net += float(t.get("partial_pnl_usd") or 0)
                money = f"₹{net * rate:+,.0f}" if rate else f"${net:+,.2f}"
                out.append(f"Live ${last_px:,.2f} - Net {money} (fees included)")
            except Exception:                             # noqa: BLE001
                pass
    today = now.date()
    td = [t for t in state.get("trades", []) if t.get("entry_time")
          and pd.Timestamp(t["entry_time"]).tz_convert(signals.IST).date() == today]
    closed = [t for t in td if t.get("status") == "CLOSED"]
    wins = sum(1 for t in closed if float(t.get("pnl_usd") or 0) > 0)
    out += ["", "TRADING", f"Mode: {s.get('window_lane')} - {s.get('interval')} candles",
            f"Today: {len(td)} opened, {len(closed)} closed ({wins} win, {len(closed) - wins} loss)",
            f"Last update: {_fmt_ist(state.get('last_run_utc'))}"]
    if state.get("last_error"):
        out.append(f"Last error: {state['last_error']}")
    out += ["", "Send any message here to see this again."]
    return "\n".join(out)


def notify_changes(s, prior, state):
    """Send one phone message for each trade that opened or closed in this cycle.

    `prior` maps a trade key to its status before the cycle. Nothing is sent when no topic is
    saved. A failed message is logged and never breaks the trading cycle.
    """
    send = _notifier(s)
    if send is None:
        return 0
    rate = _usd_inr(s)
    _env_key = str(os.environ.get("DELTA_API_KEY") or "").strip()
    _env_sec = str(os.environ.get("DELTA_API_SECRET") or "").strip()
    _env_on = bool(_env_key and _env_sec)
    _dkey = _env_key if _env_on else str(s.get("delta_api_key") or "").strip()
    _dsec = _env_sec if _env_on else str(s.get("delta_api_secret") or "").strip()
    _denv = (str(os.environ.get("DELTA_ENV") or "demo").strip().lower() if _env_on
             else str(s.get("delta_env") or "demo"))
    delta_on = bool(s.get("delta_enabled")) and bool(_dkey and _dsec)
    delta_label = "LIVE (real money)" if _denv == "live" else "Demo (fake money)"
    sent = 0
    for t in state.get("trades", []):
        was = prior.get(t.get("uid") or t["id"])
        was_status, was_partial = was if isinstance(was, tuple) else (was, False)
        partial_now = bool(t.get("partial_done"))
        if was_status == t.get("status") and not (t.get("status") == "OPEN" and partial_now and not was_partial):
            continue
        side = str(t.get("side") or "")
        try:
            if t.get("status") == "OPEN" and was_status == "OPEN" and partial_now and not was_partial:
                pct_close = float(t.get("partial_tp_pct") or 0)
                ppx = float(t.get("partial_exit_price") or 0)
                pnet = float(t.get("partial_pnl_usd") or 0)
                money = f"₹{pnet * rate:+,.0f}" if rate else f"${pnet:+,.2f}"
                body = (f"1:1 target hit at ${ppx:,.2f}: close {pct_close:g}% of the lot now.\n"
                        f"Booked: {money}" + (f" (${pnet:+,.2f})" if rate else "") + "\n"
                        f"The rest ({100 - pct_close:g}%) runs to ${float(t.get('target_price') or 0):,.2f}.\n"
                        f"Stop moved to ${float(t.get('stop_price') or 0):,.2f} (entry ${float(t.get('entry_price') or 0):,.2f}): "
                        "at this stop the whole trade still ends at zero or a small profit after all fees.\n"
                        + (f"Voroa does this on Delta {delta_label} by itself now.\n"
                           f"If you also hold the trade by hand elsewhere: close {pct_close:g}% of the position "
                           f"and move the stop of the rest to ${float(t.get('stop_price') or 0):,.2f}."
                           if delta_on else
                           f"On Delta: close {pct_close:g}% of the position and move the stop of the rest to "
                           f"${float(t.get('stop_price') or 0):,.2f}."))
                send(f"{side} 1:1 hit: " + (f"Voroa closes {pct_close:g}% and moves the stop" if delta_on
                                             else f"close {pct_close:g}% now"),
                     body, priority=5, tags=["moneybag"])
            elif t.get("status") == "OPEN":
                lots = int(t.get("lots") or 1)
                entry = float(t.get("entry_price") or 0)
                level = float(t.get("level_price") or 0)
                rupees = rate * entry * float(t.get("qty") or 0) if rate else 0.0
                stop_px, target_px = t.get("stop_price"), t.get("target_price")
                body = (f"Entry ${entry:,.2f} · level ${level:,.2f}\n"
                        f"{lots} lot (0.001 BTC each)" + (f" · about ₹{rupees:,.0f}" if rupees else "") + "\n"
                        + (f"Stop ${float(stop_px):,.2f} · target ${float(target_px):,.2f}"
                           f" ({float(t.get('tp_rr') or 1):g}:1)\n" if stop_px and target_px else "")
                        + (f"Voroa sends this order to Delta {delta_label} now (entry, stop and target).\n"
                           if delta_on else f"Place this in Delta: {side}, {lots} lot.\n")
                        + "It closes at 11:00 pm IST, at the stop, at the target, or on the opposite signal.")
                send(f"{side} now: {lots} lot at ${entry:,.0f}", body,
                                      priority=5, tags=["rotating_light"])
            elif t.get("status") == "CLOSED" and was == "OPEN":
                net = float(t.get("pnl_usd") or 0)
                exit_px = float(t.get("exit_price") or 0)
                money = f"₹{net * rate:+,.0f}" if rate else f"${net:+,.2f}"
                body = (f"Exit ${exit_px:,.2f} · {_friendly_reason(t.get('exit_reason'))}\n"
                        f"Net after fees: {money}" + (f" (${net:+,.2f})" if rate else "")
                        + (" · includes the part booked at 1:1" if t.get("partial_done") else "") + "\n"
                        + (f"Voroa closes (or has closed) the position on Delta {delta_label} by itself."
                           if delta_on else "Close the position in Delta if you still hold it."))
                send(f"{side} closed: {money}", body,
                                      priority=4, tags=["white_check_mark"])
            else:
                continue
            sent += 1
        except Exception as exc:                          # noqa: BLE001 - one bad message must not stop trading
            print(f"[notify] {type(exc).__name__}: {exc}", flush=True)
    return sent


def run_cycle(store):
    """One worker pass. Never raises; errors are logged and stored in the state."""
    try:
        s = merge_settings(store.read("settings"))
        state = store.read("state") or new_state(s)
    except Exception as exc:                              # storage unreachable: do nothing, do not overwrite
        print(f"[worker] storage read failed: {exc}", flush=True)
        return False
    prev_candle = state.get("last_candle_time")
    prior = {t.get("uid") or t["id"]: (t.get("status"), bool(t.get("partial_done")))
             for t in (state.get("trades") or [])}
    try:
        df, source, quote, _ = providers.fetch_candles(s["interval"], int(s["bars"]), s["allow_usd_fallback"],
                                                      s["provider"], s["provider_fallback"])
        closed, _ = signals.closed_only(df, s["interval"])
        df_1h = None
        if s.get("trend_filter_1h", True):
            try:
                h1_raw, _s1, _q1, _e1 = providers.fetch_candles(
                    "1h", 300, s["allow_usd_fallback"], s["provider"], s["provider_fallback"])
                df_1h, _ = signals.closed_only(h1_raw, "1h")
            except Exception as exc:                       # noqa: BLE001 - the 5m candles still give the same 1h closes
                print(f"[worker] 1h trend candles failed, resampling the 5m candles: {exc}", flush=True)
        _, levels, events = signals.run_study(closed, signals.params_from(s), s["interval"])
        events = filter_trend_events(events, closed, s, df_1h)
        state = process(state, s, closed, events, source, quote, levels=levels)
    except Exception as exc:                              # noqa: BLE001
        state["last_error"] = f"{type(exc).__name__}: {exc}"
        state["last_run_utc"] = pd.Timestamp.now(tz="UTC").isoformat()
        print("[worker] cycle failed:\n" + traceback.format_exc(), flush=True)
    # Remember the latest signal for status replies, and mark every new signal for one message.
    new_sigs = []

    def _sig_info(ev):
        ev_side = int(side_for_event(ev) or 0)
        ev_close = (pd.Timestamp(ev["event_close_time"]) if "event_close_time" in ev
                    else pd.Timestamp(ev["event_time"]) + pd.Timedelta(minutes=INTERVAL_MIN[s["interval"]]))
        return {"side": SIDE_LABEL.get(ev_side, "none"), "side_num": ev_side,
                "level_id": int(ev.get("level_id") or 0),
                "level_price": float(ev["level_price"]), "signal_time": ev_close.isoformat(),
                "event_time": pd.Timestamp(ev["event_time"]).isoformat(),
                "event_price": float(ev["event_price"]),
                "key": f"{pd.Timestamp(ev['event_time']).isoformat()}|{ev_side}|{float(ev['level_price'])}"}
    try:
        ls_pick, _why_pick = pick_force_event(events, pd.Timestamp.now(tz=signals.IST).date())
        if ls_pick is None:
            state["last_signal"] = None
        else:
            info = _sig_info(ls_pick)
            state["last_signal"] = info
        # Every signal made after the last processed candle, not only the newest one of the day.
        if events is not None and len(events):
            fresh_ev = events[pd.to_numeric(events["signal_side"], errors="coerce").fillna(0) != 0].copy()
            if prev_candle:
                fresh_ev = fresh_ev[pd.to_datetime(fresh_ev["event_time"], utc=True) > pd.Timestamp(prev_candle)]
            sent_keys = list(state.get("notify_signal_keys") or [])
            baseline = state.get("notify_last_signal_key") is None and not sent_keys
            for _, ev in fresh_ev.sort_values("event_time").iterrows():
                ev_info = _sig_info(ev)
                if ev_info["key"] in sent_keys:
                    continue
                sent_keys.append(ev_info["key"])
                if not baseline:                              # first run only sets the baseline
                    new_sigs.append(ev_info)
            state["notify_signal_keys"] = sent_keys[-50:]
        if ls_pick is not None:
            state["notify_last_signal_key"] = info["key"]
    except Exception as exc:                              # noqa: BLE001
        print(f"[notify] signal check failed: {type(exc).__name__}: {exc}", flush=True)
    try:
        fresh = store.read("state")
        if fresh:
            state = _merge_foreign(state, fresh)
        store.write("state", state)
    except Exception as exc:                              # noqa: BLE001
        print(f"[worker] storage write failed: {exc}", flush=True)
        return False
    try:
        notify_changes(s, prior, state)
    except Exception as exc:                              # noqa: BLE001 - never break the cycle for a message
        print(f"[notify] {type(exc).__name__}: {exc}", flush=True)
    if new_sigs:
        try:
            send = _notifier(s)
            if send is not None:
                for new_sig in new_sigs:
                    title, body = signal_message(state, s, new_sig)
                    send(title, body, priority=5, tags=["bell"])
        except Exception as exc:                          # noqa: BLE001
            print(f"[notify] signal message failed: {type(exc).__name__}: {exc}", flush=True)
    return state["last_error"] is None


# ---------- dashboard helpers ----------

def trades_df(state, mode="All"):
    df = pd.DataFrame(state.get("trades", []))
    if df.empty:
        return df
    for col in ("exit_time", "exit_price", "exit_reason", "bars_held", "pnl_usd", "gross_pnl_usd", "fee_usd",
                "future_high_excursion_pct", "future_low_excursion_pct", "trigger", "uid",
                "first_target_price", "partial_exit_price", "partial_exit_time", "partial_pnl_usd",
                "partial_gross_usd", "partial_fee_usd"):
        if col not in df:
            df[col] = None
    for col in ("exit_price", "bars_held", "pnl_usd", "gross_pnl_usd", "fee_usd",
                "future_high_excursion_pct", "future_low_excursion_pct",
                "first_target_price", "partial_exit_price", "partial_pnl_usd",
                "partial_gross_usd", "partial_fee_usd"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("entry_time", "exit_time", "level_time", "event_open_time"):
        if col in df:
            df[col] = pd.to_datetime(df[col], utc=True, errors="coerce", format="ISO8601")
    return df if mode == "All" else df[df["mode"] == mode].reset_index(drop=True)


def account_summary(state, mode="All", live_price=None):
    df = trades_df(state, mode)
    initial = float(state.get("initial_balance", 5000.0))
    out = dict(initial=initial, realized=0.0, unrealized=0.0, open=0, closed=0, wins=0, win_rate=None,
               balance=initial, equity=initial, curve=pd.DataFrame({"time": [], "balance": []}))
    if df.empty:
        return out
    closed = df[df["status"] == "CLOSED"].sort_values("exit_time")
    opened = df[df["status"] == "OPEN"]
    out["closed"], out["open"] = len(closed), len(opened)
    if len(closed):
        out["realized"] = float(closed["pnl_usd"].sum())
        out["wins"] = int((closed["pnl_usd"] > 0).sum())
        out["win_rate"] = out["wins"] / len(closed) * 100
        out["curve"] = pd.DataFrame({"time": closed["exit_time"], "balance": initial + closed["pnl_usd"].cumsum()})
    if len(opened) and "partial_pnl_usd" in opened:
        out["realized"] += float(pd.to_numeric(opened["partial_pnl_usd"], errors="coerce").fillna(0).sum())
    if live_price and len(opened):
        out["unrealized"] = float((opened["qty"] * (live_price - opened["entry_price"]) * opened["side_num"]).sum())
    out["balance"] = initial + out["realized"]
    out["equity"] = out["balance"] + out["unrealized"]
    return out
