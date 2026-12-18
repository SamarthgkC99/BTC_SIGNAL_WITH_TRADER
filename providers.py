"""Public BTC candle providers (no API keys). USDT markets first, USD markets last (Delta perp is USD-quoted).

Every provider returns the same columns: open_time (UTC), open, high, low, close, volume.
The last row may be a still-forming candle; callers use signals.closed_only().
"""
import os
import re
import time

import pandas as pd
import requests

COLS = ["open_time", "open", "high", "low", "close", "volume"]
MINUTES = {"5m": 5, "15m": 15, "1h": 60}
HEADERS = {"User-Agent": "BTC-Momentum-Level-Study/2.0", "Accept": "application/json"}
BINANCE_BASES = [
    "https://data-api.binance.vision", "https://api.binance.com", "https://api-gcp.binance.com",
    "https://api1.binance.com", "https://api2.binance.com", "https://api3.binance.com",
    "https://api4.binance.com",
]
TIMEOUT = 8
DELTA_BASE = "https://api.india.delta.exchange"
DELTA_RESOLUTION = {"5m": "5m", "15m": "15m", "1h": "1h"}


def _finish(df: pd.DataFrame) -> pd.DataFrame:
    df = df[COLS].copy()
    for col in COLS[1:]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=COLS)
    return df.sort_values("open_time").drop_duplicates("open_time").reset_index(drop=True)


def _ms(series):
    return pd.to_datetime(pd.to_numeric(series), unit="ms", utc=True)


def _s(series):
    return pd.to_datetime(pd.to_numeric(series), unit="s", utc=True)


def _get(url, params):
    r = requests.get(url, params=params, timeout=TIMEOUT, headers=HEADERS)
    r.raise_for_status()
    return r.json()


def _binance(base, interval, limit):
    raw = _get(f"{base}/api/v3/klines", {"symbol": "BTCUSDT", "interval": interval, "limit": limit})
    df = pd.DataFrame(raw).iloc[:, :6]
    df.columns = COLS
    df["open_time"] = _ms(df["open_time"])
    return _finish(df)


def _delta(interval, limit):
    """Delta Exchange India BTCUSD perpetual (USD-quoted, INR-margined). Up to 2000 candles."""
    end = int(time.time())
    start = end - min(limit, 2000) * MINUTES[interval] * 60
    data = _get(f"{DELTA_BASE}/v2/history/candles",
                {"symbol": "BTCUSD", "resolution": DELTA_RESOLUTION[interval], "start": start, "end": end})
    df = pd.DataFrame(data["result"])                     # newest first: time,o,h,l,c,volume (contracts)
    df = df[["time", "open", "high", "low", "close", "volume"]]
    df["time"] = _s(df["time"])
    return _finish(df.rename(columns={"time": "open_time"}))


def _bybit(interval, limit):
    iv = {"5m": "5", "15m": "15", "1h": "60"}[interval]
    data = _get("https://api.bybit.com/v5/market/kline",
                {"category": "spot", "symbol": "BTCUSDT", "interval": iv, "limit": min(limit, 1000)})
    df = pd.DataFrame(data["result"]["list"]).iloc[:, :6]       # newest first: ts,o,h,l,c,vol
    df.columns = COLS
    df["open_time"] = _ms(df["open_time"])
    return _finish(df)


def _okx(interval, limit):
    bar = {"5m": "5m", "15m": "15m", "1h": "1H"}[interval]
    data = _get("https://www.okx.com/api/v5/market/candles",
                {"instId": "BTC-USDT", "bar": bar, "limit": min(limit, 300)})
    df = pd.DataFrame(data["data"]).iloc[:, :6]                  # newest first: ts,o,h,l,c,vol
    df.columns = COLS
    df["open_time"] = _ms(df["open_time"])
    return _finish(df)


def _kucoin(interval, limit):
    typ = {"5m": "5min", "15m": "15min", "1h": "1hour"}[interval]
    end = int(time.time())
    start = end - limit * MINUTES[interval] * 60
    data = _get("https://api.kucoin.com/api/v1/market/candles",
                {"type": typ, "symbol": "BTC-USDT", "startAt": start, "endAt": end})
    df = pd.DataFrame(data["data"]).iloc[:, :6]                  # time,open,close,high,low,vol
    df.columns = ["open_time", "open", "close", "high", "low", "volume"]
    df["open_time"] = _s(df["open_time"])
    return _finish(df)


def _coinbase(interval, limit):
    sec = MINUTES[interval] * 60
    raw = _get("https://api.exchange.coinbase.com/products/BTC-USD/candles", {"granularity": sec})
    df = pd.DataFrame(raw, columns=["open_time", "low", "high", "open", "close", "volume"])
    df["open_time"] = _s(df["open_time"])
    return _finish(df)


def _kraken(interval, limit):
    payload = _get("https://api.kraken.com/0/public/OHLC", {"pair": "XBTUSD", "interval": MINUTES[interval]})
    if payload.get("error"):
        raise ValueError("; ".join(payload["error"]))
    res = payload["result"]
    key = next(k for k in res if k != "last")
    df = pd.DataFrame(res[key]).iloc[:, [0, 1, 2, 3, 4, 6]]
    df.columns = COLS
    df["open_time"] = _s(df["open_time"])
    return _finish(df)


# BTC per lot where the exchange trades fixed-size contracts (0 = size in USD notional instead).
CONTRACT_SIZE = {"Delta Exchange India (BTCUSD perp)": 0.001}


PROVIDER_CHOICES = ["Auto (fallback chain)", "Binance", "Delta Exchange India (BTCUSD perp)", "Bybit", "OKX",
                    "KuCoin", "Coinbase (USD)", "Kraken (USD)"]
USD_PROVIDERS = {"Delta Exchange India (BTCUSD perp)", "Coinbase (USD)", "Kraken (USD)"}


# USD -> INR. ExchangeRate-API free key (1,500 requests a month, quota resets on the 5th) first;
# the keyless public mirrors stay behind it so the page still has a rupee figure if the key runs out.
FX_API_KEY = os.environ.get("EXCHANGERATE_API_KEY", "ee720426bb447af23a155de8")
FX_KEYED_URL = f"https://v6.exchangerate-api.com/v6/{FX_API_KEY}/pair/USD/INR"
USD_INR_FALLBACK = 88.0


def _fx_keyed_inr() -> float:
    data = _get(FX_KEYED_URL, {})
    if data.get("result") != "success":
        raise ValueError(f"ExchangeRate-API said {data.get('error-type') or data.get('result')}")
    return float(data["conversion_rate"])


def _fx_rates_inr(url: str) -> float:
    return float(_get(url, {})["rates"]["INR"])


FX_ENDPOINTS = [
    ("ExchangeRate-API", _fx_keyed_inr),
    ("open.er-api.com", lambda: _fx_rates_inr("https://open.er-api.com/v6/latest/USD")),
    ("frankfurter.dev", lambda: _fx_rates_inr("https://api.frankfurter.dev/v1/latest?base=USD&symbols=INR")),
    ("fxratesapi.com", lambda: _fx_rates_inr("https://api.fxratesapi.com/latest?base=USD&currencies=INR")),
]


def usd_inr_quote(default: float = USD_INR_FALLBACK):
    """Capture the USD -> INR rate: (rupees per USD, source, captured UTC ISO).

    Tries the ExchangeRate-API key first, then the keyless public mirrors. Uses `default` (and says
    so) if every one fails, so the page always has a rate.
    """
    captured = pd.Timestamp.now(tz="UTC").isoformat()
    for name, fetch in FX_ENDPOINTS:
        try:
            rate = float(fetch())
            if rate > 0:
                return rate, name, captured
        except Exception:                                  # noqa: BLE001 - try the next endpoint
            continue
    return float(default), "built-in fallback", captured


def usd_inr_rate(default: float = USD_INR_FALLBACK) -> float:
    """Just the rate from usd_inr_quote(). Returns `default` if every public endpoint fails."""
    return usd_inr_quote(default)[0]


# Where this app appears to come from. Delta Exchange India only accepts whitelisted addresses that
# are located in India, so the page shows the address and its country before a key is created.
IP_LOOKUP_URLS = [
    ("ipinfo.io", "https://ipinfo.io/json"),
    ("my-ip.io", "https://api.my-ip.io/v2/ip.json"),
    ("ipapi.co", "https://ipapi.co/json/"),
    ("ipify.org", "https://api.ipify.org?format=json"),
]
COUNTRY_NAMES = {"IN": "India", "US": "the United States", "SG": "Singapore", "DE": "Germany",
                 "NL": "the Netherlands", "GB": "the United Kingdom", "IE": "Ireland",
                 "FR": "France", "JP": "Japan", "AU": "Australia", "CA": "Canada"}


def _ip_fields(data: dict):
    """Normalise the different reply shapes into (ip, country code, network owner)."""
    ip = data.get("ip") or data.get("ipAddress") or ""
    if isinstance(ip, dict):
        ip = ip.get("address") or ip.get("ip") or ""
    country = data.get("country") or data.get("country_code") or data.get("countryCode") or ""
    if isinstance(country, dict):
        country = country.get("iso_code") or country.get("code") or country.get("name") or ""
    org = data.get("org") or data.get("organization") or data.get("asn") or ""
    if isinstance(org, dict):
        org = org.get("organization") or org.get("name") or org.get("asn") or ""
    return str(ip).strip(), str(country).strip().upper(), str(org).strip()


def outbound_ip():
    """Return (info, errors) for the public address this app uses: ip, country, org, source.

    info is empty when every lookup failed. errors lists what each lookup said.
    """
    errors = []
    for name, url in IP_LOOKUP_URLS:
        try:
            ip, country, org = _ip_fields(_get(url, {}))
            if not re.match(r"^[0-9a-fA-F:.]{3,45}$", ip or ""):
                raise ValueError(f"no usable IP in the reply ({ip or 'empty'})")
            return {"ip": ip, "country": country, "org": org, "source": name}, errors
        except Exception as exc:                                  # noqa: BLE001 - try the next lookup
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    return {}, errors


def log_ip(store):
    """Record the app's public IP in `store` under 'ip_log' when it changes. Best-effort."""
    try:
        info, _ = outbound_ip()
        if not info:
            return
        log = store.read("ip_log") or []
        if not log or (log[-1].get("ip") if isinstance(log[-1], dict) else None) != info["ip"]:
            log.append({"captured_utc": pd.Timestamp.now(tz="UTC").isoformat(),
                        "ip": info["ip"], "country": info["country"],
                        "org": info["org"], "source": info["source"]})
            store.write("ip_log", log)
    except Exception:                                  # noqa: BLE001
        pass


# Phone notifications. ntfy.sh needs no account, no key and no card: the phone app follows a
# topic name, and this app posts a short line to the same name.
NTFY_BASE = "https://ntfy.sh"


def notify_send(topic: str, title: str, message: str, priority: int = 3, tags=None):
    """Send one notification to the phone that follows `topic`. Raises when it does not go out."""
    topic = str(topic or "").strip().strip("/")
    if not topic:
        raise ValueError("no notification topic is set")
    if not re.match(r"^[A-Za-z0-9_-]{2,64}$", topic):
        raise ValueError("the topic can only use letters, numbers, - and _ (2 to 64 of them)")
    body = {"topic": topic, "title": title, "message": message,
            "priority": int(priority), "tags": list(tags or ["bell"])}
    r = requests.post(f"{NTFY_BASE}/", json=body, timeout=15)
    if r.status_code >= 300:
        raise RuntimeError(f"the notification service replied {r.status_code}: {r.text[:120]}")
    return topic


def telegram_send(token: str, chat_id: str, title: str, message: str):
    """Send one Telegram message to `chat_id`. Raises when it does not go out."""
    token = str(token or "").strip()
    chat_id = str(chat_id or "").strip()
    if not token or not chat_id:
        raise ValueError("Telegram token and chat ID are both needed")
    if not re.match(r"^[A-Za-z0-9:_-]{20,}$", token):
        raise ValueError("the Telegram bot token does not look right")
    if not re.match(r"^-?\d+$", chat_id):
        raise ValueError("the Telegram chat ID must be a number (it can start with -)")
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat_id, "text": f"{title}\n\n{message}",
                            "disable_web_page_preview": True}, timeout=15)
    try:
        data = r.json()
    except Exception:                                  # noqa: BLE001
        data = {}
    if r.status_code >= 300 or not data.get("ok"):
        desc = data.get("description") or r.text[:120]
        raise RuntimeError(f"Telegram replied {r.status_code}: {desc}")
    return chat_id


def contract_size(source: str) -> float:
    """BTC per lot for a candle source that trades fixed contracts, else 0 (USD-notional sizing)."""
    for name, size in CONTRACT_SIZE.items():
        if source == name or str(source).startswith(name):
            return size
    return 0.0


def _groups(interval, limit):
    return {
        "Binance": [(f"Binance Spot ({b.split('//')[1]})", "USDT", lambda b=b: _binance(b, interval, limit))
                    for b in BINANCE_BASES],
        "Delta Exchange India (BTCUSD perp)": [("Delta Exchange India (BTCUSD perp)", "USD",
                                                 lambda: _delta(interval, limit))],
        "Bybit": [("Bybit Spot", "USDT", lambda: _bybit(interval, limit))],
        "OKX": [("OKX Spot", "USDT", lambda: _okx(interval, limit))],
        "KuCoin": [("KuCoin Spot", "USDT", lambda: _kucoin(interval, limit))],
        "Coinbase (USD)": [("Coinbase Exchange", "USD", lambda: _coinbase(interval, limit))],
        "Kraken (USD)": [("Kraken Spot", "USD", lambda: _kraken(interval, limit))],
    }


def fetch_candles(interval: str, limit: int, allow_usd: bool = True,
                  provider: str = "Auto (fallback chain)", fallback: bool = True):
    """Return (df, source_label, quote_currency, errors). Raises RuntimeError if all fail.

    provider: "Auto (fallback chain)" or one name from PROVIDER_CHOICES. A named provider is
    tried first; the rest follow only if `fallback` is True. USD providers are used as a
    fallback only when `allow_usd` is True, but a USD provider chosen by name is always tried.
    """
    groups = _groups(interval, limit)
    if provider in groups:
        chain = [provider] + ([g for g in groups if g != provider] if fallback else [])
    else:
        chain = list(groups)
    attempts = []
    for name in chain:
        if name in USD_PROVIDERS and not allow_usd and name != provider:
            continue
        attempts += groups[name]
    errors, skip_binance = [], False
    for label, quote, fn in attempts:
        if skip_binance and label.startswith("Binance"):
            continue
        try:
            df = fn()
            if len(df) < 50:
                raise ValueError(f"only {len(df)} usable candles")
            return df.tail(limit).reset_index(drop=True), label, quote, errors
        except Exception as exc:                                  # noqa: BLE001 - report and fall through
            errors.append(f"{label}: {type(exc).__name__}: {exc}")
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if label.startswith("Binance") and status in (403, 451):
                skip_binance = True                               # region block applies to every Binance host
    raise RuntimeError("All selected public candle providers failed. " + " | ".join(errors[-10:]))
