"""Live end-to-end test: real candles -> real study -> the exact functions the page and the worker call."""
import sys
sys.path.insert(0, "/workspace/chats/33d961658b15664da7d0d163/scratch-repo")
import pandas as pd
import providers, signals, engine

ROWS = []


def chk(name, ok, extra=""):
    ROWS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{extra}]" if extra != "" else ""))


S = engine.merge_settings({})
S["entry_at_level"] = False         # these checks cover the signal rules; the level-candle entry
                                    # has its own block at the end of the file
S["window_lane"] = "RUNNING"
IV = pd.Timedelta(minutes=signals.INTERVAL_MIN[S["interval"]])
LABEL = {1: "BUY", -1: "SELL", 0: "none"}

# ---------------------------------------------------------------- live data + study
raw, source, quote, _ = providers.fetch_candles(S["interval"], 500, allow_usd=True)
closed, _forming = signals.closed_only(raw, S["interval"])
dfi, _levels, events = signals.run_study(closed, signals.params_from(S), S["interval"])
latest_open = closed["open_time"].iloc[-1]
d = events[events["signal_side"] != 0]
chk("study is sorted oldest -> newest", events["event_time"].is_monotonic_increasing,
    f"{len(events)} events from {source}")
chk("there is at least one defined signal", not d.empty)
chk("the signal-age setting is gone", "max_signal_age_bars" not in S)
newest = d.sort_values("event_time").iloc[-1]
chk("newest signal is the last row by candle close", newest["event_time"] == d["event_time"].max())
chk("every defined signal has a Bullish/Bearish origin",
    all(engine.side_from_origin(o) in (-1, 1) for o in d["origin_direction"]))
chk("every defined signal has a usable trade direction under the v26 rule",
    all(engine.side_for_event(r) in (-1, 1) for _, r in d.iterrows()))
print(f"     live: newest defined signal = {LABEL[engine.side_for_event(newest)]} "
      f"({newest['pattern'].replace(' (candidate)', '')}) "
      f"from level {newest['level_price']:,.1f} origin {newest['origin_direction']} "
      f"at {newest['event_time'].tz_convert('Asia/Kolkata'):%a %d %b %H:%M IST} · "
      f"{engine.signal_age(newest, latest_open, IV)} candle(s) old")

in_win = signals.in_trade_window(newest["event_time"] + IV)
why = engine.manual_entry_reason(engine.new_state(S), S, newest,
                                 engine.side_for_event(newest), latest_open, IV, quote)
level_today = engine.ist_date(newest["level_time"]) == engine.ist_date(latest_open)
chk("Force ignores the trading hours (your click is that consent), but still needs a level made today",
    (why is None) == level_today,
    f"{why or 'allowed'} · signal candle {'inside' if in_win else 'outside'} the window · "
    f"level {'today' if level_today else 'from an earlier day'}")
st_live = engine.new_state(S)
engine._consider(st_live, S, newest, latest_open, IV, source, quote)
chk("the worker takes the live signal only if its level is from today and its candle closed in the window",
    len(st_live["trades"]) == (1 if (in_win and level_today) else 0),
    st_live["signals"][-1]["action"] if st_live["signals"] else "no signal seen")

# ---------------------------------------------------------------- fixed sample, inside the window
BASE = pd.Timestamp("2026-11-24T15:15:00Z")          # Tue 20:45 IST


def mk(origin, pattern, side, minutes_ago=1, price=59000.0, base=BASE):
    return {"event_time": base - minutes_ago * IV,
            "pattern": pattern, "signal_side": side, "origin_direction": origin,
            "event_price": price, "level_invalidated": False,
            "level_time": base - (minutes_ago + 30) * IV, "level_price": 59139.8, "level_id": 12}


# v26 direction rule: a strong close trades its PATTERN's side (continuation); a rejection
# follows the level's origin. The plan is exactly the 13 live trades that lost: 11 of them were
# BUYs of a strong close below a Bullish-origin level, and those are SELLs under this rule.
bear = mk("Bearish", "Strong close above level (candidate)", 1)
chk("a strong close above a bearish-origin level is a BUY (the pattern's side)",
    engine.side_for_event(bear) == 1, engine.side_for_event(bear))
chk("Force allows a fresh signal on the rule's side",
    engine.manual_entry_reason(engine.new_state(S), S, bear, 1, BASE, IV, quote) is None)

st_b = engine.new_state(S)
engine._consider(st_b, S, bear, BASE, IV, "test", quote)
chk("worker buys a strong close above the level", [t["side"] for t in st_b["trades"]] == ["BUY"],
    [t["side"] for t in st_b["trades"]])

st_u = engine.new_state(S)
engine._consider(st_u, S, mk("Bullish", "Strong close below level (candidate)", -1), BASE, IV, "test", quote)
chk("worker sells a strong close below the level", [t["side"] for t in st_u["trades"]] == ["SELL"],
    [t["side"] for t in st_u["trades"]])

rej = mk("Bearish", "Bearish rejection (candidate)", -1)
chk("a rejection still follows the level's origin (Bearish -> SELL)",
    engine.side_for_event(rej) == -1, engine.side_for_event(rej))
chk("a rejection forced on the other side is refused",
    engine.manual_entry_reason(engine.new_state(S), S, rej, 1, BASE, IV, quote) is not None)
chk("a bare touch has no trade direction", engine.side_for_event(mk("Bullish", "Touch / no defined pattern", 0)) == 0)

# the gap filter is removed (v33): no distance check on the entry
chk("the gap filter settings are gone",
    "min_level_gap_pct" not in engine.merge_settings({})
    and "max_level_gap_pct" not in engine.merge_settings({}))
chk("saved old gap values are dropped",
    "min_level_gap_pct" not in engine.merge_settings({"min_level_gap_pct": 0.75, "max_level_gap_pct": 2.0, "pnl_fix_v1": True})
    and "max_level_gap_pct" not in engine.merge_settings({"min_level_gap_pct": 0.75, "max_level_gap_pct": 2.0, "pnl_fix_v1": True}))
chk("the final target defaults to 1.5R", engine.merge_settings({})["tp_rr"] == 1.5,
    engine.merge_settings({})["tp_rr"])
chk("the partial close defaults to 75% at 1:1", engine.merge_settings({})["partial_tp_pct"] == 75.0,
    engine.merge_settings({})["partial_tp_pct"])
chk("Thursday is skipped by default", engine.merge_settings({})["skip_thursday"] is True)
chk("the old-signal carry-in is off by default", engine.merge_settings({})["carry_in_signal"] is False)
chk("old saved carry-in and 1:1 target move to the new defaults once",
    engine.merge_settings({"carry_in_signal": True, "tp_rr": 1.0, "skip_thursday": False})
    | {"k": 1} == engine.merge_settings({"carry_in_signal": True, "tp_rr": 1.0, "skip_thursday": False}) | {"k": 1}
    and engine.merge_settings({"carry_in_signal": True, "tp_rr": 1.0})["carry_in_signal"] is False
    and engine.merge_settings({"carry_in_signal": True, "tp_rr": 1.0})["tp_rr"] == 1.5
    and engine.merge_settings({"skip_thursday": False})["skip_thursday"] is True)
st_close = engine.new_state(S)
engine._consider(st_close, S, bear, BASE, IV, "test", quote)
chk("a 0.24% entry is taken (no gap filter)",
    len(st_close["trades"]) == 1, st_close["signals"][-1]["action"])
st_far = engine.new_state(S)
engine._consider(st_far, S, dict(bear, level_price=59000.0 / 1.025, event_price=59000.0), BASE, IV, "test", quote)
chk("a 2.50% entry is taken (no maximum distance)",
    len(st_far["trades"]) == 1, st_far["signals"][-1]["action"])

# ---------------------------------------------------------------- no signal-freshness rule
LATE = pd.Timestamp("2026-11-24T17:20:00Z")          # Tue 22:50 IST, near the end of the window
old = mk("Bearish", "Strong close above level (candidate)", 1, minutes_ago=45, base=LATE)
chk("the sample signal really is 45 candles old and still in-window",
    engine.signal_age(old, LATE, IV) == 45 and signals.in_trade_window(old["event_time"] + IV))
chk("Force ignores the signal's age entirely",
    engine.manual_entry_reason(engine.new_state(S), S, old, engine.side_for_event(old), LATE, IV, quote) is None)
st_o = engine.new_state(S)
engine._consider(st_o, S, old, LATE, IV, "test", quote)
chk("worker trades a 45-candle-old in-window signal", [t["side"] for t in st_o["trades"]] == ["BUY"],
    st_o["signals"][-1]["action"])

# ---------------------------------------------------------------- no repeat-direction rule
st_rep = engine.new_state(S)
engine._consider(st_rep, S, mk("Bearish", "Strong close above level (candidate)", 1, minutes_ago=6),
                 BASE, IV, "test", quote)
st_rep["trades"][0].update(status="CLOSED", exit_reason="REVERSED", exit_time=BASE.isoformat(), exit_price=58800.0)
engine._consider(st_rep, S, mk("Bearish", "Bearish rejection (candidate)", 1, minutes_ago=1),
                 BASE, IV, "test", quote)
chk("the same direction may be traded again after the last trade closed, on another new level",
    len(st_rep["trades"]) == 2 and st_rep["trades"][-1]["status"] == "OPEN",
    st_rep["signals"][-1]["action"])

# a level that already gave a closed trade is finished: wait for a signal from another new level
st_same = engine.new_state(S)
same_lv = mk("Bearish", "Strong close above level (candidate)", 1, minutes_ago=6)
engine._consider(st_same, S, same_lv, BASE, IV, "test", quote)
st_same["trades"][0].update(status="CLOSED", exit_reason="STOP", exit_time=BASE.isoformat(), exit_price=58800.0)
same_lv2 = dict(same_lv, event_time=BASE - 5 * IV, pattern="Bearish rejection (candidate)")
engine._consider(st_same, S, same_lv2, BASE, IV, "test", quote)
chk("a second signal from the same level after its trade closed is skipped",
    len(st_same["trades"]) == 1 and "another new level" in st_same["signals"][-1]["action"],
    st_same["signals"][-1]["action"])
engine._consider(st_same, S, mk("Bearish", "Bearish rejection (candidate)", 1, minutes_ago=1),
                 BASE, IV, "test", quote)
chk("a signal from another new level is traded after the old level's trade closed",
    len(st_same["trades"]) == 2 and st_same["trades"][-1]["status"] == "OPEN",
    st_same["signals"][-1]["action"])
st_keep = engine.new_state(S)
engine._consider(st_keep, S, mk("Bearish", "Strong close above level (candidate)", 1, minutes_ago=6),
                 BASE, IV, "test", quote)
engine._consider(st_keep, S, mk("Bullish", "Strong close below level (candidate)", -1, minutes_ago=5),
                 BASE, IV, "test", quote)
chk("an opposite signal from the same level still flips the open trade",
    len([t for t in st_keep["trades"] if t["status"] == "OPEN"]) == 1
    and st_keep["trades"][-1]["side"] == "SELL",
    st_keep["signals"][-1]["action"])

st_one = engine.new_state(S)
engine._consider(st_one, S, mk("Bearish", "Strong close above level (candidate)", 1, minutes_ago=8),
                 BASE, IV, "test", quote)
engine._consider(st_one, S, mk("Bearish", "Bearish rejection (candidate)", 1, minutes_ago=4),
                 BASE, IV, "test", quote)
chk("a same-direction signal keeps the single open position (no stacking)",
    len([t for t in st_one["trades"] if t["status"] == "OPEN"]) == 1, st_one["signals"][-1]["action"])
chk("Force keeps one position too",
    engine.manual_entry_reason(st_one, S, mk("Bearish", "Bearish rejection (candidate)", 1, minutes_ago=2),
                               -1, BASE, IV, quote) is not None)

# ---------------------------------------------------------------- flip on the opposite signal
st_f = engine.new_state(S)
engine._consider(st_f, S, mk("Bullish", "Strong close below level (candidate)", -1, minutes_ago=30),
                 BASE, IV, "test", quote)
engine._consider(st_f, S, bear, BASE, IV, "test", quote)
open_now = [t for t in st_f["trades"] if t["status"] == "OPEN"]
chk("open SELL is flipped to BUY by the newer strong close above",
    len(open_now) == 1 and open_now[0]["side"] == "BUY",
    f"trades={[(t['id'], t['side'], t['status']) for t in st_f['trades']]}")

# a position left over from the older build's removed TEST lane must flip like any other
st_legacy = engine.new_state(S)
engine._consider(st_legacy, S, mk("Bullish", "Strong close below level (candidate)", -1, minutes_ago=10),
                 BASE, IV, "test", quote)
st_legacy["trades"][0]["mode"] = "TEST"              # exactly what the previous build saved
chk("a TEST-lane carry-over does not block the opposite side",
    engine.manual_entry_reason(st_legacy, S, bear, 1, BASE, IV, quote) is None,
    engine.manual_entry_reason(st_legacy, S, bear, 1, BASE, IV, quote) or "allowed")
engine._consider(st_legacy, S, bear, BASE, IV, "test", quote)
open_now = [t for t in st_legacy["trades"] if t["status"] == "OPEN"]
chk("the opposite signal flips an older TEST-lane position instead of leaving two open",
    len(open_now) == 1 and open_now[0]["side"] == "BUY" and st_legacy["trades"][0]["exit_reason"] == "REVERSED",
    f"trades={[(t['id'], t['side'], t['status'], t.get('exit_reason')) for t in st_legacy['trades']]}")

st_stop = engine.new_state(S)
engine._consider(st_stop, S, mk("Bullish", "Strong close below level (candidate)", -1, minutes_ago=10),
                 BASE, IV, "test", quote)
st_stop["trades"][0]["mode"] = "TEST"
engine.process(st_stop, S, closed, events, source, quote)
_t0 = st_stop["trades"][0]
chk("an older TEST-lane trade is adopted by worker cycle, not killed by the removed test lane",
    _t0["mode"] == "WINDOW" and _t0.get("exit_reason") != "STOPPED",   # live candles can still reach the 23:00 close
    f"{_t0['mode']} / {_t0['status']} / {_t0.get('exit_reason')}")

# ---------------------------------------------------------------- the daily window cap comes from settings
chk("the cap setting exists and defaults to four", engine.max_window_trades(S) == 4, engine.max_window_trades(S))
S_cap = dict(S, max_window_trades=2)
st_cap = engine.new_state(S_cap)
engine._consider(st_cap, S_cap, mk("Bearish", "Strong close above level (candidate)", 1, minutes_ago=10),
                 BASE, IV, "test", quote)
engine._consider(st_cap, S_cap, mk("Bullish", "Strong close below level (candidate)", -1, minutes_ago=6),
                 BASE, IV, "test", quote)
chk("two automatic window trades in one IST day are allowed when the cap is 2", len(st_cap["trades"]) == 2,
    len(st_cap["trades"]))
third = mk("Bearish", "Strong close above level (candidate)", 1, minutes_ago=2)
engine._consider(st_cap, S_cap, third, BASE, IV, "test", quote)
chk("a third automatic window trade on the same IST day is refused by a cap of 2",
    len(st_cap["trades"]) == 2 and "window trades" in st_cap["signals"][-1]["action"],
    st_cap["signals"][-1]["action"])
chk("Force is not stopped by the cap",
    engine.manual_entry_reason(st_cap, S_cap, third, engine.side_for_event(third), BASE, IV, quote) is None)

st_force = engine.new_state(S_cap)
st_force["trades"] = [dict(t) for t in st_cap["trades"]]
st_force["next_id"] = 9
st_force["trades"].append(engine.build_trade(
    9, S_cap, -1, third["pattern"], "Bearish", False, pd.Timestamp(third["level_time"]).isoformat(),
    third["level_price"], BASE.isoformat(), BASE.isoformat(), 59000.0, "test", "WINDOW", "manual"))
chk("a forced trade does not use up the cap",
    engine.auto_trades_on(st_force, engine.ist_date(BASE)) == 2,
    engine.auto_trades_on(st_force, engine.ist_date(BASE)))

# ---------------------------------------------------------------- off-hours session count (from the session start)
_sess_start = "2026-12-22T02:48:00+00:00"             # 08:18 IST
st_sess = {"trades": [
    {"entry_time": "2026-12-22T01:40:00+00:00", "trigger": "force-hours"},   # 07:10 IST: earlier session
    {"entry_time": "2026-12-21T20:00:00+00:00", "trigger": "force-hours"},   # 01:30 IST: earlier session
    {"entry_time": "2026-12-22T02:48:00+00:00", "trigger": "force-hours"},   # the session start itself
    {"entry_time": "2026-12-22T10:00:00+00:00", "trigger": "manual"},        # Force button during the session
    {"entry_time": "2026-12-22T14:10:00+00:00", "trigger": "auto"},          # 19:40 IST evening window
    {"entry_time": "2026-12-23T03:00:00+00:00", "trigger": "force-hours"},   # after midnight IST
]}
chk("the session count includes every trade from the session start, whatever opened it, across midnight",
    len(engine.force_session_trades(st_sess, _sess_start)) == 4,
    len(engine.force_session_trades(st_sess, _sess_start)))
chk("trades from before the session start are not counted",
    all(pd.Timestamp(t["entry_time"]) >= pd.Timestamp(_sess_start)
        for t in engine.force_session_trades(st_sess, _sess_start)))
chk("a session without a start time counts no trades", not engine.force_session_trades(st_sess, None))

next_base = BASE + pd.Timedelta(days=1)              # Wed 20:45 IST
st_next = engine.new_state(S_cap)
st_next["trades"] = [dict(t) for t in st_cap["trades"]]
st_next["next_id"] = 9
engine._consider(st_next, S_cap, mk("Bearish", "Strong close above level (candidate)", 1, base=next_base),
                 next_base, IV, "test", quote)
chk("the cap resets on the next IST day", len(st_next["trades"]) == 3, len(st_next["trades"]))

st_four = engine.new_state(S)
for n, side in enumerate((1, -1, 1, -1)):
    pattern = ("Strong close above level (candidate)" if side > 0
               else "Strong close below level (candidate)")
    engine._consider(st_four, S, mk("Bullish", pattern, side, minutes_ago=20 - 4 * n), BASE, IV, "test", quote)
chk("the default cap allows four automatic window trades a day", len(st_four["trades"]) == 4, len(st_four["trades"]))
engine._consider(st_four, S, mk("Bullish", "Strong close above level (candidate)", 1, minutes_ago=1),
                 BASE, IV, "test", quote)
chk("the fifth is refused with the default cap",
    len(st_four["trades"]) == 4 and "4 automatic window trades" in st_four["signals"][-1]["action"],
    st_four["signals"][-1]["action"])

S_unlim = dict(S, max_window_trades=0)
chk("0 in the daily window trades box means unlimited", engine.max_window_trades(S_unlim) == 0,
    engine.max_window_trades(S_unlim))
st_unlim = engine.new_state(S_unlim)
for n, side in enumerate((1, -1, 1, -1, 1, -1)):
    pattern = ("Strong close above level (candidate)" if side > 0
               else "Strong close below level (candidate)")
    engine._consider(st_unlim, S_unlim, mk("Bullish", pattern, side, minutes_ago=20 - 4 * n), BASE, IV, "test", quote)
chk("with 0, six automatic window trades in one IST day are allowed",
    len(st_unlim["trades"]) == 6, len(st_unlim["trades"]))

# ---------------------------------------------------------------- carry-in at the window's first cycle
NOW_T = pd.Timestamp("2026-11-24T14:00:00Z")         # Tue 19:30 IST, window just opened


def ctx(now=NOW_T, price=59000.0):
    idx = pd.date_range(now.floor("5min") - pd.Timedelta(minutes=25), periods=6, freq="5min", tz="UTC")
    return pd.DataFrame({"open_time": idx, "open": price, "high": price, "low": price, "close": price})


def ev_at(ts_iso, origin="Bullish", side=1):
    return {"event_time": pd.Timestamp(ts_iso), "pattern": "Strong close above level (candidate)",
            "signal_side": side, "origin_direction": origin, "event_price": 59000.0,
            "level_invalidated": False, "level_time": pd.Timestamp(ts_iso) - pd.Timedelta(hours=3),
            "level_price": 58950.0, "level_id": 3}


CLOSE_C = ctx()
SAME_DAY = pd.DataFrame([ev_at("2026-11-24T05:30:00Z")])      # Tue 11:00 IST, long before 19:00
S_carry = dict(S, carry_in_signal=True)
st_c = engine.new_state(S_carry)
engine._carry_in(st_c, S_carry, CLOSE_C, SAME_DAY, IV, "test", quote, NOW_T)
chk("with the carry-in ticked, the window's first cycle trades that day's earlier signal",
    len(st_c["trades"]) == 1 and "carried in" in st_c["signals"][-1]["action"],
    st_c["signals"][-1]["action"] if st_c["signals"] else "no signal seen")
chk("a carried-in trade is entered at the current price and still closes at 23:00 IST",
    bool(st_c["trades"]) and st_c["trades"][0]["entry_price"] == 59000.0
    and pd.Timestamp(st_c["trades"][0]["window_end"]) == pd.Timestamp("2026-11-24T17:30:00Z"),
    st_c["trades"][0].get("window_end") if st_c["trades"] else "no trade")
engine._carry_in(st_c, S_carry, CLOSE_C, SAME_DAY, IV, "test", quote, NOW_T)
chk("the carry-in never doubles up on the same day", len(st_c["trades"]) == 1, len(st_c["trades"]))

st_old = engine.new_state(S_carry)
engine._carry_in(st_old, S_carry, CLOSE_C, pd.DataFrame([ev_at("2026-11-23T05:30:00Z")]), IV, "test", quote, NOW_T)
chk("a signal from a previous day is not carried in", not st_old["trades"], len(st_old["trades"]))

S_nocarry = dict(S, carry_in_signal=False)
st_off = engine.new_state(S_nocarry)
engine._carry_in(st_off, S_nocarry, CLOSE_C, SAME_DAY, IV, "test", quote, NOW_T)
chk("unticking the carry-in leaves the window with pattern signals only", not st_off["trades"], len(st_off["trades"]))

st_nw = engine.new_state(S_carry)
engine._carry_in(st_nw, S_carry, CLOSE_C, SAME_DAY, IV, "test", quote, pd.Timestamp("2026-11-24T09:00:00Z"))
chk("the carry-in only works while the window is open", not st_nw["trades"], len(st_nw["trades"]))

# the gap filter is gone: a far carry-in entry is now taken too
far_ev = dict(ev_at("2026-11-24T08:30:00Z"), level_price=44085.0, event_price=44341.5)   # 0.58% at the signal
st_far = engine.new_state(S_carry)
engine._carry_in(st_far, S_carry, ctx(price=45796.5), pd.DataFrame([far_ev]), IV, "test", quote, NOW_T)
chk("the carry-in trades even when the current price is far past the level (3.88%)",
    len(st_far["trades"]) == 1, st_far["signals"][-1]["action"] if st_far["signals"] else "no signal seen")
st_near = engine.new_state(S_carry)
engine._carry_in(st_near, S_carry, ctx(price=44500.0), pd.DataFrame([far_ev]), IV, "test", quote, NOW_T)
chk("the carry-in trades when the entry is 0.94% past the level and the signal was 0.58%",
    len(st_near["trades"]) == 1, st_near["signals"][-1]["action"] if st_near["signals"] else "none")

# Thursday is skipped by default: a signal that closes on Thursday 20:45 IST is not traded
BASE_THU = pd.Timestamp("2026-11-26T15:15:00Z")
chk("the Thursday sample really is a Thursday 20:45 IST candle",
    pd.Timestamp(BASE_THU).tz_convert("Asia/Kolkata").weekday() == 3
    and signals.in_trade_window(BASE_THU))
st_thu = engine.new_state(S)
engine._consider(st_thu, S, mk("Bearish", "Strong close above level (candidate)", 1, base=BASE_THU),
                 BASE_THU, IV, "test", quote)
chk("no new trade is opened on Thursday with the default skip",
    not st_thu["trades"] and "outside" in st_thu["signals"][-1]["action"],
    st_thu["signals"][-1]["action"])
st_thu_no = engine.new_state(dict(S, skip_thursday=False))
engine._consider(st_thu_no, dict(S, skip_thursday=False),
                 mk("Bearish", "Strong close above level (candidate)", 1, base=BASE_THU), BASE_THU, IV, "test", quote)
chk("Thursday still trades when the skip is unticked", len(st_thu_no["trades"]) == 1,
    st_thu_no["signals"][-1]["action"])

# ---------------------------------------------------------------- partial close at 1:1, rest runs to 1.5R
def ptrade(highs, lows, fee=0.0):
    st = dict(S, fee_pct=fee)
    idx = pd.date_range("2026-11-24T09:00:00Z", periods=len(highs), freq="5min", tz="UTC")
    f = pd.DataFrame({"open_time": idx, "open": [100.0] * len(highs), "high": highs,
                      "low": lows, "close": [100.0] * len(highs)})
    t = engine.build_trade(1, st, 1, "Strong close above level (candidate)", "Bearish", False,
                           idx[0].isoformat(), 100.0, idx[0].isoformat(), (idx[0] + IV).isoformat(),
                           100.0, "Delta Exchange India (BTCUSD perp)", "WINDOW", "auto",
                           stop_price=98.0, target_price=103.0)
    t["window_end"] = None
    stt = engine.new_state(st)
    stt["trades"].append(t)
    engine._process_exits(stt, f, IV)
    return t

tp = ptrade([100.5, 102.5, 101.0], [99.5, 99.0, 100.2])
chk("the trade carries a 1:1 first target and a 1.5R final target",
    tp.get("first_target_price") == 102.0 and tp.get("target_price") == 103.0 and tp.get("partial_tp_pct") == 75.0,
    f"first {tp.get('first_target_price')} final {tp.get('target_price')}")
chk("at 1:1 it closes 75% of the lot and keeps the other 25% open",
    tp.get("partial_done") is True and abs(tp.get("partial_exit_price") - 102.0) < 1e-9
    and abs(tp.get("partial_qty") - 0.00075) < 1e-12 and abs(tp.get("qty") - 0.00025) < 1e-12
    and tp["status"] == "OPEN",
    f"partial qty {tp.get('partial_qty')} rest {tp.get('qty')} status {tp['status']}")
chk("the stop of the rest moves to the entry price",
    abs(float(tp.get("stop_price") or 0) - 100.0) < 1e-9, tp.get("stop_price"))
engine.close_trade(tp, 100.0, "STOP", (pd.Timestamp("2026-11-24T09:35:00Z")).isoformat())
chk("if the rest stops at the entry, the saved result is the booked 75% (+0.75R)",
    abs(float(tp["r_multiple"]) - 0.75) < 1e-6, tp.get("r_multiple"))

tq = ptrade([100.5, 104.0], [99.5, 99.0])
chk("the rest closes at the 1.5R target on the same candle it reaches 103",
    tq["status"] == "CLOSED" and tq["exit_reason"] == "TARGET" and abs(tq["exit_price"] - 103.0) < 1e-9
    and abs(float(tq["r_multiple"]) - 1.125) < 1e-6,
    f"{tq.get('exit_reason')} @ {tq.get('exit_price')} R {tq.get('r_multiple')}")
tq0 = ptrade([100.5, 102.5], [99.5, 99.0], fee=0.059)
chk("fees are charged on both the closed part and the rest",
    tq0.get("partial_fee_usd", 0) > 0 and tq0["status"] == "OPEN", tq0.get("partial_fee_usd"))

# ---------------------------------------------------------------- Force guards that still hold
chk("Force refuses without an origin",
    engine.manual_entry_reason(engine.new_state(S), S, mk("Unknown", "Touch / no defined pattern", 1), 0,
                               BASE, IV, quote) is not None)
S_stop = dict(S, window_lane="STOPPED")
chk("Force refuses when trading is stopped",
    engine.manual_entry_reason(engine.new_state(S_stop), S_stop, bear, -1, BASE, IV, quote) is not None)
S_filter = dict(S, allowed_origins="Bullish")
chk("Force still obeys the origin filter",
    engine.manual_entry_reason(engine.new_state(S_filter), S_filter, bear, -1, BASE, IV, quote) is not None)

# ---------------------------------------------------------------- exits: flip, stop, window end
def candles(closes, start=pd.Timestamp("2026-11-24T09:00:00Z")):
    idx = pd.date_range(start, periods=len(closes), freq="5min", tz="UTC")
    return pd.DataFrame({"open_time": idx, "open": closes, "high": closes, "low": closes, "close": closes})


def trade_exit(closes, side=1, entry_idx=0, entry_price=100.0, window_end=None, trigger="auto"):
    """Build a trade entered at candle `entry_idx` and run the real exit pass over it."""
    f = candles(closes)
    t = engine.build_trade(1, S, side, "Bullish rejection (candidate)" if side > 0 else "Bearish rejection (candidate)",
                           "Bullish" if side > 0 else "Bearish", False, f["open_time"].iloc[0].isoformat(), 100.0,
                           f["open_time"].iloc[entry_idx].isoformat(),
                           (f["open_time"].iloc[entry_idx] + IV).isoformat(), entry_price, "test", "WINDOW",
                           trigger)
    t["window_end"] = window_end
    st = engine.new_state(S)
    st["trades"].append(t)
    engine._process_exits(st, f, IV)
    return t


t = trade_exit([100.0, 101.0, 99.0, 102.0, 95.0])
chk("a trade with no exit signal keeps running (no moving-average exit)", t["status"] == "OPEN",
    t.get("exit_reason") or "open")

closes = [100.0] * 49 + [123.0]
wend = (pd.Timestamp("2026-11-24T09:00:00Z") + 50 * IV).isoformat()
t = trade_exit(closes, window_end=wend)
chk("a position is closed at the 23:00 IST window end",
    t["exit_reason"] == "WINDOW_END" and abs(t["exit_price"] - 123.0) < 1e-9,
    f"{t.get('exit_reason')} @ {t.get('exit_price')}")

f = candles([100.0, 101.0, 102.0, 103.0])
st_stopx = engine.new_state(S)
st_stopx["trades"].append(engine.build_trade(
    1, S, 1, "Bullish rejection (candidate)", "Bullish", False, f["open_time"].iloc[0].isoformat(), 100.0,
    f["open_time"].iloc[0].isoformat(), (f["open_time"].iloc[0] + IV).isoformat(), 100.0, "test", "WINDOW"))
st_stopx["trades"][0]["window_end"] = None
engine.process(st_stopx, dict(S, window_lane="STOPPED"), f, pd.DataFrame(), "test", quote,
               now=pd.Timestamp("2026-11-24T10:00:00Z"))
_tx = st_stopx["trades"][0]
chk("Stop closes the open trade at the latest price",
    _tx["exit_reason"] == "STOPPED" and abs(_tx["exit_price"] - 103.0) < 1e-9,
    f"{_tx.get('exit_reason')} @ {_tx.get('exit_price')}")

# ---------------------------------------------------------------- fixed-size lots (Delta: 1 lot = 0.001 BTC)
DELTA_SRC = "Delta Exchange India (BTCUSD perp)"


def _trade(sid, settings, src, price=59000.0):
    return engine.build_trade(sid, settings, 1, "Touch / no defined pattern", "Bullish", False,
                              "2026-11-24T14:35:00+00:00", price, "2026-11-24T15:05:00+00:00",
                              "2026-11-24T15:10:00+00:00", price, src, "WINDOW")


bt = _trade(1, S, DELTA_SRC)
chk("Delta data trades the lot quantity, not the USD notional (default 1 lot)",
    bt["lots"] == 1 and abs(bt["qty"] - 0.001) < 1e-15,
    f"lots={bt['lots']} qty={bt['qty']} notional=${bt['lot_usd']:,.2f}")
chk("the simulated fee follows the lot notional (0.001 BTC x price)",
    abs(bt["lot_usd"] - 0.001 * 59000) < 1e-9 and abs(bt["contract_size"] - 0.001) < 1e-15,
    f"${bt['lot_usd']:,.2f}")
bt2 = _trade(2, dict(S, size_lots=10), DELTA_SRC)
chk("10 lots is 0.01 BTC on Delta",
    bt2["lots"] == 10 and abs(bt2["qty"] - 0.01) < 1e-15 and abs(bt2["lot_usd"] - 590.0) < 1e-9,
    f"lots={bt2['lots']} qty={bt2['qty']} notional=${bt2['lot_usd']:,.2f}")
bt3 = _trade(3, dict(S, lot_usd=500.0), DELTA_SRC)
chk("the USD figure is ignored on Delta data",
    bt3["lots"] == 1 and abs(bt3["lot_usd"] - 59.0) < 1e-9,
    f"lots={bt3['lots']} notional=${bt3['lot_usd']:,.2f}")
bt4 = _trade(4, S, "Binance Spot (data-api.binance.vision)")
chk("other providers keep the USD-notional sizing",
    bt4["lots"] is None and abs(bt4["qty"] - 20.0 / 59000.0) < 1e-15,
    f"qty={bt4['qty']:.8f} lots={bt4['lots']}")

# ---------------------------------------------------------------- INR display + auto capturer
_rate = providers.usd_inr_rate()
chk("a USD->INR rate is available for the rupee display", _rate > 20, f"₹{_rate:,.2f} per $1")
q_rate, q_source, q_when = providers.usd_inr_quote()
chk("the auto capturer returns (rate, source, captured-at) in one call",
    q_rate > 20 and isinstance(q_source, str) and bool(q_source)
    and abs((pd.Timestamp.now(tz="UTC") - pd.Timestamp(q_when)).total_seconds()) < 300,
    f"₹{q_rate:,.2f} from {q_source} at {q_when}")
chk("the INR rate defaults to the auto-captured rate (0 = auto, a saved value pins it)",
    float(engine.merge_settings({}).get("usd_inr", -1)) == 0.0, engine.merge_settings({}).get("usd_inr"))
chk("a reset can start from any balance, independent of the saved settings",
    abs(engine.new_state({**engine.merge_settings({}), "initial_balance": 123456.78})["initial_balance"]
        - 123456.78) < 1e-9,
    f"{engine.new_state({**engine.merge_settings({}), 'initial_balance': 123456.78})['initial_balance']:,.2f}")

# ---------------------------------------------------------------- entry at the level candle
SL = dict(S, entry_at_level=True)
lv_closes = [101.0, 100.5, 100.0, 99.5, 99.0, 98.5]          # Tue 19:30-20:00 IST
lv_start = pd.Timestamp("2026-11-24T14:00:00Z")
lvf = candles(lv_closes, start=lv_start)
lv_level = {"time": lv_start + 2 * IV, "price": 100.5, "direction": "Bearish"}    # 19:40 IST
st_lv = engine.new_state(SL)
engine._level_entries(st_lv, SL, [lv_level], lvf, lvf["open_time"].iloc[-1], lv_start, IV, "test", quote)
lvt = st_lv["trades"][0] if st_lv["trades"] else {}
chk("a new level opens a trade at once, at the level price, on the level's side",
    len(st_lv["trades"]) == 1 and lvt.get("side") == "SELL" and abs(lvt.get("entry_price", 0) - 100.5) < 1e-9,
    f"{lvt.get('side')} @ {lvt.get('entry_price')} · level {lv_level['price']} {lv_level['direction']}")
chk("the level entry is timed at the level candle's close",
    lvt.get("entry_time") == (lv_start + 3 * IV).isoformat(), lvt.get("entry_time"))
chk("the level entry carries the structure stop and the final target",
    lvt.get("stop_price") is not None and lvt.get("target_price") is not None,
    f"stop {lvt.get('stop_price')} target {lvt.get('target_price')}")
chk("no signal, no pattern on a level entry",
    lvt.get("pattern") == "Level candle (no signal)", lvt.get("pattern"))
st_old = engine.new_state(SL)
engine._level_entries(st_old, SL, [lv_level], lvf, lvf["open_time"].iloc[-1], lv_start + 3 * IV, IV, "test", quote)
chk("a level older than the last cycle is not traded again", not st_old["trades"], len(st_old["trades"]))
st_far = engine.new_state(SL)
late_level = {"time": pd.Timestamp("2026-11-24T18:00:00Z"), "price": 100.5, "direction": "Bullish"}
engine._level_entries(st_far, SL, [late_level], lvf, lvf["open_time"].iloc[-1], lv_start, IV, "test", quote)
chk("a level made outside Tue-Thu 19:00-23:00 IST is not traded", not st_far["trades"], len(st_far["trades"]))
st_nosig = engine.new_state(SL)
engine._consider(st_nosig, SL, newest, latest_open, IV, source, quote)
chk("in level mode a later signal opens no second trade",
    not st_nosig["trades"] and st_nosig["signals"][-1]["action"].startswith("SKIPPED"),
    st_nosig["signals"][-1]["action"] if st_nosig["signals"] else "no signal seen")

# ---------------------------------------------------------------- previous-structure stop: last N candles' extreme
_idx = pd.date_range("2026-11-24T09:00:00Z", periods=40, freq="5min", tz="UTC")
_lows = [100.0] * 40
_lows[5], _lows[25], _lows[30] = 80.0, 95.0, 99.0       # old deep swing, recent leg low, entry candle low
_highs = [100.0] * 40
_highs[5], _highs[27], _highs[30] = 130.0, 106.0, 100.5
_sf = pd.DataFrame({"open_time": _idx, "open": [100.0] * 40, "high": _highs, "low": _lows,
                    "close": [100.0] * 40})
_bs, _bt = engine.stop_and_target(_sf, 100.0, _idx[30], 1, S)
chk("BUY stop = lowest low of the last 10 candles up to the entry candle (not an older deeper swing)",
    _bs == 95.0 and _bt == 107.5, f"stop {_bs} target {_bt}")
_ss, _st = engine.stop_and_target(_sf, 100.0, _idx[30], -1, S)
chk("SELL stop = highest high of the last 10 candles up to the entry candle",
    _ss == 106.0 and _st == 91.0, f"stop {_ss} target {_st}")
_s2, _t2 = engine.stop_and_target(_sf, 100.0, _idx[30], 1, dict(S, swing_lookback=2))
chk("a smaller structure lookback uses only the last N candles", _s2 == 99.0,
    f"stop {_s2} target {_t2}")
chk("a BUY stop is always below the entry price and a SELL stop above it",
    _bs < 100.0 and _ss > 100.0, f"BUY {_bs} · SELL {_ss}")

# ---------------------------------------------------------------- final rules: 1h 20-EMA trend filter
chk("final rules are the defaults: 1h trend filter on, trail after 1:1 on (2 candles), target kept",
    bool(engine.DEFAULT_SETTINGS["trend_filter_1h"]) and bool(engine.DEFAULT_SETTINGS["trail_after_1r"])
    and int(engine.DEFAULT_SETTINGS["trail_candles"]) == 2 and bool(engine.DEFAULT_SETTINGS["trail_keep_target"]),
    f"trend={engine.DEFAULT_SETTINGS['trend_filter_1h']} trail={engine.DEFAULT_SETTINGS['trail_after_1r']}")

_h_idx = pd.date_range("2026-11-20T00:00:00Z", periods=40, freq="1h")
_up = [100.0 + i for i in range(40)]
_h_up = pd.DataFrame({"open_time": _h_idx, "open": _up, "high": _up, "low": _up, "close": _up})
_h_dn = pd.DataFrame({"open_time": _h_idx, "open": _up[::-1], "high": _up[::-1], "low": _up[::-1],
                      "close": _up[::-1]})
_t_idx = pd.date_range("2026-11-21T12:00:00Z", periods=6, freq="5min", tz="UTC")
_closed_t = pd.DataFrame({"open_time": _t_idx, "open": 139.0, "high": 139.0, "low": 139.0, "close": 139.0})
_closed_td = pd.DataFrame({"open_time": _t_idx, "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0})
_tr_up = engine.hourly_trend(_closed_t, _h_up, IV).iloc[-1]
_tr_dn = engine.hourly_trend(_closed_td, _h_dn, IV).iloc[-1]
_tr_none = engine.hourly_trend(_closed_t, None, IV).iloc[-1]
chk("the 1h trend reads above the 20-EMA in a rising market and below it in a falling one",
    _tr_up == 1 and _tr_dn == -1, f"up {_tr_up} down {_tr_dn}")
chk("with no 1h data the 5m candles are resampled to the hour (no clear trend on 6 candles)",
    _tr_none == 0, _tr_none)


def _tev(pattern, sd, origin, t):
    return {"event_time": t, "level_time": t, "level_price": 138.0, "event_price": 139.0, "pattern": pattern,
            "signal_side": sd, "origin_direction": origin, "level_invalidated": False}


_evs = pd.DataFrame([
    _tev("Strong close above level (candidate)", 1, "Bullish", _t_idx[-1]),    # BUY, with the uptrend
    _tev("Strong close below level (candidate)", -1, "Bearish", _t_idx[-1]),  # SELL, against the uptrend
    _tev("Bearish rejection (candidate)", -1, "Bullish", _t_idx[-1]),         # rejection traded BUY, with the trend
    _tev("Bearish rejection (candidate)", -1, "Bearish", _t_idx[-1]),         # rejection traded SELL, against
    _tev("Touch / no defined pattern", 0, "Bullish", _t_idx[-1]),             # bare touch: no signal
])
S_tr = dict(S, trend_filter_1h=True)
_kept = engine.filter_trend_events(_evs, _closed_t, S_tr, _h_up)
chk("above the 1h 20-EMA: BUY signals pass, SELL signals are skipped",
    len(_kept) == 3 and list(_kept["signal_side"]) == [1, -1, 0],
    f"kept {len(_kept)} of {len(_evs)}")
chk("the trend check follows the trade side (a rejection on a Bullish level is a BUY)",
    list(_kept["origin_direction"])[:2] == ["Bullish", "Bullish"], list(_kept["origin_direction"]))
_kept_dn = engine.filter_trend_events(_evs, _closed_td, S_tr, _h_dn)
chk("below the 1h 20-EMA: SELL signals pass, BUY signals are skipped",
    len(_kept_dn) == 3 and list(_kept_dn["origin_direction"]) == ["Bearish", "Bearish", "Bullish"],
    list(_kept_dn["pattern"]))
chk("the trend filter can be switched off",
    len(engine.filter_trend_events(_evs, _closed_t, dict(S, trend_filter_1h=False), _h_up)) == len(_evs))

# ---------------------------------------------------------------- final rules: 1:1 partial, trail the rest, keep the target
S_trd = dict(S, fee_pct=0.059, partial_tp_pct=75.0, tp_rr=1.5, trail_after_1r=True, trail_candles=2,
             trail_keep_target=True)


def _final_trade(highs, lows, closes, settings=S_trd):
    idx = pd.date_range("2026-11-24T09:00:00Z", periods=len(highs), freq="5min", tz="UTC")
    f = pd.DataFrame({"open_time": idx, "open": closes, "high": highs, "low": lows, "close": closes})
    t = engine.build_trade(1, settings, 1, "Strong close above level (candidate)", "Bullish", False,
                           idx[0].isoformat(), 100.0, idx[0].isoformat(), (idx[0] + IV).isoformat(), 100.0,
                           "Delta Exchange India (BTCUSD perp)", "WINDOW", "auto", stop_price=95.0, target_price=107.5)
    t["window_end"] = None
    st = engine.new_state(settings)
    st["trades"].append(t)
    engine._process_exits(st, f, IV)
    return t


tr1 = _final_trade([100.0, 106.0, 105.0, 105.0, 103.0], [100.0, 99.5, 101.0, 101.5, 100.0],
                   [100.0, 105.0, 104.0, 104.0, 100.1])
chk("after 1:1 the 75% is booked and the trail becomes active",
    tr1.get("partial_done") is True and tr1.get("trail_active") is True, tr1.get("partial_done"))
chk("the trailed stop is the lowest low of the last 2 closed candles (only forward) and closes the rest",
    tr1["status"] == "CLOSED" and tr1["exit_reason"] == "STOP" and abs(tr1["exit_price"] - 101.0) < 1e-9,
    f"{tr1.get('exit_reason')} @ {tr1.get('exit_price')} stop {tr1.get('stop_price')}")
chk("the trailed stop never sits below the fee-safe entry stop",
    float(tr1.get("stop_price") or 0) >= 100.0, tr1.get("stop_price"))

tr2 = _final_trade([100.0, 106.0, 108.5], [100.0, 99.5, 104.0], [100.0, 105.0, 108.0])
chk("the 1.5R final target stays active after the trail starts (rest closes at 107.5)",
    tr2["status"] == "CLOSED" and tr2["exit_reason"] == "TARGET" and abs(tr2["exit_price"] - 107.5) < 1e-9,
    f"{tr2.get('exit_reason')} @ {tr2.get('exit_price')}")

tr3 = _final_trade([100.0, 106.0, 105.0, 105.0], [100.0, 99.5, 101.0, 101.5], [100.0, 105.0, 104.0, 104.0],
                   settings=dict(S_trd, trail_after_1r=False))
chk("with the trail off, the stop stays at the fee-safe entry price after the partial",
    tr3["status"] == "OPEN" and abs(float(tr3.get("stop_price") or 0) - 100.0) < 0.05
    and not tr3.get("trail_active"),
    f"{tr3['status']} stop {tr3.get('stop_price')}")

tr4 = _final_trade([100.0, 106.0], [100.0, 94.0], [100.0, 105.0])
chk("before 1:1 the structure stop still closes the whole lot",
    tr4["status"] == "CLOSED" and tr4["exit_reason"] == "STOP" and abs(tr4["exit_price"] - 95.0) < 1e-9
    and not tr4.get("partial_done"),
    f"{tr4.get('exit_reason')} @ {tr4.get('exit_price')}")

# ---------------------------------------------------------------- Delta limit entry (fake exchange)
import delta as _delta


class _FakeDelta:
    """In-memory stand-in for the Delta REST API: orders and one net position."""

    def __init__(self):
        self.orders, self.next_id, self.position, self.calls = {}, 5000, 0, []
        self.limit_behavior = "rest"          # "rest" | "fill" | "refuse"

    def __call__(self, s, method, path, query=None, body=None, timeout=15, _env=None, _use_env=True):
        method = method.upper()
        self.calls.append((method, path, dict(body or {})))
        b = dict(body or {})
        if method == "POST" and path == "/v2/orders":
            oid = self.next_id
            self.next_id += 1
            o = dict(b, id=oid, state="open")
            size = int(b.get("size") or 0)
            sign = size if b.get("side") == "buy" else -size
            if b.get("order_type") == "market_order" and b.get("stop_order_type") != "stop_loss_order":
                o["state"], o["average_fill_price"] = "closed", "100.0"
                self.position += sign
            elif b.get("order_type") == "limit_order" and b.get("reduce_only") == "false":
                if self.limit_behavior == "refuse":
                    raise _delta.DeltaError("post_only order would immediately match")
                if self.limit_behavior == "fill":
                    o["state"], o["average_fill_price"] = "closed", b.get("limit_price")
                    self.position += sign
            self.orders[oid] = o
            return dict(o)
        if method == "GET" and path.startswith("/v2/orders/"):
            oid = int(path.rsplit("/", 1)[-1])
            if oid not in self.orders:
                raise _delta.DeltaError("Order not found")
            return dict(self.orders[oid])
        if method == "DELETE" and path == "/v2/orders":
            o = self.orders.get(int(b.get("id") or 0))
            if o and o.get("state") == "open":
                o["state"] = "cancelled"
            return {}
        if method == "GET" and path == "/v2/positions/margined":
            return [{"size": self.position}] if self.position else []
        if method == "GET" and path == "/v2/orders":
            return [dict(o) for o in self.orders.values() if o.get("state") == "open"]
        raise AssertionError(f"unexpected Delta call {method} {path}")

    def fill(self, oid):
        o = self.orders[int(oid)]
        o["state"], o["average_fill_price"] = "closed", o.get("limit_price")
        self.position += int(o["size"]) * (1 if o.get("side") == "buy" else -1)


class _FakeStore:
    def __init__(self, trade):
        self.data = {"state": {"trades": [trade]}}

    def read(self, key):
        return self.data.get(key)

    def write(self, key, obj):
        self.data[key] = obj


DS = dict(S, delta_api_key="k", delta_api_secret="secret", delta_env="demo", delta_enabled=True,
          delta_enabled_at="2026-12-01T00:00:00+00:00", delta_entry_mode="limit")


def _delta_trade(side_num=1):
    return {"id": 1, "uid": "t1", "status": "OPEN", "side": "BUY" if side_num > 0 else "SELL",
            "side_num": side_num, "entry_price": 100.3, "stop_price": 95.0, "target_price": 107.5,
            "lots": 1, "partial_done": False, "trail_after_1r": False, "trigger": "auto",
            "entry_time": "2026-12-24T14:00:00+00:00"}


def _posts(fake):
    return [b for m, p, b in fake.calls if m == "POST" and p == "/v2/orders"]


_orig_request, _orig_btcusd, _orig_wait = _delta._request, _delta.btcusd, _delta.LIMIT_ENTRY_WAIT
_delta.btcusd = lambda s, use_cache=True: {"id": 27, "tick_size": 0.5, "contract_value": 0.001}
_delta.LIMIT_ENTRY_WAIT = 0
try:
    f1 = _FakeDelta()
    _delta._request = f1
    t1 = _delta_trade(1)
    st1, m1 = _FakeStore(t1), []
    _delta._open_on_delta(DS, st1, t1, m1)
    d1 = t1["delta"]
    chk("limit entry: the entry is a post-only limit at the paper entry price (BUY rounds down) and waits in the book",
        d1["state"] == "pending_entry" and _posts(f1)[0]["order_type"] == "limit_order"
        and _posts(f1)[0]["post_only"] == "true" and _posts(f1)[0]["limit_price"] == "100.0"
        and not d1.get("stop_order_id") and not d1.get("target_order_id"),
        f"{d1.get('state')} {_posts(f1)[0].get('limit_price')}")
    f1.fill(d1["entry_order_id"])
    _delta._sync_trade(DS, st1, t1, m1)
    chk("a filled limit entry gets its reduce-only stop and its reduce-only limit target at once",
        d1["state"] == "open" and f1.orders[int(d1["stop_order_id"])]["stop_order_type"] == "stop_loss_order"
        and f1.orders[int(d1["stop_order_id"])]["reduce_only"] == "true"
        and f1.orders[int(d1["target_order_id"])]["order_type"] == "limit_order"
        and f1.orders[int(d1["target_order_id"])]["reduce_only"] == "true"
        and abs(float(d1["stop_price"]) - 95.0) < 1e-9 and abs(float(d1["target_price"]) - 107.5) < 1e-9,
        f"{d1.get('state')} stop {d1.get('stop_price')} target {d1.get('target_price')}")

    f2 = _FakeDelta()
    _delta._request = f2
    t2 = _delta_trade(-1)
    st2, m2 = _FakeStore(t2), []
    _delta._open_on_delta(DS, st2, t2, m2)
    d2 = t2["delta"]
    chk("limit entry SELL: post-only limit rounds UP and rests in the book",
        d2["state"] == "pending_entry" and _posts(f2)[0]["side"] == "sell"
        and _posts(f2)[0]["limit_price"] == "100.5", f"{d2.get('state')} {_posts(f2)[0].get('limit_price')}")
    t2["status"] = "CLOSED"
    _delta._sync_trade(DS, st2, t2, m2)
    chk("if the paper trade closes first, the waiting limit is cancelled and no position is left open",
        d2["state"] == "not_entered" and f2.orders[int(d2["entry_order_id"])]["state"] == "cancelled"
        and f2.position == 0 and d2.get("closed") is True, d2.get("state"))

    f3 = _FakeDelta()
    f3.limit_behavior = "refuse"
    _delta._request = f3
    t3 = _delta_trade(1)
    st3, m3 = _FakeStore(t3), []
    _delta._open_on_delta(DS, st3, t3, m3)
    chk("a post-only entry that would take liquidity is refused: paper only, no position, no stop, no target",
        t3["delta"]["state"] == "not_entered" and f3.position == 0
        and not any(b.get("stop_order_type") or b.get("reduce_only") == "true" for b in _posts(f3)),
        t3["delta"].get("state"))
    n_before = len(f3.calls)
    t3["partial_done"] = True
    _delta._sync_trade(DS, st3, t3, m3)
    chk("a trade that was not entered on Delta never gets a partial close or another order",
        len(f3.calls) == n_before, f"{len(f3.calls) - n_before} new call(s)")

    f4 = _FakeDelta()
    _delta._request = f4
    t4 = _delta_trade(1)
    st4, m4 = _FakeStore(t4), []
    _delta._open_on_delta(DS, st4, t4, m4)
    d4 = t4["delta"]
    f4.fill(d4["entry_order_id"])
    t4["status"] = "CLOSED"
    _delta._sync_trade(DS, st4, t4, m4)
    chk("a limit that fills after the paper trade closed is closed at the market at once",
        d4["state"] == "closed" and d4.get("closed") is True and f4.position == 0,
        f"{d4.get('state')} position {f4.position}")

    f5 = _FakeDelta()
    _delta._request = f5
    t5 = _delta_trade(1)
    st5, m5 = _FakeStore(t5), []
    _delta._open_on_delta(dict(DS, delta_entry_mode="market"), st5, t5, m5)
    chk("market mode is unchanged: market entry, then stop and limit target at once",
        t5["delta"]["state"] == "open" and _posts(f5)[0]["order_type"] == "market_order"
        and t5["delta"].get("stop_order_id") and t5["delta"].get("target_order_id"),
        f"{t5['delta'].get('state')} {_posts(f5)[0].get('order_type')}")

    f6 = _FakeDelta()
    f6.limit_behavior = "fill"
    _delta._request = f6
    t6 = _delta_trade(1)
    st6, m6 = _FakeStore(t6), []
    _delta._open_on_delta(DS, st6, t6, m6)
    chk("a limit entry that fills at once (maker) goes straight through to the stop and target",
        t6["delta"]["state"] == "open" and t6["delta"].get("entry_fill_price") == 100.0
        and t6["delta"].get("stop_order_id") and t6["delta"].get("target_order_id"),
        f"{t6['delta'].get('state')} fill {t6['delta'].get('entry_fill_price')}")
    f7 = _FakeDelta()
    _delta._request = f7
    t7 = _delta_trade(1)
    t7["lots"] = 4
    st7, m7 = _FakeStore(t7), []
    _delta._open_on_delta(dict(DS, delta_entry_mode="market"), st7, t7, m7)
    d7 = t7["delta"]
    old_stop = d7["stop_order_id"]
    chk("the stop order is reduce-only and its size equals the open lot (4)",
        f7.orders[int(old_stop)]["reduce_only"] == "true" and f7.orders[int(old_stop)]["size"] == 4,
        f"{f7.orders[int(old_stop)].get('reduce_only')} {f7.orders[int(old_stop)].get('size')}")
    f7.position -= 1                      # the reduce-only limit target fills 1 of the 4 lots
    _delta._sync_trade(dict(DS, delta_entry_mode="market"), st7, t7, m7)
    new_stop = f7.orders[int(d7["stop_order_id"])]
    chk("after a part TP fill the stop is replaced by a reduce-only stop for the 3 lots left; old stop cancelled",
        int(new_stop["id"]) != int(old_stop) and new_stop["size"] == 3 and new_stop["reduce_only"] == "true"
        and new_stop["stop_order_type"] == "stop_loss_order" and new_stop["side"] == "sell"
        and f7.orders[int(old_stop)]["state"] == "cancelled" and int(d7["lots_open"]) == 3,
        f"size {new_stop.get('size')} lots_open {d7.get('lots_open')} old {f7.orders[int(old_stop)]['state']}")
    n7 = len(_posts(f7))
    _delta._sync_trade(dict(DS, delta_entry_mode="market"), st7, t7, m7)
    chk("a stop that already matches the open position is left alone",
        len(_posts(f7)) == n7 and int(d7["stop_order_id"]) == int(new_stop["id"]),
        f"{len(_posts(f7)) - n7} new order(s)")
finally:
    _delta._request, _delta.btcusd, _delta.LIMIT_ENTRY_WAIT = _orig_request, _orig_btcusd, _orig_wait

print(f"\nBUILD: {engine.RULES_BUILD}")
print("ALL PASS" if all(ROWS) else f"SOME FAILED ({ROWS.count(False)}/{len(ROWS)})")
sys.exit(0 if all(ROWS) else 1)
