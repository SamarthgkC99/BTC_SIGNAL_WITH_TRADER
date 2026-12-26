import os

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from streamlit_autorefresh import st_autorefresh

import delta
import engine
import providers
import signals
import store as storemod
from signals import IST, INTERVAL_MIN, SIDE_LABEL, Params, in_trade_window

st.set_page_config(page_title="BTC Momentum-Level Study", layout="wide", initial_sidebar_state="auto")
st.markdown("""
<style>
.stApp {
  background:
    radial-gradient(at 20% 10%, rgba(255,255,255,0.06) 0%, transparent 45%),
    radial-gradient(at 80% 90%, rgba(255,255,255,0.04) 0%, transparent 50%),
    linear-gradient(135deg, #050507 0%, #0e0e12 50%, #16161c 100%);
  background-attachment: fixed;
  color: #e8e8ea;
}
[data-testid="stHeader"] { background: transparent !important; }
.block-container {
  background: linear-gradient(180deg, rgba(255,255,255,0.09) 0%, rgba(255,255,255,0.04) 100%);
  backdrop-filter: blur(26px) saturate(130%);
  -webkit-backdrop-filter: blur(26px) saturate(130%);
  border: 1px solid rgba(255,255,255,0.14);
  border-top: 1px solid rgba(255,255,255,0.26);
  border-radius: 28px;
  box-shadow: 0 24px 70px rgba(0,0,0,0.65), inset 0 1px 0 rgba(255,255,255,0.12);
  padding: 1.3rem 1.6rem 3rem;
  margin-top: 0.7rem;
  color: #e8e8ea;
  transition: box-shadow 0.3s ease;
}
[data-testid="stSidebar"] {
  background: rgba(255,255,255,0.04);
  backdrop-filter: blur(24px) saturate(120%);
  -webkit-backdrop-filter: blur(24px) saturate(120%);
  border-right: 1px solid rgba(255,255,255,0.08);
}
[data-testid="stSidebarContent"] { background: transparent !important; }
[data-testid="stMetric"] {
  background: rgba(255,255,255,0.06);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  border: 1px solid rgba(255,255,255,0.12);
  border-radius: 18px;
  padding: 0.85rem 1rem;
  box-shadow: 0 6px 22px rgba(0,0,0,0.45);
}
[data-testid="stMetricValue"] { color: #f5f5f7; }
[data-testid="stMetricLabel"] { color: #a1a1a6; }
h1, h2, h3, .stMarkdown h1, .stMarkdown h2, .stMarkdown h3 { color: #f5f5f7; }
.stMarkdown, .stCaption, p, label, span { color: #e8e8ea; }
.stCaption { opacity: 0.75; color: #a1a1a6; }
.stButton > button {
  background: rgba(255,255,255,0.06);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  border: 1px solid rgba(255,255,255,0.16);
  border-radius: 13px;
  color: #f5f5f7;
  font-weight: 600;
  transition: transform 0.15s ease, box-shadow 0.15s ease, background 0.15s ease;
}
.stButton > button:hover {
  background: rgba(255,255,255,0.12);
  transform: translateY(-1px);
  box-shadow: 0 6px 16px rgba(0,0,0,0.4);
}
.stButton > button[kind="primary"] {
  background: rgba(255,255,255,0.14);
  color: #ffffff;
  border: 1px solid rgba(255,255,255,0.28);
  box-shadow: 0 6px 18px rgba(0,0,0,0.5);
}
.stButton > button[kind="primary"]:hover { background: rgba(255,255,255,0.22); }
[data-baseweb="tab-list"] {
  background: rgba(255,255,255,0.05);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border: 1px solid rgba(255,255,255,0.10);
  border-radius: 14px;
  padding: 4px;
  gap: 4px;
}
[data-baseweb="tab"] { border-radius: 10px; color: #a1a1a6; font-weight: 500; }
[aria-selected="true"] { background: rgba(255,255,255,0.12) !important; color: #f5f5f7 !important; }
[data-testid="stDataFrame"] {
  background: rgba(255,255,255,0.04);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border: 1px solid rgba(255,255,255,0.10);
  border-radius: 16px;
  overflow: hidden;
}
[data-testid="stExpander"] {
  background: rgba(255,255,255,0.04);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border: 1px solid rgba(255,255,255,0.10);
  border-radius: 16px;
}
.stTextInput input, .stNumberInput input, .stSelectbox [data-baseweb="select"] > div,
.stTextArea textarea {
  background: rgba(255,255,255,0.06) !important;
  border: 1px solid rgba(255,255,255,0.16) !important;
  border-radius: 11px !important;
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  color: #f5f5f7;
}
.stAlert, [data-testid="stNotification"] {
  background: rgba(255,255,255,0.05);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border: 1px solid rgba(255,255,255,0.12);
  border-radius: 16px;
  color: #e8e8ea;
}
.stSelectbox [data-baseweb="select"] span { color: #f5f5f7; }
@media (max-width: 640px) {
  .block-container {padding: 0.8rem 0.6rem 3rem 0.6rem; border-radius: 18px;}
  h1 {font-size: 1.45rem !important;}
  [data-testid="stMetricValue"] {font-size: 1.2rem;}
  [data-testid="stMetricLabel"] {font-size: 0.8rem;}
}
</style>""", unsafe_allow_html=True)

STORE = storemod.Store()


# ---------------------------------------------------------------- helpers
@st.cache_data(ttl=15, show_spinner=False)
def read_key(key):
    try:
        return STORE.read(key), None
    except Exception as exc:                                    # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


@st.cache_data(ttl=600, show_spinner=False)
def outbound_address():
    """The public internet address this app uses, plus its country (Delta needs one in India)."""
    return providers.outbound_ip()


@st.cache_data(ttl=5, show_spinner=False)
def fetch_klines(interval: str, limit: int, provider: str, fallback: bool):
    return providers.fetch_candles(interval, limit, allow_usd=True, provider=provider, fallback=fallback)


@st.cache_data(ttl=60, show_spinner=False)
def fetch_h1_closed(provider: str, fallback: bool):
    """Closed 1h candles for the 20-EMA trend filter (the worker uses the same 300 hours)."""
    raw, _src, _q, _err = providers.fetch_candles("1h", 300, allow_usd=True, provider=provider, fallback=fallback)
    return signals.closed_only(raw, "1h")[0]


def trend_events(events, closed):
    """Apply the 1h 20-EMA trend filter to the study events (same rule as the worker)."""
    if events is None or len(events) == 0 or not S.get("trend_filter_1h", True):
        return events
    h1c = None
    try:
        h1c = fetch_h1_closed(provider, provider_fallback)
    except Exception:                                           # noqa: BLE001 - 5m resample is the fallback
        h1c = None
    return engine.filter_trend_events(events, closed, S, h1c)


def set_settings(**changes):
    """Merge changes into the saved settings (used by the quick buttons)."""
    current = engine.merge_settings(STORE.read("settings"))
    current.update(changes)
    STORE.write("settings", current)
    read_key.clear()


def _save_now(**changes):
    """Save settings to the database right away and drop the cached copy."""
    try:
        current = engine.merge_settings(STORE.read("settings"))
        current.update(changes)
        STORE.write("settings", current)
        read_key.clear()
        return True
    except Exception as exc:                                    # noqa: BLE001
        print(f"[settings] could not save: {type(exc).__name__}: {exc}", flush=True)
        return False


def ist_str(series):
    return series.dt.tz_convert(IST).dt.strftime("%Y-%m-%d %I:%M %p")


def ist_naive(series):
    return series.dt.tz_convert(IST).dt.tz_localize(None)


def next_window_start(now_utc, days=(1, 2, 3)):
    t = now_utc.tz_convert(IST)
    for d in range(0, 9):
        cand = (t + pd.Timedelta(days=d)).normalize() + pd.Timedelta(hours=19)
        if cand.weekday() in days and cand > t:
            return cand
    return None


def show_df(df, compact_cols=None, compact=False):
    st.dataframe(df, width="stretch", hide_index=True)       # all columns always shown (scroll sideways)


S = engine.merge_settings(read_key("settings")[0])

# Log this app's public IP when it changes (Render can change it on restart).
def _log_ip_now():
    info, _ = outbound_address()
    if not info:
        return
    log = STORE.read("ip_log") or []
    if not log or (isinstance(log[-1], dict) and log[-1].get("ip") != info["ip"]):
        log.append({"captured_utc": pd.Timestamp.now(tz="UTC").isoformat(), "ip": info["ip"],
                    "country": info["country"], "org": info["org"], "source": info["source"]})
        STORE.write("ip_log", log)
_log_ip_now()


FX_KEY = "usd_inr"                                       # the auto-captured USD -> INR rate


def saved_fx():
    try:
        return STORE.read(FX_KEY) or {}
    except Exception:                                      # noqa: BLE001
        return {}


@st.cache_data(ttl=900, show_spinner=False)
def auto_usd_inr():
    """Auto-captured USD -> INR rate: (rupees per $1, captured UTC ISO, source).

    The background capturer refreshes the stored rate hourly; this also refreshes it when the
    stored one is stale (for example after the host slept), so the rupee figures never use an old rate.
    """
    saved = saved_fx()
    try:
        age = (pd.Timestamp.now(tz="UTC") - pd.Timestamp(saved["captured_utc"])).total_seconds()
    except Exception:                                      # noqa: BLE001
        age = None
    if float(saved.get("rate") or 0) > 0 and age is not None and 0 <= age < 3600:
        return float(saved["rate"]), saved["captured_utc"], saved.get("source") or "saved"
    rate, source, when = providers.usd_inr_quote()
    try:
        STORE.write(FX_KEY, {"rate": rate, "captured_utc": when, "source": source})
    except Exception:                                      # noqa: BLE001
        pass
    return rate, when, source


def fx_ist(when):
    try:
        return pd.Timestamp(when).tz_convert(IST).strftime("%d %b %Y %I:%M %p IST")
    except Exception:                                      # noqa: BLE001
        return str(when or "-")


FX_RATE, FX_WHEN, FX_SOURCE = auto_usd_inr()
RATE_SET = float(S.get("usd_inr", 0.0) or 0.0)          # 0 = use the auto-captured rate
INR = RATE_SET if RATE_SET > 0 else FX_RATE             # rupees per USD for every money figure
RATE_LABEL = (f"your saved rate of ₹{RATE_SET:,.2f}/$" if RATE_SET > 0 else
              f"the auto-captured rate of ₹{FX_RATE:,.2f}/$, captured {fx_ist(FX_WHEN)} from {FX_SOURCE}")


def _inr_digits(value, dec=2):
    """Indian grouping: 4,64,650.00 instead of 464,650.00."""
    whole, frac = f"{abs(float(value)):.{dec}f}".split(".")
    if len(whole) > 3:
        head, tail, groups = whole[:-3], whole[-3:], []
        while head:
            groups.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join(groups) + "," + tail
    return whole, frac


def inr(amount, dec=2):
    """A USD amount shown in rupees at this page's rate."""
    whole, frac = _inr_digits(float(amount) * INR, dec)
    return f"₹{whole}.{frac}"


def inr_signed(amount, dec=2):
    v = float(amount) * INR
    whole, frac = _inr_digits(v, dec)
    return f"{'+' if v >= 0 else '-'}₹{whole}.{frac}"

# ---------------------------------------------------------------- sidebar
IVS = ["5m", "15m", "1h"]
with st.sidebar:
    st.header("Study settings")
    if not storemod.get_creds()[0]:
        st.warning("Storage is not connected to Upstash. Settings are saved in a local file only and may "
                   "reset when the app restarts. Check the connection in the ⚙️ Settings tab.")
    compact = st.checkbox("Mobile / compact layout", value=bool(S.get("compact_layout", False)))
    RULES = ["Legacy (first version)", "Improved (fixes)"]
    if "cooldown_bars" not in st.session_state:
        st.session_state["cooldown_bars"] = int(S["cooldown_bars"])

    def _rules_changed():                      # switching rules also switches the cooldown to that version's default
        st.session_state["cooldown_bars"] = 3 if st.session_state["rules_mode"].startswith("Legacy") else 6

    rules_mode = st.selectbox("Event rules", RULES, index=RULES.index(S["rules_mode"]) if S["rules_mode"] in RULES else 0,
                              key="rules_mode", on_change=_rules_changed)
    legacy = rules_mode.startswith("Legacy")
    interval = st.selectbox("Candle timeframe", IVS, index=IVS.index(S["interval"]))
    bars = st.slider("Historical candles", 200, 1000, int(S["bars"]), 100)
    atr_period = st.slider("ATR period", 5, 50, int(S["atr_period"]))
    impulse_atr = st.slider("Impulse body ≥ ATR ×", 0.5, 3.0, float(S["impulse_atr"]), 0.1)
    wick_body_ratio = st.slider("Rejection wick/body ratio ≥", 1.0, 4.0, float(S["wick_body_ratio"]), 0.1)
    close_edge_pct = st.slider("Strong close near candle edge (%)", 50, 95, int(S["close_edge_pct"]), 5)
    min_spacing_atr = st.slider("Custom nearby-level filter: min spacing (ATR)", 0.25, 5.0,
                                float(S["min_spacing_atr"]), 0.25)
    forward_bars = st.slider("Bars to observe after event", 3, 24, int(S["forward_bars"]))
    cooldown_bars = st.slider("Cooldown bars before same level can fire again", 1, 12, key="cooldown_bars")
    confirm_closes = st.slider("Closes beyond a level that invalidate it (Improved rules only)", 2, 8,
                               int(S["confirm_closes"]), disabled=legacy)
    st.divider()
    study_values = {}
    pch = providers.PROVIDER_CHOICES
    provider = st.selectbox("Price provider", pch, index=pch.index(S["provider"]) if S["provider"] in pch else 0)
    provider_fallback = st.checkbox("If it fails, fall back to the other providers",
                                    value=bool(S["provider_fallback"]))
    if provider.startswith("Delta"):
        st.caption("Delta Exchange India BTCUSD perpetual: **0.05% taker / 0.02% maker per side** on the notional, "
                   "plus 18% GST. Set 'Fee per side' to 0.059 (taker) or 0.0236 (maker) to include it in the paper P&L.")
    study_values = dict(interval=interval, bars=bars, atr_period=atr_period, impulse_atr=impulse_atr,
                        wick_body_ratio=wick_body_ratio, close_edge_pct=close_edge_pct,
                        min_spacing_atr=min_spacing_atr, forward_bars=forward_bars, cooldown_bars=cooldown_bars,
                        confirm_closes=confirm_closes, provider=provider, provider_fallback=provider_fallback,
                        rules_mode=rules_mode)
    _sb_saved = engine.merge_settings(read_key("settings")[0])
    study_values["compact_layout"] = bool(compact)
    _sb_diff = {k: v for k, v in study_values.items() if _sb_saved.get(k) != v}
    if _sb_diff:
        if _save_now(**_sb_diff):                                # auto-save every sidebar change
            S.update(_sb_diff)
        else:
            st.sidebar.error("Could not save. Check the Storage connection in the ⚙️ Settings tab.")
    if st.button("Apply these study settings + provider to the trader"):
        try:
            set_settings(**study_values)
            st.success("Saved: the trader uses these settings from its next cycle.")
        except Exception as exc:                                # noqa: BLE001
            st.error(f"Could not save: {type(exc).__name__}")
    st.divider()
    auto_refresh = st.checkbox("Auto-refresh every 30 seconds", value=bool(S.get("auto_refresh", True)))
    if bool(engine.merge_settings(read_key("settings")[0]).get("auto_refresh", True)) != bool(auto_refresh):
        if _save_now(auto_refresh=bool(auto_refresh)):
            S["auto_refresh"] = bool(auto_refresh)
    refresh = st.button("Fetch fresh data now", type="primary")
    # (No global auto-refresh: only the data fragments below refresh, so the chart is not reloaded.)

params = Params(atr_period=atr_period, impulse_atr=impulse_atr, wick_body_ratio=wick_body_ratio,
                close_edge_pct=close_edge_pct, min_spacing_atr=min_spacing_atr, forward_bars=forward_bars,
                cooldown_bars=cooldown_bars, confirm_closes=confirm_closes, legacy=legacy)

# ---------------------------------------------------------------- data + signals
if refresh:
    fetch_klines.clear()
    read_key.clear()

data_ok, fetch_error = True, None
try:
    with st.spinner("Loading public BTC candles with API fallback…"):
        df, data_source, quote_currency, provider_errors = fetch_klines(interval, bars, provider, provider_fallback)
except Exception as exc:                                        # noqa: BLE001
    data_ok, fetch_error = False, str(exc)

if data_ok:
    chart_df = df.copy()
    closed, forming = signals.closed_only(df, interval)
    if len(closed) < 50:
        data_ok, fetch_error = False, "Not enough fully closed candles after excluding the current candle."

if data_ok:
    dfi, levels, events = signals.run_study(closed, params, interval)
    events = trend_events(events, closed)
    live_price = float(chart_df["close"].iloc[-1])
else:
    events, levels, live_price = pd.DataFrame(), [], None

st.title("BTC Momentum-Level Historical Study")
st.caption("Educational research + demo (paper) trading only • No real orders • No credentials for any exchange • Public market data")

tab_study, tab_pnl, tab_act, tab_set = st.tabs(["📈 Study", "💰 Live P&L", "🧾 Trading activity", "⚙️ Settings"])

@st.fragment(run_every=30 if auto_refresh else None)
def study_fragment():
    data_ok, fetch_error = True, None
    try:
        with st.spinner("Loading public BTC candles with API fallback…"):
            df, data_source, quote_currency, provider_errors = fetch_klines(interval, bars, provider, provider_fallback)
    except Exception as exc:
        data_ok, fetch_error = False, str(exc)
    if data_ok:
        chart_df = df.copy()
        closed, forming = signals.closed_only(df, interval)
        if len(closed) < 50:
            data_ok, fetch_error = False, "Not enough fully closed candles after excluding the current candle."
    if data_ok:
        dfi, levels, events = signals.run_study(closed, params, interval)
        events = trend_events(events, closed)
        live_price = float(chart_df["close"].iloc[-1])
    else:
        events, levels, live_price = pd.DataFrame(), [], None
    if not data_ok:
        st.error(f"Could not load public data: {fetch_error}")
        st.info("Check your connection. The app tried several public candle endpoints.")
        return
    else:
            iv_td = pd.Timedelta(minutes=INTERVAL_MIN[interval])
            directional = events[events["signal_side"] != 0] if not events.empty else events
            now_utc = pd.Timestamp.now(tz="UTC")
            win_open = engine._in_window(S, now_utc)
            price_now = float(closed["close"].iloc[-1])
            today_pick, today_why = engine.pick_force_event(events, pd.Timestamp.now(tz=IST).date())  # today's newest only
            if today_pick is None:
                st.info(f"**No signal to trade today:** {today_why}. Only today's levels are traded, so a signal from "
                        f"an earlier day is history — it is never carried into today.")
            else:
                t_side = SIDE_LABEL.get(engine.side_for_event(today_pick)) or "no side"
                t_when = pd.Timestamp(today_pick["event_time"]).tz_convert(IST).strftime("%a %d %b %I:%M %p IST")
                t_pattern = str(today_pick["pattern"]).replace(" (candidate)", "")
                t_rule = (f"a rejection follows the level's origin ({today_pick['origin_direction']})"
                          if engine.needs_origin_side(today_pick["pattern"])
                          else "a strong close trades the pattern's own direction")
                st.success(
                    f"**Today's signal: {t_side}** — today's newest {today_pick['origin_direction']}-origin level at "
                    f"{today_pick['level_price']:,.2f} (level {int(today_pick['level_id'])}), {t_pattern.lower()} on "
                    f"{t_when}. The direction rule gives {t_side}, because {t_rule} · "
                    f"price {price_now:,.2f} {quote_currency} · "
                    f"{'window OPEN' if win_open else 'window closed right now'}")
            st.caption(f"Trade window right now: {'OPEN' if win_open else 'closed'} · signals are shown at any day/time; "
                       "signals inside the window go to the Window lane, all other times to the Test lane (Live P&L tab).")

            latest = closed.iloc[-1]
            m1, m2, m3 = st.columns(3)
            m1.metric("Last closed candle (IST)", latest["open_time"].tz_convert(IST).strftime("%Y-%m-%d %I:%M %p"))
            m2.metric(f"Last closed close ({quote_currency})", f'{latest["close"]:,.2f}')
            m3.metric("Candidate momentum levels", f"{len(levels)}")

            if forming:
                live = chart_df.iloc[-1]
                st.info(
                    f"A candle is currently forming (shown on the chart, excluded from calculations). "
                    f"Open {live['open_time'].tz_convert(IST).strftime('%I:%M:%S %p IST')} · "
                    f"O {live['open']:,.2f} / H {live['high']:,.2f} / L {live['low']:,.2f} / "
                    f"latest {live['close']:,.2f} {quote_currency}. Provisional until the interval ends.")
            st.caption(f"Active data source: {data_source} · Quote currency: {quote_currency} · "
                       f"Candles loaded: {len(df)} · Auto-refresh: {'on (30s)' if auto_refresh else 'off'}")
            if provider != "Auto (fallback chain)" and not data_source.startswith(provider.split()[0]):
                st.info(f"Your chosen provider ({provider}) failed, so data comes from {data_source}.")
            if quote_currency != "USDT":
                st.info(f"{quote_currency}-quoted data from {data_source}. The trader keeps running on it when you picked "
                        f"that provider; on the Auto chain USD data needs 'Allow trading on USD data' in Settings.")
            if provider_errors:
                with st.expander("API fallback diagnostics"):
                    for item in provider_errors:
                        st.text(item)
    st.subheader("Method definition used in this prototype")
    LEGACY_LINES = """- **Event rules: Legacy (first version).** A level is checked only on candles that touch it. Rejection patterns are checked before breaks. A strong break needs the candle to open on one side of the level and close on the other, with a big body near its edge, and ends the level. Cooldown applies after every event. No de-duplication across levels."""
    IMPROVED_LINES = """- **Event rules: Improved.** Strong break is checked before rejection patterns. A level also ends after N consecutive closes beyond it, checked on every candle (touch or not). One event per candle: if several levels fire together, the defined pattern / most recent level is kept."""
    st.markdown("""
    - **Impulse candle:** body ≥ the selected multiple of ATR. **Momentum origin:** the impulse candle's open (placeholder definition).
    - **Nearby-level filter:** a candidate is kept only if it is at least the selected ATR distance from existing levels.
    - **Rejection:** wick/body ratio, candle direction and close location meet the thresholds.
    {RULE_LINES}
    - **Direction-adjusted columns:** `fwd_return_dir_pct`, `favorable_excursion_pct`, `adverse_excursion_pct` flip the sign for SELL signals. The raw `future_*` columns are kept as-is.
    - **`origin_direction` vs `signal`:** `origin_direction` is the direction of the candle that created the level. `signal` (BUY/SELL) is the pattern's own side: a breakout always goes against its level's origin, so a SELL after a break below a Bullish-origin level is expected. **Direction rule (v26):** a strong close through the level is a continuation and is traded on the pattern's own side (close above → BUY, close below → SELL), even against the level's origin; a rejection off the level is traded on the level's origin direction (Bullish → BUY, Bearish → SELL), because the rejection is the level holding.
    - **`trade` column:** BUY/SELL if the signal falls inside Tue–Thu 7–11pm IST, otherwise "signal only". `future_*` columns are measured after the signal, so they are analysis only, never an entry condition.
    """.replace("{RULE_LINES}", LEGACY_LINES if legacy else IMPROVED_LINES))

    st.subheader("Historical event study (IST)")
    if events.empty:
        st.warning("No level-touch events met the current definitions in this sample.")
    else:
        v = events.copy()
        v["in_trade_window"] = v["event_close_time"].apply(in_trade_window)
        # `trade_side` is the side the trader would really take under the v26 direction rule.
        v["trade_side"] = v.apply(
            lambda r: SIDE_LABEL.get(engine.side_for_event(r)) or "none", axis=1)
        # `trade` shows it only on a row that is a defined signal and inside the window: a level
        # touch with no pattern is never a trade.
        v["trade"] = np.where(v["signal_side"] == 0, "",
                              np.where(v["in_trade_window"], v["trade_side"], "signal only"))
        order = st.radio("Order", ["By level, then time (as in the first version)", "Newest first"],
                         horizontal=True)
        v = (v.sort_values(["level_id", "event_time"]) if order.startswith("By level")
             else v.sort_values("event_time", ascending=False))
        _pk, _pk_why = engine.pick_force_event(events, pd.Timestamp.now(tz=IST).date())
        if _pk is not None:
            _pt = _pk["event_time"]
            v["trader_pick"] = np.where(v["event_time"] == _pt, "⬅ trader uses this (today's signal)",
                                        np.where((v["event_time"] > _pt) & (v["signal_side"] == 0),
                                                 "⚠️ not a signal (no pattern)", ""))
        else:
            v["trader_pick"] = ""
        v["level_time"] = v["level_time"].dt.tz_convert(IST).astype(str)      # e.g. 2026-11-06 11:00:00+05:30
        v["event_time"] = v["event_time"].dt.tz_convert(IST).astype(str)
        cols = ["trader_pick", "level_id", "level_time", "level_price", "origin_direction", "trade_side",
                "event_time", "event_price",
                "pattern", "signal", "forward_close_change_pct", "future_high_excursion_pct",
                "future_low_excursion_pct", "level_invalidated",
                "trade", "in_trade_window", "signal_side", "fwd_return_dir_pct",
                "favorable_excursion_pct", "adverse_excursion_pct"]
        view = v[cols].round(5)
        if _pk is None:
            st.caption(f"**No level to trade today:** {_pk_why}. Only today's levels are traded, so every row "
                       f"from an earlier day is history.")
        else:
            st.caption(
                f"**Level the trader uses** (today's newest SIGNAL, not the top row): "
                f"{SIDE_LABEL.get(engine.side_for_event(_pk)) or 'no side'} — level "
                f"{_pk['level_price']:,.2f}, origin {_pk['origin_direction']}, "
                f"event {pd.Timestamp(_pk['event_time']).tz_convert(IST).strftime('%a %d %b %I:%M %p IST')}, "
                f"level created {pd.Timestamp(_pk['level_time']).tz_convert(IST).strftime('%a %d %b %I:%M %p IST')}. "
                f"The row marked '⬅ trader uses this' is the only one it acts on, and a column sort you "
                f"clicked can show an older row at the top. A **newer level above it is not a signal**: a touch "
                f"with no strong close or rejection is marked '⚠️ not a signal (no pattern)', its trade column "
                f"is empty, and it cannot open a trade - the side and the entry only exist once a pattern fires. "
                f"It is {engine.signal_age(_pk, closed['open_time'].iloc[-1], iv_td)} candle(s) old. Only "
                f"TODAY's levels are traded (window trades and Force alike), "
                + (f"up to {engine.max_window_trades(S)} automatic window trades per IST day; "
                   if engine.max_window_trades(S) else "with no daily limit on automatic window trades; ")
                + "a row from an earlier day never opens anything.")
        show_df(view)
        st.download_button("Download event-study CSV (IST)", data=view.to_csv(index=False).encode("utf-8"),
                           file_name="btc_momentum_level_events_ist.csv", mime="text/csv")
        st.subheader("Descriptive outcomes by observed pattern")
        show_df(signals.summarize(events).round(4),
                ["pattern", "events", "avg_dir_return_pct", "dir_win_rate_pct", "avg_future_high_excursion_pct"],
                compact)
    st.warning("Research prototype. Outcomes are descriptive, exclude fees/slippage/funding, and do not prove an edge. "
               "Fallbacks may switch from BTC/USDT to BTC/USD, which is labelled.")


# ================================================================= OPEN TRADE LEVELS HELPER (copy for TradingView)
def _copy_px(v):
    try:
        txt = f"{float(v):.2f}"
    except Exception:                                           # noqa: BLE001
        return ""
    return txt.rstrip("0").rstrip(".")


def open_trade_levels_html():
    """Big copy-ready entry / stop / target of the newest open trade, no commas."""
    try:
        st_lv, _err_lv = read_key("state")
        trades_lv = (st_lv or {}).get("trades", []) if isinstance(st_lv, dict) else []
        opened_lv = [t for t in trades_lv if t.get("status") == "OPEN"]
        if not opened_lv:
            return None
        t_lv = max(opened_lv, key=lambda t: str(t.get("entry_time") or ""))
        side_num = int(t_lv.get("side_num") or 0)
        side_txt = "LONG" if side_num > 0 else ("SHORT" if side_num < 0 else str(t_lv.get("side") or ""))
        entry_txt = _copy_px(t_lv.get("entry_price"))
        stop_txt = _copy_px(t_lv.get("stop_price"))
        target_txt = _copy_px(t_lv.get("target_price"))
        # Entry time in IST, e.g. "17 Dec 2026, 14:30 IST"
        time_txt = "-"
        try:
            time_txt = pd.Timestamp(t_lv.get("entry_time")).tz_convert(IST).strftime("%d %b %Y, %I:%M %p IST")
        except Exception:                                       # noqa: BLE001
            time_txt = str(t_lv.get("entry_time") or "-")
        # Live price: newest fetched candle close, then state last_price
        live_px = None
        try:
            _df_lv = fetch_klines(interval, 5, provider, provider_fallback)[0]
            live_px = float(_df_lv["close"].iloc[-1])
        except Exception:                                       # noqa: BLE001
            live_px = None
        if not live_px:
            live_px = (st_lv or {}).get("last_price") if isinstance(st_lv, dict) else None
        pnl_usd_txt, pnl_inr_txt, pnl_color = "-", "", "#a1a1a6"
        if live_px:
            try:
                _g, _f, _n = engine._pnl(t_lv, float(live_px))
                _net = _n + float(t_lv.get("partial_pnl_usd") or 0.0)
                pnl_usd_txt = f"{_net:+.2f} USD"
                pnl_inr_txt = f"{_net * INR:+,.2f} INR".replace(",", "")
                pnl_color = "#3ddc84" if _net >= 0 else "#ff5d5d"
            except Exception:                                   # noqa: BLE001
                pnl_usd_txt = "-"
        px_txt = f"Live price {float(live_px):.2f}" if live_px else "Live price not available"
        cards = ""
        for i, (label, value, color) in enumerate([
                ("Entry", entry_txt, "#4da3ff"),
                ("Stop loss", stop_txt, "#ff5d5d"),
                ("Target", target_txt, "#3ddc84")]):
            cards += (
                f'<div class="card">'
                f'<div class="lbl">{label}</div>'
                f'<div class="val" id="v{i}" style="color:{color}">{value or "-"}</div>'
                f'<button class="cpy" onclick="cp(\'v{i}\', this)">Copy</button>'
                f'</div>'
            )
        return f'''<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  html,body {{ margin:0; padding:0; background:transparent; font-family: sans-serif; color:#e8e8ea; }}
  .wrap {{ background: rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.14); border-radius:18px;
          padding:10px 10px 8px; box-sizing:border-box; }}
  .top {{ font-size:13px; opacity:0.8; margin:0 0 6px 4px; }}
  .row {{ display:flex; gap:8px; }}
  .card {{ flex:1 1 0; min-width:0; background: rgba(0,0,0,0.28); border:1px solid rgba(255,255,255,0.10);
          border-radius:14px; padding:8px 6px; text-align:center; }}
  .lbl {{ font-size:12px; color:#a1a1a6; margin-bottom:2px; }}
  .val {{ font-size:clamp(15px, 4.6vw, 24px); font-weight:700; letter-spacing:0.3px; user-select:all;
         -webkit-user-select:all; word-break:break-all; line-height:1.25; }}
  .cpy {{ margin-top:6px; width:100%; padding:6px 0; font-size:13px; font-weight:600; color:#f5f5f7;
         background: rgba(255,255,255,0.12); border:1px solid rgba(255,255,255,0.20); border-radius:10px;
         cursor:pointer; }}
  .cpy:active {{ background: rgba(255,255,255,0.25); }}
  .hint {{ font-size:11px; opacity:0.65; margin:6px 4px 0; }}
  .row2 {{ display:flex; gap:8px; margin-top:8px; }}
  .card2 {{ flex:1 1 0; min-width:0; background: rgba(0,0,0,0.28); border:1px solid rgba(255,255,255,0.10);
           border-radius:14px; padding:8px 6px; text-align:center; }}
  .val2 {{ font-size:clamp(13px, 3.8vw, 19px); font-weight:700; line-height:1.25; word-break:break-word; }}
  .sub2 {{ font-size:12px; opacity:0.8; margin-top:2px; }}
  .live {{ font-size:11px; opacity:0.65; margin:6px 4px 0; }}
</style></head><body>
<div class="wrap">
  <div class="top">Open trade <b>{side_txt}</b> — tap Copy and paste in the TradingView position tool</div>
  <div class="row">{cards}</div>
  <div class="row2">
    <div class="card2"><div class="lbl">Entry time</div><div class="val2">{time_txt}</div></div>
    <div class="card2"><div class="lbl">Live PnL</div><div class="val2" style="color:{pnl_color}">{pnl_usd_txt}</div><div class="sub2" style="color:{pnl_color}">{pnl_inr_txt}</div></div>
  </div>
  <div class="live">{px_txt} · updates every 30 seconds</div>
</div>
<script>
  function _copy(txt) {{
    if (navigator.clipboard && window.isSecureContext) {{ return navigator.clipboard.writeText(txt); }}
    var ta = document.createElement('textarea');
    ta.value = txt; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try {{ document.execCommand('copy'); }} catch (e) {{}}
    document.body.removeChild(ta);
    return Promise.resolve();
  }}
  function cp(id, btn) {{
    var txt = (document.getElementById(id).textContent || '').trim();
    if (!txt || txt === '-') {{ return; }}
    _copy(txt).then(function () {{
      var old = btn.textContent; btn.textContent = 'Copied';
      setTimeout(function () {{ btn.textContent = old; }}, 1200);
    }}).catch(function () {{}});
  }}
</script>
</body></html>'''
    except Exception:                                           # noqa: BLE001
        return None


@st.fragment(run_every=30 if auto_refresh else None)
def levels_fragment():
    """Open-trade levels box; refreshes every 30 seconds without touching the chart."""
    _lv_html = open_trade_levels_html()
    if _lv_html:
        st.iframe(_lv_html, height=290)
    else:
        st.caption("No open trade right now. Entry, stop loss, and target appear here when the trader enters a trade.")


# ================================================================= STUDY TAB
with tab_study:
    st.subheader("Historical price and candidate momentum-origin levels (IST)")
    st.caption("Live chart from TradingView (Delta Exchange India BTC perpetual). Tools are on the chart toolbar.")
    tv_height = 380 if compact else 650
    tv_html = """
        <div class="tradingview-widget-container" style="height:TVHpx;width:100%;">
          <div id="tv_chart" style="height:100%;width:100%;"></div>
          <script type="text/javascript" src="https://s3.tradingview.com/tv.js"></script>
          <script type="text/javascript">
            new TradingView.widget({
              "autosize": true,
              "symbol": "DELTAIN:BTCUSD.P",
              "interval": "5",
              "timezone": "Asia/Kolkata",
              "theme": "dark",
              "style": "1",
              "locale": "en",
              "toolbar_bg": "rgba(0,0,0,0)",
              "enable_publishing": false,
              "hide_side_toolbar": false,
              "allow_symbol_change": false,
              "container_id": "tv_chart",
              "studies": [],
              "show_popup_button": true,
              "popup_width": "1000",
              "popup_height": "650"
            });
          </script>
        </div>
        """.replace("TVH", str(tv_height))
    st.iframe(tv_html, height=tv_height)
    levels_fragment()
    study_fragment()
@st.fragment(run_every=30 if auto_refresh else None)
def pnl_fragment():
    data_ok, fetch_error = True, None
    try:
        with st.spinner("Loading public BTC candles with API fallback…"):
            df, data_source, quote_currency, provider_errors = fetch_klines(interval, bars, provider, provider_fallback)
    except Exception as exc:
        data_ok, fetch_error = False, str(exc)
    if data_ok:
        live_price = float(df["close"].iloc[-1])
    else:
        live_price = None
    iv_td = pd.Timedelta(minutes=INTERVAL_MIN[interval])
    chart_df = df.copy() if data_ok else None
    closed, events = pd.DataFrame(), pd.DataFrame()
    if data_ok:
        closed, _forming = signals.closed_only(df, interval)
        if len(closed) < 50:
            data_ok, fetch_error = False, "Not enough fully closed candles after excluding the current candle."
        else:
            _dfi, _levels, events = signals.run_study(closed, params, interval)
            events = trend_events(events, closed)
    _st, state_err = read_key("state")
    state = _st or engine.new_state(S)
    price_for_pnl = live_price if live_price else state.get("last_price")

    with tab_pnl:
        if state_err:
            st.error(f"Storage read problem: {state_err}")
        st.caption(f"Storage: {STORE.backend()}" + (" — ⚠️ data is lost on restart; connect Upstash in Settings"
                   if not storemod.get_creds()[0] else ""))
        # Delta account wallet balance, read live from Delta on every page load
        _dk_w, _ds_w, _dw_env = delta._creds(S)
        if _dk_w and _ds_w:
            _dw_err, _dw_rows = None, []
            try:
                _dw_env, _dw_rows = delta.wallet_balances(S, timeout=6)
            except delta.DeltaError as exc:
                _dw_err = str(exc)
            except Exception as exc:                            # noqa: BLE001
                _dw_err = f"{type(exc).__name__}: {exc}"
            st.markdown(f"**Delta wallet balance — {delta.ENV_LABEL[_dw_env]}**")
            if _dw_err:
                st.caption("⚠️ " + _dw_err)
            elif not _dw_rows:
                st.caption("No balance found on this Delta account.")
            else:
                _wcols = st.columns(min(len(_dw_rows), 4))
                for _i, (_sym, _bal, _av) in enumerate(_dw_rows[:4]):
                    _wcols[_i].metric(f"Delta {_sym} balance", f"{_bal:,.4f}",
                                       f"available {_av:,.4f}", delta_color="off")
            st.caption("Read live from Delta each time this page loads.")
        now_utc = pd.Timestamp.now(tz="UTC")
        if engine._in_window(S, now_utc):
            st.success("Trade window OPEN (" + ("Tue/Wed" if S.get("skip_thursday", True) else "Tue/Wed/Thu")
                       + " 7–11pm IST)")
        else:
            nxt = next_window_start(now_utc, days=(1, 2) if S.get("skip_thursday", True) else (1, 2, 3))
            st.info("Trade window closed" + (f" · next opens {nxt.strftime('%a %d %b %I:%M %p IST')}" if nxt is not None else ""))
        st.caption(f"Last worker run: {state.get('last_run_utc') or 'never'} · data: {state.get('last_source') or '-'}")
        if state.get("last_error"):
            st.warning(f"Worker's last error: {state['last_error']}")

        LANE_ICON = {"RUNNING": "🟢 RUNNING", "PAUSED": "🟡 PAUSED", "STOPPED": "🔴 STOPPED"}

        def close_lane_now(lane):
            price = live_price or state.get("last_price")
            if not price:
                return None                                          # the trader closes them at its next candle
            fresh = STORE.read("state") or engine.new_state(S)
            n = engine.close_lane_trades(fresh, lane, float(price), pd.Timestamp.now(tz="UTC").isoformat(), "STOPPED")
            if n:
                STORE.write("state", fresh)
                try:
                    delta.sync(STORE, S)                # close the same position on Delta when it is switched on
                except Exception as exc:            # noqa: BLE001
                    print(f"[delta] {type(exc).__name__}: {exc}", flush=True)
                read_key.clear()
            return n

        def lane_set(lane, status):
            try:
                set_settings(**{f"{lane}_lane": status},
                             **({"force_session_start": None, "force_session_end": None,
                                 "force_session_demo_only": False}
                                if status == "STOPPED" else {}))
                note = f"{lane.capitalize()} trading is now {status}."
                if status == "STOPPED":
                    n = close_lane_now(lane)
                    note += (" No live price right now: open trades will be closed at the trader's next candle." if n is None
                             else f" Closed {n} open trade(s) at the live price." if n else " No open trades to close.")
                st.session_state["lane_note"] = note
                read_key.clear()
            except Exception as exc:                                # noqa: BLE001
                st.error(f"Could not save: {type(exc).__name__}")
                return
            st.rerun()

        st.subheader("Trader controls")
        note = st.session_state.get("lane_note")
        if note:
            st.success(note)
            del st.session_state["lane_note"]
        cur = S["window_lane"]
        st.markdown(f"**Window trading** — signals inside Tue–Thu 7–11pm IST, nothing outside it  \n{LANE_ICON[cur]}")
        b1, b2, b3 = st.columns(3)
        if b1.button("▶ Start", key="window_start", disabled=cur == "RUNNING", type="primary",
                     help="Allow new trades inside the window."):
            lane_set("window", "RUNNING")
        if b2.button("⏸ Pause", key="window_pause", disabled=cur != "RUNNING",
                     help="No new trades. An open trade keeps running to its exit. The app stays awake."):
            lane_set("window", "PAUSED")
        if b3.button("⏹ Stop", key="window_stop", disabled=cur == "STOPPED",
                     help="No new trades, and the open trade is closed at the live price."):
            lane_set("window", "STOPPED")
        awake = engine.needs_awake(S, state)
        if awake:
            st.info(f"The app stays awake: {awake}.")
        else:
            st.success("😴 Trading is stopped with no open trade: the app stops pinging itself so Render can sleep "
                       "and save free instance hours. If it stays awake, an outside pinger (cron-job.org) is still calling it.")
        st.caption("Start = new window trades allowed (and the newest in-window signal is taken, however old) · Pause = no new "
                   "trades, the open one runs on, app stays awake · Stop = no new trades, open trade closed at the live price. "
                   + (f"Automatic entries are capped at {engine.max_window_trades(S)} per IST day"
                      if engine.max_window_trades(S) else "Automatic entries have no daily limit")
                   + (", and the day's newest signal is carried into the window when it opens."
                      if S.get("carry_in_signal", False) else ".")
                   + (" Thursday is skipped (Tue and Wed only)." if S.get("skip_thursday", True) else ""))
        def _res(kind, text):
            st.session_state["test_result"] = (kind, text, pd.Timestamp.now(tz=IST).strftime("%I:%M:%S %p"))

        def force_place(trigger="manual", session_end=None):
            """Place today's newest signal at the live price. Returns (kind, message).

            trigger "manual" = the Force button, "force-hours" = a Force trading hours session.
            """
            global state
            now_t = pd.Timestamp.now(tz="UTC")
            in_win_now = in_trade_window(now_t)
            if not data_ok or live_price is None:
                return "error", "No live data available right now."
            last, why_pick = engine.pick_force_event(events, pd.Timestamp.now(tz=IST).date())
            if last is None:
                return "warning", f"Nothing placed — {why_pick}."
            side = engine.side_for_event(last)
            fresh_before = STORE.read("state") or engine.new_state(S)
            prior = {t.get("uid") or t["id"]: (t.get("status"), bool(t.get("partial_done")))
                     for t in (fresh_before.get("trades") or [])}
            level_iso = last["level_time"].isoformat()
            try:
                fresh = fresh_before
                engine.adopt_legacy_lane(fresh)                             # old TEST-lane trades flip like any other
                # Your click is the consent for the trading hours only. The direction rule, your
                # settings filters and the one-position-at-a-time rule still apply.
                why = engine.manual_entry_reason(fresh, S, last, side, closed["open_time"].iloc[-1],
                                                 iv_td, quote_currency)
                if why:
                    hint = next((h for k, h in {
                        "trading is": "Press ▶ Start to allow new trades, then try again.",
                        "a SELL is already open": "One position at a time: let the open trade exit on the opposite "
                                                "signal, the 23:00 close or Stop before forcing another one.",
                        "a BUY is already open": "One position at a time: let the open trade exit on the opposite "
                                               "signal, the 23:00 close or Stop before forcing another one.",
                        "no trade direction": "The newest signal has no usable trade direction, so no side can be "
                                              "picked. Wait for the next signal.",
                        "level-invalidated": "Untick 'Skip events that invalidate their level' in Settings and save.",
                        "origin filter": "Set 'Only trade levels with origin direction' to Both in Settings.",
                        "USD fallback": "Tick 'Allow trading on USD fallback data' in Settings, or pick a USDT provider."}.items()
                        if why.startswith(k)), "")
                    return "warning", (f"Not placed: blocked by your trader rule — {why}. {hint} "
                                       "(Force overrides the trading hours only — your click is that consent — so the "
                                       "direction rule, your settings filters and the one-position-at-a-time rule "
                                       "still block it. It is never counted in the two-per-day window cap.)")
                stop_px, target_px = engine.stop_and_target(
                    chart_df, live_price, chart_df["open_time"].iloc[-1], side, S)
                item = engine.build_trade(
                    fresh["next_id"], S, side, last["pattern"], last["origin_direction"],
                    bool(last["level_invalidated"]), level_iso, last["level_price"],
                    chart_df["open_time"].iloc[-1].isoformat(), now_t.isoformat(), live_price,
                    data_source, "WINDOW", trigger, stop_price=stop_px, target_price=target_px)
                if session_end is not None:               # closes at the market when the session ends
                    item["window_end"] = pd.Timestamp(session_end).isoformat()
                elif not in_win_now:                      # forced outside hours: there is no 11pm close to wait for
                    item["window_end"] = None
                flipped = (engine.close_opposite(fresh, None, side, float(live_price), now_t.isoformat())
                           if engine.is_single(S) else 0)
                fresh["next_id"] += 1
                fresh["signal_state"] = {"last_traded_event": last["event_time"].isoformat(),
                                         "last_entry_time": now_t.isoformat(), "last_level_time": level_iso}
                fresh["trades"].append(item)
                fresh["signals"].append({
                    "event_time": last["event_time"].isoformat(), "pattern": last["pattern"],
                    "side": SIDE_LABEL[side], "price": float(live_price),
                    "origin_direction": last["origin_direction"], "level_invalidated": bool(last["level_invalidated"]),
                    "in_trade_window": bool(in_win_now), "source": data_source,
                    "action": "TRADED (forced)" + (" · force trading hours" if trigger == "force-hours" else "")})
                STORE.write("state", fresh)
                read_key.clear()
                state = fresh
                try:
                    engine.notify_changes(S, prior, fresh)    # phone message with entry, stop and target
                except Exception as exc:                      # noqa: BLE001
                    print(f"[notify] {type(exc).__name__}: {exc}", flush=True)
                try:
                    delta.sync(STORE, S)                      # place the same order on Delta when switched on
                except Exception as exc:                      # noqa: BLE001
                    print(f"[delta] {type(exc).__name__}: {exc}", flush=True)
                ago = int((closed["open_time"].iloc[-1] - last["event_time"]) / pd.Timedelta(minutes=INTERVAL_MIN[interval]))
                _kind = last["pattern"].replace(" (candidate)", "") + " signal"
                msg = (f"Placed {item['mode']} {SIDE_LABEL[side]} at {live_price:,.2f} following today's "
                       f"{_kind} from {ago} candle(s) ago — "
                       f"level {last['level_price']:,.2f} (origin {last['origin_direction']})"
                       f" = {SIDE_LABEL[side]}. "
                       f"Stop ${float(stop_px):,.2f} · target ${float(target_px):,.2f} ({float(S.get('tp_rr', 1.0) or 1.0):g}:1)."
                       + (f" It closed {flipped} opposite position(s) first." if flipped else "")
                       + (" The session's end closes it at the market." if session_end is not None else
                          "" if in_win_now else
                          " Forced outside the trading hours; it has no 23:00 close and runs until the opposite "
                          "signal (flip), Stop, or the time exit."))
                return "success", msg
            except Exception as exc:                                        # noqa: BLE001
                return "error", f"Could not place the test trade: {type(exc).__name__}"

        if st.button("➕ Force trade now (test lane — unlimited, trades outside the window too)"):
            _res(*force_place())

        # ------------------------------------------------- force trading hours (a temporary window)
        st.markdown("---")
        st.subheader("⏱️ Force trading hours")
        force_allowed = bool(S.get("force_hours_enabled", True))
        force_note = st.session_state.pop("force_note", None)
        if force_note:
            st.success(force_note)
        force_err = st.session_state.pop("force_err", None)
        if force_err:
            st.error(force_err)
        f_start = pd.Timestamp(S["force_session_start"]) if S.get("force_session_start") else None
        f_end = engine.force_session_end(S, pd.Timestamp.now(tz="UTC"))
        if not force_allowed:
            st.info("Force trading hours are switched off. Tick **Allow the Force trading hours buttons** in"
                    " Settings to use them.")
        elif f_end is not None:
            f_used = len(engine.force_session_trades(state, S.get("force_session_start")))
            _demo_only_on = bool(S.get("force_session_demo_only"))
            st.success(("**OFF-HOURS SESSION ON** · started " if _demo_only_on else "**FORCE HOURS ON** · started ")
                       + f"{f_start.tz_convert(IST).strftime('%I:%M %p')} IST · "
                       + ("no auto end — runs until you press ⏹ End" if _demo_only_on
                          else f"ends {f_end.tz_convert(IST).strftime('%I:%M %p')} IST")
                       + f" · {f_used} trade(s) this session (no limit) · a position still open at the end is closed "
                         "at the market."
                       + (" · Delta DEMO only (no LIVE orders)." if _demo_only_on else ""))
        else:
            st.caption("Off. Start a session and the trader takes today's signals automatically right now — outside "
                       "Tue–Thu 19:00–23:00 IST too. Entries are unlimited, and a trade still open when the session "
                       "ends is closed at the market. Today's levels, a defined pattern, the direction rule and one "
                       "position at a time work exactly as usual.")

        def start_force(minutes, extend=False):
            now_s = pd.Timestamp.now(tz="UTC")
            start = f_start if (extend and f_start is not None) else now_s
            base = f_end if (extend and f_end is not None) else now_s
            end = base + pd.Timedelta(minutes=int(minutes))
            try:
                set_settings(force_session_start=start.isoformat(), force_session_end=end.isoformat(),
                             force_session_demo_only=(bool(S.get("force_session_demo_only")) if extend else False))
            except Exception as exc:                                    # noqa: BLE001
                st.error(f"Could not save: {type(exc).__name__}")
                return
            if extend:
                st.session_state["force_note"] = f"Session extended to {end.tz_convert(IST).strftime('%I:%M %p')} IST."
                st.rerun()
            note_txt = f"Force hours started: until {end.tz_convert(IST).strftime('%I:%M %p')} IST."
            if S["window_lane"] != "RUNNING":
                note_txt += " Trading is not RUNNING, so nothing will be taken — press ▶ Start above first."
            kind, text = force_place(trigger="force-hours", session_end=end)
            st.session_state["force_note"] = f"{note_txt} {text}"
            st.rerun()

        def start_off_hours():
            """One button for the whole non-trading time: runs until End is pressed, Delta Demo only."""
            now_s = pd.Timestamp.now(tz="UTC")
            end = now_s + pd.Timedelta(days=365)             # no auto stop: it runs until the End button is pressed
            _k_off, _s_off, _env_off = delta._creds(S)
            if not (_k_off and _s_off):
                st.session_state["force_err"] = ("No Delta key found, so nothing can be placed on Delta Demo. "
                                                 "Add the Demo key in Settings first.")
                st.rerun()
                return
            if _env_off != "demo":
                st.session_state["force_err"] = ("This button places orders on Delta Demo only. The Delta account is "
                                                 "set to LIVE. Set it to Demo first, then press the button again.")
                st.rerun()
                return
            if not S.get("delta_enabled"):
                st.session_state["force_err"] = ("The Delta master switch is OFF, so nothing would be placed on Delta "
                                                 "Demo. Turn the master switch ON in Settings, then press the button again.")
                st.rerun()
                return
            try:
                set_settings(force_session_start=now_s.isoformat(), force_session_end=end.isoformat(),
                             force_session_demo_only=True, window_lane="RUNNING")
            except Exception as exc:                                    # noqa: BLE001
                st.error(f"Could not save: {type(exc).__name__}")
                return
            S.update({"force_session_start": now_s.isoformat(), "force_session_end": end.isoformat(),
                      "force_session_demo_only": True, "window_lane": "RUNNING"})
            read_key.clear()
            kind, text = force_place(trigger="force-hours", session_end=end)
            if kind == "success":
                st.session_state["force_note"] = (
                    "Off-hours session started. It runs until you press ⏹ End and places orders on Delta Demo "
                    f"only. Window trading was set to RUNNING. {text}")
            else:
                st.session_state["force_err"] = (
                    "Off-hours session started (runs until you press ⏹ End, Delta Demo only, window trading "
                    f"RUNNING), but no trade was placed right now: {text} The trader will take the next valid "
                    "signal by itself.")
            st.rerun()

        def end_force():
            global state
            try:
                set_settings(force_session_start=None, force_session_end=None, force_session_demo_only=False)
            except Exception as exc:                                    # noqa: BLE001
                st.error(f"Could not save: {type(exc).__name__}")
                return
            note_txt = "Force trading hours ended."
            price = live_price or state.get("last_price")
            if price:
                fresh = STORE.read("state") or engine.new_state(S)
                n = engine.close_force_trades(fresh, float(price), pd.Timestamp.now(tz="UTC").isoformat())
                if n:
                    STORE.write("state", fresh)
                    try:
                        delta.sync(STORE, S)            # close the same position on Delta when switched on
                    except Exception as exc:        # noqa: BLE001
                        print(f"[delta] {type(exc).__name__}: {exc}", flush=True)
                    read_key.clear()
                    state = fresh
                note_txt += f" Closed {n} open trade(s) at the market." if n else ""
            st.session_state["force_note"] = note_txt
            st.rerun()

        if force_allowed:
            if st.button("🌙 Trade all off-hours until you press End — Delta Demo only", key="force_off_hours",
                         disabled=f_end is not None, type="primary",
                         help="One press runs the trader through the whole non-trading time. It has no auto stop: it "
                              "runs until you press End. It sets window trading to RUNNING and sends orders to "
                              "Delta Demo only (never LIVE)."):
                start_off_hours()
            q1, q2, q3, q4 = st.columns(4)
            for _col, _mins, _label in ((q1, 30, "Start 30 min"), (q2, 60, "Start 1 hour"),
                                        (q3, 120, "Start 2 hours"), (q4, 240, "Start 4 hours")):
                if _col.button(_label, key=f"force_start_{_mins}", disabled=f_end is not None,
                               type="primary" if _mins == 60 else "secondary"):
                    start_force(_mins)
            x1, x2, x3 = st.columns(3)
            _ext_off = f_end is None or bool(S.get("force_session_demo_only"))
            if x1.button("＋30 min", key="force_ext_30", disabled=_ext_off):
                start_force(30, extend=True)
            if x2.button("＋1 hour", key="force_ext_60", disabled=_ext_off):
                start_force(60, extend=True)
            if x3.button("⏹ End force hours now", key="force_end", disabled=f_end is None):
                end_force()
        res = st.session_state.get("test_result")
        if res:                                                    # stays visible across the 5-second auto-refresh
            {"success": st.success, "warning": st.warning, "error": st.error}[res[0]](f"{res[2]} IST · {res[1]}")
        with st.expander("🔎 Why isn't it trading? (live diagnostics)"):
            rows, now_u = [], pd.Timestamp.now(tz="UTC")
            lr, iv_min = state.get("last_run_utc"), INTERVAL_MIN[S["interval"]]
            if lr:
                age_min = (now_u - pd.Timestamp(lr)).total_seconds() / 60
                fine = age_min <= iv_min * 2 + 2
                rows.append(("Background trader running", "✅" if fine else "❌",
                             f"last cycle {age_min:.0f} min ago" + ("" if fine else
                             " — too long: the Render service may be asleep or crashed. Check the Render logs and your pinger.")))
            else:
                rows.append(("Background trader running", "❌", "no cycle recorded yet"))
            if state.get("last_error"):
                rows.append(("Trader's last error", "❌", state["last_error"]))
            saved_cfg = read_key("settings")[0]
            rows.append(("Settings loaded from storage", "✅" if saved_cfg else "⚠️",
                         "saved settings found" if saved_cfg else "nothing saved yet: defaults are in use"))
            win_now = engine._in_window(S, now_u)
            days_txt = "Tue–Wed" if S.get("skip_thursday", True) else "Tue–Thu"
            rows.append(("Trading window right now", "✅" if win_now else "ℹ️",
                         f"{'inside' if win_now else 'outside'} {days_txt} 19:00–23:00 IST · trading is {S['window_lane']}"))
            f_end_now = engine.force_session_end(S, now_u)
            rows.append(("Force trading hours", "✅" if f_end_now else "ℹ️",
                         (f"ON, ends {f_end_now.tz_convert(IST).strftime('%I:%M %p')} IST — today's signals are taken "
                          f"automatically with no limit, and any open position is closed at the market when it ends")
                         if f_end_now else
                         "off — the trader only takes signals inside Tue–Thu 19:00–23:00 IST (or when you press "
                         "Force trade now)"))
            rows.append(("Exits", "ℹ️",
                         "a position is held until the opposite signal (flip), the 23:00 IST close, the end of a "
                         "Force session, or Stop · there is no moving-average exit"))
            rows.append(("Rules build running", "ℹ️", engine.RULES_BUILD +
                         " · a strong close trades its pattern's side, a rejection its level's origin"))
            rows.append(("Rules the TRADER uses", "ℹ️", f"{S['rules_mode']} · cooldown {S['cooldown_bars']} · provider {S['provider']} · "
                         f"lot ${S['lot_usd']:,.0f}"))
            rows.append(("Rules THIS PAGE uses", "✅" if rules_mode == S["rules_mode"] else "⚠️",
                         f"{rules_mode} · cooldown {cooldown_bars}" + ("" if rules_mode == S["rules_mode"] else
                         " — differs from the trader; press 'Apply these study settings' in the sidebar")))
            dd = events[events["signal_side"] != 0] if (data_ok and not events.empty) else pd.DataFrame()
            if dd.empty:
                rows.append(("Latest directional signal", "❌", "none in the loaded sample, so there is nothing to follow"))
            else:
                ls = dd.iloc[-1]
                ago_c = engine.signal_age(ls, closed["open_time"].iloc[-1], pd.Timedelta(minutes=iv_min))
                used_today = engine.auto_trades_on(state, pd.Timestamp.now(tz=IST).date())
                _cap_w = engine.max_window_trades(S)
                rows.append(("Window trades today", "✅" if (not _cap_w or used_today < _cap_w) else "❌ BLOCKS",
                             (f"{used_today} of {_cap_w} automatic window trades used today (IST) · " if _cap_w else
                              f"{used_today} automatic window trades used today (IST) · no daily limit · ") +
                             f"Force/test trades are not counted and have no daily limit · today's levels only: the "
                             f"newest signal from today is traded ({ago_c} candle(s) now) and a signal from an earlier "
                             f"day never enters; both BUY and SELL are taken"))
                rows.append(("Latest directional signal", "ℹ️",
                             f"{SIDE_LABEL.get(engine.side_for_event(ls)) or 'none'} · "
                             f"{ls['pattern'].replace(' (candidate)', '')} · "
                             f"{ls['event_time'].tz_convert(IST).strftime('%a %d %b %I:%M %p IST')} · {ago_c} candle(s) ago · "
                             f"origin {ls['origin_direction']} · level {ls['level_price']:,.2f} "
                             f"(created {pd.Timestamp(ls['level_time']).tz_convert(IST).strftime('%a %d %b %I:%M %p IST')}) · "
                             f"level invalidated: {bool(ls['level_invalidated'])}"))
                _nl = events.sort_values("level_time").iloc[-1]
                rows.append(("Newest level (study list top)", "ℹ️",
                             f"{_nl['level_price']:,.2f} · origin {_nl['origin_direction']} → "
                             f"{SIDE_LABEL.get(engine.side_for_event(_nl)) or 'none'} · created "
                             f"{pd.Timestamp(_nl['level_time']).tz_convert(IST).strftime('%a %d %b %I:%M %p IST')} · "
                             f"{_nl['pattern']}"))
                checks = [
                    ("Origin filter", S["allowed_origins"] == "Both" or ls["origin_direction"] == S["allowed_origins"],
                     f"set to '{S['allowed_origins']}'"),
                    ("'Skip events that invalidate their level'", not (S["skip_invalidated_events"] and bool(ls["level_invalidated"])),
                     f"{'ticked' if S['skip_invalidated_events'] else 'not ticked'}; this signal {'does' if ls['level_invalidated'] else 'does not'} end its level"),
                    ("Trade side (direction rule)", engine.side_for_event(ls) != 0,
                     f"{ls['pattern'].replace(' (candidate)', '')} on a {ls['origin_direction']}-origin level -> "
                     f"trade {SIDE_LABEL.get(engine.side_for_event(ls)) or 'none'}"
                     f" · a strong close trades its pattern's side, a rejection its level's origin"),
                    ("Level is from today (IST)",
                     engine.ist_date(ls["event_time"]) == pd.Timestamp.now(tz=IST).date(),
                     f"signal day {engine.ist_date(ls['event_time'])} · today {pd.Timestamp.now(tz=IST).date()} · "
                     f"levels from earlier days are never traded"),
                    ("Data currency", engine.usd_ok(S, quote_currency), f"data is {quote_currency}"),
                ]
                for name, passed, detail in checks:
                    rows.append((f"Rule: {name}", "✅" if passed else "❌ BLOCKS", detail))
            recent = state.get("signals", [])[-4:][::-1]
            for x in recent:
                rows.append(("Trader's recent decision", "ℹ️", f"{x['side']} {x['pattern'].replace(' (candidate)', '')} → {x['action']}"))
            st.dataframe(pd.DataFrame(rows, columns=["Check", "Result", "Detail"]), width="stretch", hide_index=True)
            st.caption("Read-only: this panel never places trades. A ❌ BLOCKS line is the reason the trader skips the "
                   "newest signal — the Force button is blocked by the same lines, except the trading window, which your "
                   f"click overrides, and the {engine.max_window_trades(S)}-per-day cap"
                   f"{'' if engine.max_window_trades(S) else ' (now unlimited)'}, which does not apply to it.")
        st.caption("A forced trade shows the trigger 'manual'; a worker trade shows 'auto' or 'startup'. "
                   "Force trade places one trade immediately at the live price. Your click is the consent for one rule "
                   "only — the Tue–Thu 19:00–23:00 IST trading hours — so it trades outside the window too, and that "
                   "trade has no 23:00 close. It is never counted in the automatic window cap, so the test lane is "
                   "unlimited. Everything else still applies: trading must be RUNNING, the side follows the direction "
                   "rule (strong close -> its pattern's side, rejection -> its level's origin), your settings filters are "
                   "checked, and only one position is held at a time. "
                   "Force works from TODAY's levels only: it takes today's newest SIGNAL (a strong close or a "
                   "rejection), whichever side the rule gives, and enters at the live price, so yesterday's signal is "
                   "never carried into today. A bare level touch is not a signal, so it is never forced. When nothing "
                   "from today matches, it places nothing and says why.")
        mode = st.radio("Show", ["All", "WINDOW"], horizontal=True)
        sm = engine.account_summary(state, mode, price_for_pnl)
        a1, a2, a3 = st.columns(3)
        a1.metric("Equity (INR)", inr(sm["equity"]), inr_signed(sm["equity"] - sm["initial"]))
        a2.metric("Balance (realized, INR)", inr(sm["balance"]))
        a3.metric("Unrealized P&L (INR)", inr_signed(sm["unrealized"]))
        b1, b2, b3 = st.columns(3)
        b1.metric("Open / closed trades", f"{sm['open']} / {sm['closed']}")
        b2.metric("Win rate", "-" if sm["win_rate"] is None else f"{sm['win_rate']:.0f}%")
        b3.metric("Realized P&L (INR)", inr_signed(sm["realized"]))
        st.caption(f"Money is shown in INR at ₹{INR:,.2f} per $1 ({RATE_LABEL}). "
                   f"USD: equity ${sm['equity']:,.2f} · balance ${sm['balance']:,.2f} · "
                   f"unrealized ${sm['unrealized']:+,.2f} · realized ${sm['realized']:+,.2f}. Prices stay in USD.")
        curve = sm["curve"]
        cfig = go.Figure()
        if len(curve):
            xs = [ist_naive(curve["time"]).iloc[0] - pd.Timedelta(minutes=5)] + list(ist_naive(curve["time"]))
            ys = [sm["initial"] * INR] + [b * INR for b in curve["balance"]]
            cfig.add_trace(go.Scatter(x=xs, y=ys, mode="lines+markers", line_shape="hv", name="Balance (INR)"))
        cfig.update_layout(template="plotly_dark", height=260 if compact else 340, yaxis_title="Balance (INR)",
                           xaxis_title="Time (IST)", margin=dict(l=10, r=10, t=20, b=10),
                           paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                           uirevision="btc-equity-curve")
        st.plotly_chart(cfig, width="stretch")
        td = engine.trades_df(state, mode)
        st.subheader("Open positions")
        opened = td[td["status"] == "OPEN"].copy() if not td.empty else td
        if opened is None or len(opened) == 0:
            st.caption("No open positions.")
        else:
            if price_for_pnl:
                opened["unrealized_usd"] = opened["qty"] * (price_for_pnl - opened["entry_price"]) * opened["side_num"]
                opened["unrealized_inr"] = opened["unrealized_usd"] * INR
            opened["entry_ist"] = ist_str(opened["entry_time"])
            opened["closes_at_ist"] = [ist_str(pd.Series([pd.Timestamp(w)]))[0] if isinstance(w, str) and w else "flip or Stop"
                                       for w in opened.get("window_end", [None] * len(opened))]
            open_cols = [c for c in ["id", "mode", "trigger", "side", "pattern", "origin_direction", "level_price",
                                     "entry_ist", "entry_price", "stop_price", "target_price", "closes_at_ist",
                                     "unrealized_inr", "unrealized_usd"] if c in opened.columns]
            show_df(opened[open_cols].round(4),
                    [c for c in ["id", "trigger", "side", "origin_direction", "level_price", "entry_price",
                                 "stop_price", "target_price", "unrealized_inr"] if c in opened.columns],
                    compact)


# ================================================================= LIVE P&L TAB
pnl_fragment()
state, state_err = read_key("state")
state = state or engine.new_state(S)

# ================================================================= ACTIVITY TAB
with tab_act:
    st.subheader("Trades")
    td = engine.trades_df(state, "All")
    if td.empty:
        st.caption("No trades yet. Trades appear here once the worker sees a signal inside the trading window.")
    else:
        td = td.sort_values("entry_time", ascending=False).copy()
        td["entry_ist"] = ist_str(td["entry_time"])
        td["exit_ist"] = ist_str(td["exit_time"]).fillna("") if td["exit_time"].notna().any() else ""
        td["pnl_inr"] = td["pnl_usd"] * INR if "pnl_usd" in td.columns else float("nan")
        cols = ["id", "mode", "trigger", "status", "side", "pattern", "origin_direction", "level_invalidated", "entry_ist",
                "entry_price", "stop_price", "first_target_price", "target_price", "lots", "qty", "exit_ist",
                "exit_price", "exit_reason", "partial_done", "partial_exit_price", "partial_pnl_usd",
                "r_multiple", "bars_held", "pnl_inr", "pnl_usd", "future_high_excursion_pct", "source"]
        out = td[[c for c in cols if c in td.columns]].round(4)
        show_df(out, ["id", "mode", "side", "entry_ist", "exit_reason", "pnl_inr", "pnl_usd",
                      "future_high_excursion_pct"], compact)
        st.download_button("Download trades CSV (IST)", data=out.to_csv(index=False).encode("utf-8"),
                           file_name="paper_trades_ist.csv", mime="text/csv")
    st.subheader("Recent signals seen by the trader")
    sg = pd.DataFrame(state.get("signals", []))
    if sg.empty:
        st.caption("No signals recorded by the worker yet.")
    else:
        sg["event_time"] = pd.to_datetime(sg["event_time"], utc=True, format="ISO8601")
        sg["time_ist"] = ist_str(sg["event_time"])
        sg = sg.sort_values("event_time", ascending=False)
        show_df(sg[["time_ist", "side", "pattern", "price", "origin_direction", "level_invalidated",
                    "in_trade_window", "action"]].round(4), ["time_ist", "side", "in_trade_window", "action"], compact)

# ================================================================= SETTINGS TAB
with tab_set:
    st.subheader("Storage connection (Upstash Redis)")
    url_now, _, origin = storemod.get_creds()
    st.caption({"env": "Connected via environment variables (permanent).",
                "saved": "Connected via credentials saved on this server (lost if the server is rebuilt — "
                         "use environment variables to make it permanent).",
                None: "Not connected: using a local file (lost on restart on free hosting)."}[origin])
    env_seen = sorted(k for k in os.environ
                      if any(t in k.upper() for t in ("UPSTASH", "DELTA", "KV_REST", "REDIS")))
    with st.expander("Host variable names the app can see (names only, no values)"):
        st.caption("These variable names exist in the app's environment right now: "
                   + (", ".join(env_seen) if env_seen else "NONE. No matching variable was found.")
                   + ". Upstash needs UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN. "
                   "Delta needs DELTA_API_KEY, DELTA_API_SECRET and (optional) DELTA_ENV. "
                   "On Voroa each variable must be on at runtime (turn OFF the Build-time switch). "
                   "After you change or link variables, redeploy the service so it reads them.")
    if origin == "env":
        host = (url_now or "").replace("https://", "").split(".")[0]
        st.success(f"Connected via environment variables ✓ (database {host[:4]}…{host[-3:]}). "
                   "Nothing to enter here.")
        if st.button("Test connection"):
            try:
                _u, _t, _ = storemod.get_creds()
                storemod.test_connection(_u, _t)
                st.success("Connection works: a test write and read succeeded.")
            except Exception as exc:                            # noqa: BLE001
                st.error(f"Connection failed: {type(exc).__name__}. Check the variables on your host.")
    else:
        with st.form("conn"):
            up_url = st.text_input("Upstash REST URL", placeholder="https://xxxx.upstash.io")
            up_token = st.text_input("Upstash REST token", type="password")
            go_save = st.form_submit_button("Save & test connection")
        if go_save:
            if not up_url or not up_token:
                st.error("Enter both the REST URL and the token.")
            else:
                try:
                    storemod.test_connection(up_url, up_token)
                    storemod.save_creds(up_url, up_token)
                    read_key.clear()
                    st.success("Connected and saved. The background trader will use it on its next cycle. "
                               "For permanence also add them as UPSTASH_REDIS_REST_URL / UPSTASH_REDIS_REST_TOKEN on your host.")
                except Exception as exc:                        # noqa: BLE001
                    st.error(f"Connection failed: {type(exc).__name__}. Check the URL and token.")
    if origin == "saved" and st.button("Remove saved connection"):
        storemod.clear_creds()
        read_key.clear()
        st.rerun()
    st.caption("Tokens are never shown or logged. No exchange or trading credentials are ever needed — market data is public.")

    st.subheader("Demo trader settings")
    c1, c2 = st.columns(2)
    lot_usd = c1.number_input("Lot size (USD notional) — other providers", 1.0, 100000.0,
                              float(S["lot_usd"]), 1.0)
    size_lots = c2.number_input("Quantity (lots) — Delta BTCUSD, 1 lot = 0.001 BTC", 1, 100000,
                                int(S.get("size_lots", 1)), 1)
    st.caption("Delta data trades the **lot quantity** above, the same way the Delta app takes a quantity: "
               "1 lot = 0.001 BTC (about $59 at $59,000), 10 lots = 0.01 BTC. The USD figure is used only by "
               "the other providers, and the fee follows whichever size is actually traded.")
    initial_balance_inr = c2.number_input("Initial balance (₹, applies on account reset)", 1000.0, 1_000_000_000.0,
                                          round(float(S["initial_balance"]) * INR, 0), 1000.0)
    initial_balance = float(initial_balance_inr) / INR
    fee_pct = c1.number_input("Fee per side (%) — simulated", 0.0, 1.0, float(S["fee_pct"]), 0.01)
    usd_inr_set = c2.number_input("USD → INR rate (0 = use the auto-captured rate)", 0.0, 1000.0,
                                  float(S.get("usd_inr", 0.0)), 0.01)
    st.caption(f"The balance is stored as **${initial_balance:,.2f}** at ₹{INR:,.2f}/$ and shown in rupees "
               f"everywhere. A saved rate above is used instead of the live one, so the rupee figures stay put.")
    max_hold_bars = st.number_input("Max holding candles (0 = hold until the 11pm close or the opposite signal)",
                                    0, 500, int(S["max_hold_bars"]), 1)
    max_window_trades = st.number_input("Max automatic window trades per IST day (0 = unlimited; Force/test has no limit)",
                                        0, 50, int(engine.max_window_trades(S)), 1)
    tp_rr = st.number_input("Final target for the rest of the lot (× the stop distance) — 1.5 means "
                            "the rest runs to 1.5R after the 1:1 part is booked",
                            0.5, 5.0, float(S.get("tp_rr", 1.5) or 1.5), 0.1)
    partial_tp_pct = st.number_input("Close this % of the lot at the 1:1 target (0 = off; the stop of "
                                     "the rest moves to a fee-safe price at or past the entry)",
                                     0, 95, int(float(S.get("partial_tp_pct", 75.0) or 0)), 5)
    min_profit_inr = st.number_input("Minimum profit to lock after fees (₹) — after the 75% close the stop "
                                     "moves so the whole trade nets at least this, fees included (0 = break-even after fees)",
                                     0.0, 100000.0, float(S.get("min_profit_after_fees_inr", 0.0) or 0.0), 5.0)
    trend_filter_1h = st.checkbox("1h 20-EMA trend filter — above the 1h 20-EMA: BUY only; below it: SELL only; "
                                  "against-trend signals are skipped (auto and Force)",
                                  value=bool(S.get("trend_filter_1h", True)))
    trail_after_1r = st.checkbox("Trail the stop after 1:1 — the stop moves to the lowest low (BUY) / highest high "
                                 "(SELL) of the last N closed 5m candles, only forward",
                                 value=bool(S.get("trail_after_1r", True)))
    trail_candles = st.number_input("Trailing stop candles (N) — last N closed candles", 1, 20,
                                    int(S.get("trail_candles", 2) or 2), 1)
    trail_keep_target = st.checkbox("Keep the 1.5R final target while the stop trails",
                                    value=bool(S.get("trail_keep_target", True)))
    swing_lookback = st.number_input("Previous structure lookback for the stop (candles back from the "
                                     "entry candle; stop = lowest low for a BUY, highest high for a SELL, "
                                     "of these candles)",
                                     2, 50, int(S.get("swing_lookback", 10) or 10), 1)
    entry_at_level = st.checkbox("Enter at the level candle instead of the signal (off by default) — the "
                                 "trade then opens at the level price on the level's own side, at that "
                                 "candle's close, and no signal is waited for",
                                 value=bool(S.get("entry_at_level", False)))
    skip_thursday = st.checkbox("Skip Thursday — trade only Tuesday and Wednesday (no new entries on Thursday)",
                                value=bool(S.get("skip_thursday", True)))
    carry_in = st.checkbox("When the window opens, also use that day's newest signal from earlier "
                           "(off by default: it chased an old level at the current price)",
                           value=bool(S.get("carry_in_signal", False)))
    force_hours_enabled = st.checkbox("Allow the Force trading hours buttons (Live P&L tab) — unlimited "
                                      "automatic entries while a session runs",
                                      value=bool(S.get("force_hours_enabled", True)))
    st.caption("Entry timing: the trade opens at the **signal candle's close** — a strong close past the "
               "level, or a rejection at it — on the signal's own side. There is no gap filter: the entry "
               "is taken however far it is past its level. If you tick "
               "**Enter at the level candle**, a new level becomes the entry instead: the trade opens at the "
               "level price, on the level's origin side, at that candle's close, with no signal waited for. "
               "Every trade carries a stop at the previous structure: for a BUY the lowest low, for a "
               "SELL the highest high, of the last N candles up to and including the signal candle (N = "
               "'Previous structure lookback', default 10 = 50 minutes). "
               "**1h 20-EMA trend filter** (on by default): close above the 1h 20-EMA = BUY signals only, "
               "below = SELL signals only, against-trend signals are skipped. When the price reaches 1:1, "
               "75% of the lot is closed there and the stop of the rest moves to the fee-safe entry price; "
               "after that the stop **trails the last 2 closed 5m candles** (lowest low for a BUY, highest "
               "high for a SELL; forward only) while the 1.5R target stays active. The rest runs to the "
               "1.5R target, the trailed stop, the opposite signal, or 11:00pm IST, whichever comes first. "
               "the opposite signal, or 11:00pm IST, whichever comes first. "
               "One position only: it flips on the opposite signal and closes at 11:00pm IST either way. "
               "Thursday is skipped by default (Tue and Wed only). The old-signal carry-in at the window's "
               "first cycle is OFF by default (tick it to use the day's newest earlier signal at the current "
               "price). "
               "Start / Pause / Stop are on the Live P&L tab.")
    origins = ["Both", "Bullish", "Bearish"]
    allowed_origins = st.selectbox("Only trade levels with origin direction", origins,
                                   index=origins.index(S["allowed_origins"]))
    skip_inv = st.checkbox("Skip events that invalidate their level (breakout events)",
                           value=bool(S["skip_invalidated_events"]))
    allow_usd = st.checkbox("Allow trading on USD data (Delta perp, Coinbase, Kraken)",
                            value=bool(S["allow_usd_fallback"]))
    sleep_outside = st.checkbox("Let Render sleep outside the trade window (saves free hours; needs an outside "
                                "pinger scheduled for Tue–Thu evenings)", value=bool(S["sleep_outside_window"]))
    use_sidebar = st.checkbox("Also save the current sidebar study settings for the trader", value=True)
    saved = st.button("Save settings")
    _ts_new = dict(lot_usd=float(lot_usd), size_lots=int(size_lots), usd_inr=float(usd_inr_set),
                   fee_pct=float(fee_pct), max_hold_bars=int(max_hold_bars),
                   max_window_trades=int(max_window_trades), tp_rr=float(tp_rr),
                   partial_tp_pct=float(partial_tp_pct), min_profit_after_fees_inr=float(min_profit_inr),
                   trend_filter_1h=bool(trend_filter_1h), trail_after_1r=bool(trail_after_1r),
                   trail_candles=int(trail_candles), trail_keep_target=bool(trail_keep_target),
                   swing_lookback=int(swing_lookback), entry_at_level=bool(entry_at_level),
                   skip_thursday=bool(skip_thursday), carry_in_signal=bool(carry_in),
                   force_hours_enabled=bool(force_hours_enabled), allowed_origins=allowed_origins,
                   skip_invalidated_events=bool(skip_inv), allow_usd_fallback=bool(allow_usd),
                   sleep_outside_window=bool(sleep_outside))
    _ts_saved = engine.merge_settings(read_key("settings")[0])
    _ts_diff = {}
    for _k, _v in _ts_new.items():
        _old = _ts_saved.get(_k)
        if isinstance(_v, float):
            if _old is None or abs(float(_old) - _v) > 0.005:
                _ts_diff[_k] = _v
        elif _old != _v:
            _ts_diff[_k] = _v
    if round(float(_ts_saved.get("initial_balance", 0)) * INR, 0) != round(float(initial_balance_inr), 0):
        _ts_diff["initial_balance"] = float(initial_balance)
    if _ts_diff:
        if _save_now(**_ts_diff):                            # auto-save every change, no Save click needed
            S.update(_ts_diff)
            st.caption("Saved automatically to the database.")
        else:
            st.error("Could not save your change. Check the Storage connection and try again.")
    if saved:
        try:
            new = engine.merge_settings(STORE.read("settings"))              # fresh copy, not the cached one
            new.update(lot_usd=lot_usd, size_lots=int(size_lots), initial_balance=initial_balance,
                       usd_inr=float(usd_inr_set),
                       fee_pct=fee_pct, max_hold_bars=int(max_hold_bars),
                       max_window_trades=int(max_window_trades),
                       tp_rr=float(tp_rr), partial_tp_pct=float(partial_tp_pct),
                       min_profit_after_fees_inr=float(min_profit_inr),
                       trend_filter_1h=bool(trend_filter_1h), trail_after_1r=bool(trail_after_1r),
                       trail_candles=int(trail_candles), trail_keep_target=bool(trail_keep_target),
                       swing_lookback=int(swing_lookback),
                       entry_at_level=bool(entry_at_level),
                       skip_thursday=bool(skip_thursday),
                       carry_in_signal=bool(carry_in),
                       pnl_fix_v1=True,
                       force_hours_enabled=bool(force_hours_enabled),
                       allowed_origins=allowed_origins,
                       skip_invalidated_events=skip_inv, allow_usd_fallback=allow_usd,
                       sleep_outside_window=sleep_outside)
            if use_sidebar:
                new.update(study_values)
            STORE.write("settings", new)
            read_key.clear()
            st.success("Settings saved.")
        except Exception as exc:                                # noqa: BLE001
            st.error(f"Could not save settings: {type(exc).__name__}")
    fc1, fc2 = st.columns([4, 1])
    fc1.caption(f"Auto USD → INR capturer: **₹{FX_RATE:,.2f} per $1**, captured {fx_ist(FX_WHEN)} "
                f"from {FX_SOURCE}. It refreshes itself every hour and is stored with the account. "
                + ("Your saved rate above overrides it." if RATE_SET > 0
                   else "This is the rate used in every rupee figure."))
    if fc2.button("Refresh rate now"):
        rate, source, when = providers.usd_inr_quote()
        try:
            STORE.write(FX_KEY, {"rate": rate, "captured_utc": when, "source": source})
        except Exception as exc:                            # noqa: BLE001
            st.warning(f"Could not store the rate: {type(exc).__name__}")
        auto_usd_inr.clear()
        st.rerun()
    st.caption(f"Trader currently uses: {S['interval']} candles · impulse ≥ {S['impulse_atr']}×ATR · "
               f"provider {S['provider']} · one position, flips on the opposite signal · "
               f"max hold {S['max_hold_bars'] or 'none'} · observe {S['forward_bars']} bars · "
               f"{S.get('size_lots', 1)} lot(s) of 0.001 BTC on Delta · ${S['lot_usd']:,.0f} notional elsewhere · "
               f"₹{INR:,.2f}/$")

    with st.expander("🌐 The internet address this app uses (for the Delta whitelist)"):
        st.caption("Delta reads the address of the machine that sends the order. A trading key only works "
                   "from addresses you allow, and Delta only allows addresses that are in India. "
                   "This is the address this app sends orders from.")
        ip_info, ip_errors = outbound_address()
        if ip_info:
            ip_country = ip_info["country"]
            ip_where = providers.COUNTRY_NAMES.get(ip_country, ip_country or "an unknown country")
            ic1, ic2 = st.columns([3, 1])
            with ic1:
                st.code(ip_info["ip"], language=None)
                if ip_country == "IN":
                    st.success(f"This address is in {ip_where}. You can paste it into the Delta whitelist box.")
                else:
                    st.error(f"This address is in {ip_where}, not India. Delta will refuse orders sent from here.")
                st.caption(f"Checked {pd.Timestamp.now(tz=IST).strftime('%d %b %Y %I:%M %p IST')} with "
                           f"{ip_info['source']}"
                           + (f" · network owner: {ip_info['org']}" if ip_info["org"] else "")
                           + ". The address can change when the app restarts or moves to another machine.")
            if ic2.button("Check again", key="ip_check_again"):
                outbound_address.clear()
                st.rerun()
        else:
            st.warning("Could not read this app's internet address right now.")
        if ip_errors:
            with st.expander("Lookup details"):
                st.code("\n".join(ip_errors), language=None)
        st.caption("If the address changes after you create the key, Delta rejects the order with "
                   "'ip not whitelisted'. No money moves. Add the new address in Delta, then trade again.")

    st.markdown("---")
    st.subheader("🔌 Delta Exchange orders (demo or live)")
    _dk_now, _ds_now, _denv_now = delta._creds(S)
    _denv_txt = delta.ENV_LABEL[_denv_now]
    st.caption("Voroa can place the orders on Delta by itself: the entry, the stop, the target, the 75% close "
               "at 1:1 and the stop move to the fee-safe price. It uses this server's internet address (see the "
               "internet address box above). Start with Demo (fake money). Keep the master switch OFF while "
               "you test the connection.")
    _d_from_env = bool(str(os.environ.get("DELTA_API_KEY") or "").strip()
                       and str(os.environ.get("DELTA_API_SECRET") or "").strip())
    _denv_env_set = bool(str(os.environ.get("DELTA_ENV") or "").strip())
    _dtest = S.get("delta_test") if isinstance(S.get("delta_test"), dict) else {}
    if _dk_now and _ds_now:
        _src_txt = "host environment variables (permanent)" if _d_from_env else "saved in the database"
        st.success(f"Connection credentials: found — {_src_txt} · account: {_denv_txt} · "
                   f"master switch: {'ON' if S.get('delta_enabled') else 'OFF'}")
        if _d_from_env:
            st.caption("The Delta API key and secret come from the host environment variables "
                       "(DELTA_API_KEY, DELTA_API_SECRET). No entry is needed here.")
        _kinfo = delta.key_info(S)
        if _kinfo:
            st.caption(_kinfo + " Compare this with the key in your Delta account (same start, same end, "
                       "same lengths).")
    else:
        st.warning("The host environment variables DELTA_API_KEY and DELTA_API_SECRET are not set. "
                   "Add them on Voroa, or paste a key below as a fallback.")
    if _dtest.get("text"):
        try:
            _twhen = pd.Timestamp(_dtest.get("at")).tz_convert(IST).strftime("%d %b %Y %I:%M %p IST")
        except Exception:                                       # noqa: BLE001
            _twhen = str(_dtest.get("at") or "-")
        st.caption(f"Last connection test ({_twhen}): " + ("✓ " if _dtest.get("ok") else "✗ ")
                   + str(_dtest.get("text")))
    _dk_ph = "saved — leave empty to keep it" if _dk_now else "paste the API key"
    _ds_ph = "saved — leave empty to keep it" if _ds_now else "paste the API secret"
    with st.form("delta_form"):
        if _d_from_env:
            dk_new, ds_new = "", ""                              # keys come from the host: hide the boxes
        else:
            dk_new = st.text_input("Delta API key", type="password", placeholder=_dk_ph)
            ds_new = st.text_input("Delta API secret", type="password", placeholder=_ds_ph)
        save_delta = st.form_submit_button("Save Delta settings")
    if not (_d_from_env and _denv_env_set):
        def _delta_env_changed():
            want = "live" if str(st.session_state.get("delta_env_box", "Demo")).startswith("LIVE") else "demo"
            if _save_now(delta_env=want):
                S["delta_env"] = want
                st.session_state["delta_note"] = ("success", f"Delta account saved: {delta.ENV_LABEL[want]}.")
            else:
                st.session_state["delta_note"] = ("error", "Could not save the Delta account. Check the Storage connection.")
        _env_opts = ["Demo (fake money)", "LIVE (real money)"]
        _env_cur = "LIVE (real money)" if _denv_now == "live" else "Demo (fake money)"
        st.selectbox("Delta account for this key", _env_opts, index=_env_opts.index(_env_cur),
                     key="delta_env_box", on_change=_delta_env_changed)
    else:
        st.caption(f"Delta account: {_denv_txt} — set by the host variable DELTA_ENV.")

    def _delta_switch_changed():
        want = bool(st.session_state.get("delta_enabled_box"))
        _k_chk, _s_chk, _ = delta._creds(S)
        if want and not (_k_chk and _s_chk):
            st.session_state["delta_enabled_box"] = False
            st.session_state["delta_note"] = ("error", "Add the Delta API key and secret first. "
                                                         "The master switch stays OFF.")
            return
        chg = {"delta_enabled": want}
        if want and not S.get("delta_enabled"):
            chg["delta_enabled_at"] = pd.Timestamp.now(tz="UTC").isoformat()
        if _save_now(**chg):
            S.update(chg)
            st.session_state["delta_note"] = ("success", "Delta master switch is now " + ("ON." if want else "OFF."))
        else:
            st.session_state["delta_enabled_box"] = not want
            st.session_state["delta_note"] = ("error", "Could not save the master switch. Check the Storage connection.")

    st.checkbox("Master switch: let Voroa send the orders to Delta by itself for new trades (start with Demo)",
                value=bool(S.get("delta_enabled")), key="delta_enabled_box", on_change=_delta_switch_changed)

    def _delta_entry_changed():
        want = "limit" if st.session_state.get("delta_entry_limit_box") else "market"
        if _save_now(delta_entry_mode=want):
            S["delta_entry_mode"] = want
            st.session_state["delta_note"] = (
                "success", "Delta entry order: " + ("post-only limit (maker fee)." if want == "limit"
                                                    else "market (taker fee)."))
        else:
            st.session_state["delta_entry_limit_box"] = (want != "limit")
            st.session_state["delta_note"] = ("error", "Could not save the entry order type. Check the Storage connection.")

    st.checkbox("Limit entry: place the entry as a post-only limit order at the paper entry price "
                "(maker fee 0.02% instead of 0.05% taker)",
                value=str(S.get("delta_entry_mode") or "market") == "limit",
                key="delta_entry_limit_box", on_change=_delta_entry_changed)
    st.caption("With 'Limit entry' ticked, the entry and the target both rest in the order book (maker 0.02% "
               "each side = about 0.04% for a round trip, plus 18% GST). A limit entry is not always filled: "
               "the order waits at the paper entry price, and fills only when the price comes back to it. "
               "If the price runs away, the order is cancelled (post-only never pays the taker fee) and the "
               "trade stays on paper only. If the paper trade closes first, Voroa cancels the waiting order. "
               "The stop is still a market order, so a stop-out pays the taker fee (0.05%).")
    _dnote = st.session_state.pop("delta_note", None)
    if _dnote:
        (st.success if _dnote[0] == "success" else st.error)(_dnote[1])
    if save_delta:
        try:
            cur = engine.merge_settings(STORE.read("settings"))
            _env_k, _env_s, _ = delta._creds({})
            cur_key = delta._clean(dk_new) or _env_k or delta._clean(cur.get("delta_api_key"))
            cur_sec = delta._clean(ds_new) or _env_s or delta._clean(cur.get("delta_api_secret"))
            if not (cur_key and cur_sec):
                st.error("Enter both the Delta API key and the API secret, or set DELTA_API_KEY and "
                         "DELTA_API_SECRET as environment variables, then save.")
            else:
                if not (_env_k and _env_s and not delta._clean(dk_new)):    # keys from the environment stay there
                    cur["delta_api_key"] = cur_key
                    cur["delta_api_secret"] = cur_sec
                STORE.write("settings", cur)
                read_key.clear()
                S.update(cur)
                st.success("Delta key saved. Master switch is " + ("ON." if cur.get("delta_enabled") else "OFF."))
                st.rerun()
        except Exception as exc:                                # noqa: BLE001
            st.error(f"Could not save the Delta settings: {type(exc).__name__}")
    db1, db2 = st.columns(2)
    if db1.button("Test Delta connection"):
        _t_at = pd.Timestamp.now(tz="UTC").isoformat()
        try:
            cur = engine.merge_settings(STORE.read("settings"))
            _t_msg = delta.test_connection(cur)
            st.success(_t_msg)
            _save_now(delta_test={"at": _t_at, "ok": True, "text": str(_t_msg)[:400]})
        except delta.DeltaError as exc:
            st.error(str(exc))
            _save_now(delta_test={"at": _t_at, "ok": False, "text": str(exc)[:400]})
        except Exception as exc:                                # noqa: BLE001
            st.error(f"Delta test failed: {type(exc).__name__}: {exc}")
            _save_now(delta_test={"at": _t_at, "ok": False, "text": f"{type(exc).__name__}: {exc}"[:400]})
    if db2.button("Remove the saved Delta key"):
        try:
            cur = engine.merge_settings(STORE.read("settings"))
            _env_k, _env_s, _ = delta._creds({})
            if not (_env_k and _env_s):
                cur["delta_api_key"] = ""
                cur["delta_api_secret"] = ""
            cur["delta_enabled"] = False
            STORE.write("settings", cur)
            read_key.clear()
            if _env_k and _env_s:
                st.warning("Master switch is OFF. The keys come from environment variables, so they stay. "
                           "Remove DELTA_API_KEY and DELTA_API_SECRET on Voroa to delete them.")
            else:
                st.warning("The Delta key was removed and the master switch is OFF. Orders already open on Delta "
                           "are not touched by this.")
            st.rerun()
        except Exception as exc:                                # noqa: BLE001
            st.error(f"Could not save: {type(exc).__name__}")
    _dstat = state.get("delta_status") or {}
    if _dstat:
        try:
            _dwhen = pd.Timestamp(_dstat.get("at")).tz_convert(IST).strftime("%d %b %Y %I:%M %p IST")
        except Exception:                                       # noqa: BLE001
            _dwhen = str(_dstat.get("at") or "-")
        st.caption(f"Last Delta pass ({_dwhen}): {_dstat.get('text') or '-'}")
    _d_notes = []
    for _t in state.get("trades", []):
        _dd = _t.get("delta") or {}
        if isinstance(_dd, dict) and (_dd.get("error") or _dd.get("close_error")) and _t.get("status") == "OPEN":
            _d_notes.append(f"Trade #{_t.get('id')}: {_dd.get('error') or _dd.get('close_error')}")
    for _note in _d_notes[-3:]:
        st.warning(_note)
    st.caption("Orders are sent only for trades opened AFTER the master switch is turned on. Each Delta trade "
               "gets a market entry (or a post-only limit entry when 'Limit entry' is ticked), a reduce-only stop "
               "and a reduce-only target (a limit order). At the 1:1 target the 75% "
               "part is closed on Delta and the stop of the rest moves to the fee-safe break-even price. "
               "Delta lots are whole contracts (1 lot = 0.001 BTC), so with 1 lot nothing is closed at 1:1: "
               "the stop of the whole lot moves to break-even instead. With 4 lots, 3 are closed and 1 runs. "
               "If a stop cannot be placed after the entry fills, Voroa closes the position at once and "
               "sends you a phone message.")

    with st.expander("📱 Phone message when a trade opens or closes (free)"):
        st.markdown("**Telegram (recommended)** — free, and no shared daily limit.")
        st.caption(f"Telegram saved now: **{'yes' if (S.get('notify_telegram_token') and engine._telegram_chats(S)) else 'not set'}**"
                   + (f" · chat IDs {', '.join(engine._telegram_chats(S))}" if engine._telegram_chats(S) else ""))
        st.caption("More than one phone: put each chat ID, separated by a comma. To add your brother, "
                   "ask him to send any message to the bot. The bot replies with his chat ID. "
                   "Paste that ID here after yours.")
        def _tg_save():
            tok_v = str(st.session_state.get("tg_tok_box") or "").strip()
            chat_v = str(st.session_state.get("tg_chat_box") or "").strip()
            if _save_now(notify_telegram_token=tok_v, notify_telegram_chat=chat_v):
                S["notify_telegram_token"] = tok_v
                S["notify_telegram_chat"] = chat_v
            else:
                st.session_state["tg_note"] = ("error", "Could not save the Telegram fields. "
                                                         "Check the Storage connection.")
        st.text_input("Telegram bot token", value=str(S.get("notify_telegram_token") or ""),
                      type="password", placeholder="123456789:AA...", key="tg_tok_box", on_change=_tg_save)
        st.text_input("Telegram chat IDs (comma between two IDs)", value=str(S.get("notify_telegram_chat") or ""),
                      placeholder="8997729533, 1234567890", key="tg_chat_box", on_change=_tg_save)
        _tgnote = st.session_state.pop("tg_note", None)
        if _tgnote:
            (st.success if _tgnote[0] == "success" else st.error)(_tgnote[1])
        save_tg = st.button("Save Telegram and send a test")
        if save_tg:
            import re as _re
            tok_clean = str(st.session_state.get("tg_tok_box") or "").strip()
            raw_chat = str(st.session_state.get("tg_chat_box") or "").strip()
            pieces = [x for x in raw_chat.replace(";", ",").replace(",", " ").split() if x]
            bad = [x for x in pieces if not _re.match(r"^-?\d+$", x)]
            chat_list = engine._telegram_chats({"notify_telegram_chat": raw_chat})
            tg_error = None
            tg_sent_to, tg_failed = [], []
            if bad:
                tg_error = f"These chat IDs are not numbers: {', '.join(bad)}"
            elif bool(tok_clean) != bool(chat_list):
                tg_error = "Fill both the bot token and the chat ID, or leave both empty to turn Telegram off."
            elif tok_clean and chat_list:
                for cid in chat_list:
                    try:
                        providers.telegram_send(tok_clean, cid, "Test from your trader",
                                                "If you see this, phone messages work. You get one when a trade "
                                                "opens, one at the 1:1 target, and one when it closes.")
                        tg_sent_to.append(cid)
                    except Exception as exc:                    # noqa: BLE001
                        tg_failed.append(f"{cid}: {type(exc).__name__}: {exc}")
                if not tg_sent_to:
                    tg_error = "; ".join(tg_failed)
            if tg_error:
                st.error("The values are saved, but the test message did not go out: " + tg_error +
                         ". Check the token, the chat IDs, and that each phone sent a message to your bot in Telegram.")
            else:
                current = engine.merge_settings(STORE.read("settings"))
                current["notify_telegram_token"] = tok_clean
                current["notify_telegram_chat"] = ", ".join(chat_list)
                STORE.write("settings", current)
                read_key.clear()
                S["notify_telegram_token"] = tok_clean
                S["notify_telegram_chat"] = ", ".join(chat_list)
                st.success("Saved." + (f" A test message was sent to: {', '.join(tg_sent_to)}." if tg_sent_to
                                       else " Telegram messages are now off."))
                if tg_failed:
                    st.warning("Saved, but the test did not reach: " + "; ".join(tg_failed) +
                               ". Check that this chat sent a message to the bot in Telegram.")
        st.caption("When Telegram is set, Telegram is used and the ntfy topic below is ignored. "
                   "Any message sent to the bot from a saved chat gets a status reply. "
                   "A chat that is not saved yet gets its own chat ID back, so you can add it. "
                   "The app stays awake to answer and to send a message when a new signal is picked.")
        st.markdown("**ntfy (old option)**")
        st.caption("Install the free app **ntfy** on your phone (Play Store or App Store). In the app, "
                   "tap **+** and type a topic name that only you know. Type the same name here and save. "
                   "Then you get one message on your phone when a trade opens and one when it closes. "
                   "No account, no card, no cost.")
        st.caption(f"Topic saved now: **{S.get('notify_topic') or 'not set'}**")
        def _topic_save():
            _tv = str(st.session_state.get("ntfy_topic_box") or "").strip()
            if _save_now(notify_topic=_tv):
                S["notify_topic"] = _tv
            else:
                st.session_state["ntfy_note"] = ("error", "Could not save the topic. Check the Storage connection.")
        st.text_input("Topic name (letters, numbers, - and _)",
                      value=str(S.get("notify_topic") or ""),
                      placeholder="btc-trader-7f3k9x", key="ntfy_topic_box", on_change=_topic_save)
        _ntnote = st.session_state.pop("ntfy_note", None)
        if _ntnote:
            (st.success if _ntnote[0] == "success" else st.error)(_ntnote[1])
        save_topic = st.button("Save topic and send a test")
        if save_topic:
            clean = str(st.session_state.get("ntfy_topic_box") or "").strip()
            test_sent = False
            test_error = None
            if clean:
                try:
                    providers.notify_send(clean, "Test from your trader",
                                          "If you see this, phone messages work. You get one when a trade "
                                          "opens and one when it closes.", priority=3,
                                          tags=["white_check_mark"])
                    test_sent = True
                except Exception as exc:                            # noqa: BLE001
                    test_error = f"{type(exc).__name__}: {exc}"
            current = engine.merge_settings(STORE.read("settings"))
            current["notify_topic"] = clean
            STORE.write("settings", current)
            read_key.clear()
            if test_error:
                low = test_error.lower()
                if "429" in test_error or "quota" in low or "limit reached" in low:
                    st.warning("Saved. The free ntfy.sh service is out of today's message "
                               "quota for this server (it is shared by many apps). Your topic is "
                               "saved. Try the test again tomorrow, or use your own ntfy server. "
                               "Detail: " + test_error)
                else:
                    st.error("Saved the topic, but the test message did not go out: " + test_error +
                             ". Check that the phone app follows the same topic name.")
            else:
                st.success("Saved." + (" A test message was sent — check your phone." if clean
                                       else " Phone messages are now off."))
        st.caption("The message only arrives while the trader is awake. On the free Render plan it sleeps "
                   "outside the trade window, so messages come during the Tuesday-Thursday evening window "
                   "and just after the 11:00 pm close. On your own server it is always awake. "
                   "Note: the free ntfy.sh service shares a daily message limit across many apps on the "
                   "same server, so a 429 means wait about a day and try again.")

    with st.expander("📄 IP log (addresses used by this app)"):
        iplog = STORE.read("ip_log") or []
        if iplog:
            ipdf = pd.DataFrame(iplog)
            st.dataframe(ipdf, width="stretch", hide_index=True)
            st.download_button("Download IP log CSV", data=ipdf.to_csv(index=False).encode("utf-8"),
                               file_name="ip_log.csv", mime="text/csv")
        else:
            st.caption("No IP changes logged yet.")

    with st.expander("Reset demo account"):
        st.caption(f"Restarts at any starting balance you type below — this only applies to this reset "
                   f"unless you tick the box to save it. The normal saved balance is "
                   f"**{inr(S['initial_balance'])}** (${S['initial_balance']:,.2f} at ₹{INR:,.2f}/$).")
        rc1, rc2 = st.columns(2)
        reset_inr = rc1.number_input("Starting balance for this reset (₹)", 1.0, 1_000_000_000.0,
                                     round(float(S["initial_balance"]) * INR, 0), 1000.0,
                                     key="reset_balance_inr")
        reset_balance = float(reset_inr) / INR
        rc2.caption(f"Stored as **${reset_balance:,.2f}** at ₹{INR:,.2f}/$ "
                    f"({RATE_LABEL}).")
        keep_reset = rc2.checkbox("Also save this as the normal starting balance", value=False)
        sure = st.checkbox("I understand this deletes all trades and restarts from the balance above")
        if st.button("Reset account", disabled=not sure):
            try:
                fresh = engine.merge_settings(STORE.read("settings"))
                if keep_reset:
                    fresh["initial_balance"] = reset_balance
                    STORE.write("settings", fresh)
                STORE.write("state", engine.new_state({**fresh, "initial_balance": reset_balance}))
                read_key.clear()
                st.success(f"Account reset to {inr(reset_balance)} (${reset_balance:,.2f}).")
            except Exception as exc:                            # noqa: BLE001
                st.error(f"Reset failed: {type(exc).__name__}")


# ================================================================= LATEST SIGNAL BOX (bottom of page)
@st.fragment(run_every=30 if auto_refresh else None)
def latest_signal_fragment():
    st.divider()
    st.subheader("Latest signal")
    try:
        df_ls, _src_ls, _q_ls, _err_ls = fetch_klines(interval, bars, provider, provider_fallback)
        closed_ls, _forming_ls = signals.closed_only(df_ls, interval)
        if len(closed_ls) < 50:
            raise ValueError("not enough closed candles")
        _dfi_ls, _levels_ls, ev_ls = signals.run_study(closed_ls, params, interval)
        ev_ls = trend_events(ev_ls, closed_ls)
    except Exception:                                           # noqa: BLE001
        with st.container(border=True):
            st.info("No signal right now (data not loaded).")
        return
    # Same pick as the trader: newest signal whose level was made today (IST), bare touches dropped.
    ls, why_ls = engine.pick_force_event(ev_ls, pd.Timestamp.now(tz=IST).date())
    if ls is None:
        with st.container(border=True):
            st.info(f"No trade signal today: {why_ls}. A signal from an earlier day is not traded.")
        return
    side_txt = SIDE_LABEL.get(engine.side_for_event(ls)) or "none"
    iv_ls = pd.Timedelta(minutes=INTERVAL_MIN[interval])
    closed_at = pd.Timestamp(ls["event_close_time"]) if "event_close_time" in ls else pd.Timestamp(ls["event_time"]) + iv_ls
    with st.container(border=True):
        s1, s2, s3, s4 = st.columns(4)
        s1.metric("Signal", side_txt)
        s2.metric("Signal time (IST)", closed_at.tz_convert(IST).strftime("%d %b %I:%M %p"))
        s3.metric("Event time (IST)", pd.Timestamp(ls["event_time"]).tz_convert(IST).strftime("%d %b %I:%M %p"))
        s4.metric("Event price", f"${float(ls['event_price']):,.2f}")
        try:
            _h1c = fetch_h1_closed(provider, provider_fallback) if S.get("trend_filter_1h", True) else None
            _tr = int(engine.hourly_trend(closed_ls, _h1c, iv_ls).iloc[-1])
        except Exception:                                       # noqa: BLE001
            _tr = 0
        st.caption("1h 20-EMA trend filter: " + {1: "price is ABOVE the 1h 20-EMA — BUY signals only",
                                                 -1: "price is BELOW the 1h 20-EMA — SELL signals only",
                                                 0: "no clear trend reading — against-trend signals are skipped"}.get(_tr, "off"))


latest_signal_fragment()
