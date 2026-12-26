"""Delta Exchange India orders for Voroa (demo or live).

The paper trader in engine.py stays the source of truth. When the master switch is ON, every
new paper trade (entered after the switch was turned on) is also placed on Delta:

  * entry: a market order (lots of BTCUSD, 1 lot = 0.001 BTC), or with `delta_entry_mode`
    = "limit" a post-only limit order at the trade's entry price (maker fee 0.02%). A resting
    limit entry stays in state "pending_entry" until it fills; if the paper trade closes first
    the order is cancelled and the trade stays paper only,
  * protection: a reduce-only stop order at the trade's stop, and a reduce-only limit order
    at its target (maker fee 0.02%),
  * at the paper trade's 1:1 partial: close the same part of the lot on Delta and move the
    stop order to the paper trade's fee-safe stop (the new stop is placed first, then the old
    one is cancelled). A position too small to split (1 lot) keeps its whole size and its
    whole stop moves to the fee-safe break-even price,
  * when the paper trade closes: close the rest at the market and cancel what is left.

If a protective order cannot be placed after the entry filled, the position is closed at the
market at once and a phone message says so. Every failure is a phone message. All calls use
the signed REST API v2: HMAC-SHA256 hex digest of method + timestamp + path + query + body.
"""
import hashlib
import hmac
import json
import math
import os
import time
import urllib.parse

import pandas as pd
import requests

import engine

ENVS = {"demo": "https://cdn-ind.testnet.deltaex.org", "live": "https://api.india.delta.exchange"}
ENV_LABEL = {"demo": "Demo (fake money)", "live": "LIVE (real money)"}
SYMBOL = "BTCUSD"
_PRODUCT_CACHE = {}                      # (env, symbol) -> (fetched_at, product dict)
_PRODUCT_TTL = 3600
LIMIT_ENTRY_WAIT = 30                    # seconds to wait for a new limit entry before leaving it in the book


class DeltaError(Exception):
    pass


# ------------------------------------------------------------------ settings helpers

def _clean(value):
    """Remove spaces, line breaks and wrapping quotes that a copy-paste can add to a key or secret."""
    v = "".join(str(value or "").split())
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    return v


def _creds(s, use_env=True):
    """API key, secret and account. Environment variables win when both are set (they survive deploys)."""
    s = s or {}
    env_key = _clean(os.environ.get("DELTA_API_KEY"))
    env_secret = _clean(os.environ.get("DELTA_API_SECRET"))
    if use_env and env_key and env_secret:
        env = "live" if str(os.environ.get("DELTA_ENV") or "demo").strip().lower() == "live" else "demo"
        return env_key, env_secret, env
    key = _clean(s.get("delta_api_key"))
    secret = _clean(s.get("delta_api_secret"))
    env = "live" if str(s.get("delta_env") or "demo").strip().lower() == "live" else "demo"
    return key, secret, env


def key_info(s):
    """Short safe description of the key in use (never the secret itself) to help spot a wrong copy."""
    key, secret, _ = _creds(s)
    if not (key and secret):
        return ""
    from_env = bool(_clean(os.environ.get("DELTA_API_KEY")) and _clean(os.environ.get("DELTA_API_SECRET")))
    src = "host variables" if from_env else "database"
    bits = [f"key starts {key[:4]} and ends {key[-4:]} ({len(key)} characters)",
            f"secret {len(secret)} characters"]
    if key == secret:
        bits.append("KEY AND SECRET ARE IDENTICAL - wrong copy")
    return f"Delta credentials from the {src}: " + "; ".join(bits) + "."


def enabled(s):
    """True when the master switch is ON and a key and secret are saved."""
    key, secret, _ = _creds(s)
    return bool(s.get("delta_enabled")) and bool(key and secret)


# ------------------------------------------------------------------ signed REST calls

def _sign(secret, message):
    return hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def _error_text(data, status, env=None):
    err = data.get("error") if isinstance(data, dict) else None
    code = msg = ""
    if isinstance(err, dict):
        code = str(err.get("code") or "")
        msg = str(err.get("message") or err.get("context") or "")
    elif isinstance(err, str):
        code = msg = err
    if not msg and isinstance(data, dict):
        msg = str(data.get("message") or "")
    text = " ".join(x for x in (code, msg) if x).strip() or f"HTTP {status}"
    low = text.lower()
    if "signature" in low:
        acct = ENV_LABEL.get(env, env or "selected")
        return (f"Delta refused the signature on the {acct} account (Signature Mismatch). "
                "The key and the secret do not belong together, or this key was made for the other "
                "account (Demo or LIVE). On Voroa, open DELTA_API_KEY and DELTA_API_SECRET and copy "
                "both again from Delta, with no quotes or spaces. Check DELTA_ENV: 'demo' for a Demo "
                "key, 'live' for a LIVE key.")
    if "whitelist" in low:
        return ("Delta refused the request: this server's IP address is not allowed on the API key "
                f"({text}). Add the address shown in Voroa (Settings, the internet address box) to the "
                "key's IP whitelist in Delta, then try again.")
    return f"Delta API error: {text}"


def _request(s, method, path, query=None, body=None, timeout=15, _env=None, _use_env=True):
    """One signed Delta API v2 call. Returns the 'result' value; raises DeltaError."""
    key, secret, env = _creds(s, use_env=_use_env)
    if _env:
        env = _env
    if not (key and secret):
        raise DeltaError("No Delta API key and secret are saved.")
    method = method.upper()
    base = ENVS[env]
    qs = ""
    if query:
        pairs = []
        for k, v in query.items():
            pairs.append(k + "=" + urllib.parse.quote_plus(str(v)))
        qs = "?" + "&".join(pairs)
    payload = json.dumps(body, separators=(",", ":")) if body is not None else ""
    timestamp = str(int(time.time()))
    signature = _sign(secret, method + timestamp + path + qs + payload)
    headers = {"api-key": key, "timestamp": timestamp, "signature": signature,
               "Content-Type": "application/json", "Accept": "application/json",
               "User-Agent": "voroa-trader"}
    try:
        r = requests.request(method, base + path + qs, data=(payload or None), headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise DeltaError(f"Could not reach Delta ({type(exc).__name__}). Check the internet connection of this server.")
    try:
        data = r.json()
    except ValueError:
        raise DeltaError(f"Delta replied with HTTP {r.status_code} and no readable answer.")
    if not isinstance(data, dict):
        raise DeltaError(f"Delta replied with an unexpected answer (HTTP {r.status_code}).")
    if r.status_code >= 400 or data.get("success") is False or data.get("error"):
        raise DeltaError(_error_text(data, r.status_code, env))
    return data.get("result", data)


# ------------------------------------------------------------------ number helpers

def _f(value, default=0.0):
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _tick_decimals(tick):
    text = f"{float(tick):.8f}".rstrip("0")
    return len(text.split(".")[1]) if "." in text else 0


def _to_tick(price, product, favour_up):
    """Round a price to the product tick. favour_up=True rounds up, False rounds down."""
    tick = _f((product or {}).get("tick_size"), 0.5) or 0.5
    n = float(price) / tick
    steps = math.ceil(n - 1e-9) if favour_up else math.floor(n + 1e-9)
    return round(steps * tick, _tick_decimals(tick))


def _fmt_px(price, product):
    tick = _f((product or {}).get("tick_size"), 0.5) or 0.5
    return f"{float(price):.{_tick_decimals(tick)}f}"


def _cid(uid, tag):
    """Short alphanumeric client order id for one trade and one action."""
    raw = "".join(ch for ch in str(uid or "") if ch.isalnum())[:12] or "t"
    return f"v{raw}{tag}"


# ------------------------------------------------------------------ account and product

def wallet_balances(s, timeout=10, try_other=True):
    """(env, rows) where rows = [(asset_symbol, balance, available_balance)] with a non-zero amount."""
    key, secret, env = _creds(s)
    if not (key and secret):
        raise DeltaError("No Delta key found. Set DELTA_API_KEY and DELTA_API_SECRET on Voroa, or save the key on the page.")
    try:
        wallets = _request(s, "GET", "/v2/wallet/balances", timeout=timeout)
    except DeltaError as exc:
        if not try_other or "signature" not in str(exc).lower():
            raise
        other = "live" if env == "demo" else "demo"
        try:
            _request(s, "GET", "/v2/wallet/balances", timeout=timeout, _env=other)
        except DeltaError:
            raise exc
        raise DeltaError(
            f"Signature mismatch on {ENV_LABEL[env]}, but the same key and secret work on "
            f"{ENV_LABEL[other]}. The key belongs to the {ENV_LABEL[other]} account. "
            f"Change DELTA_ENV on Voroa to '{other}' (or pick that account on this page), "
            "then test again.")
    if isinstance(wallets, dict):
        wallets = wallets.get("result") or []
    rows = []
    for w in wallets or []:
        if not isinstance(w, dict):
            continue
        sym = str(w.get("asset_symbol") or w.get("symbol") or "")
        bal = _f(w.get("balance"))
        avail = _f(w.get("available_balance"))
        if abs(bal) > 1e-9 or abs(avail) > 1e-9:
            rows.append((sym, bal, avail))
    return env, rows


def _saved_key_hint(s):
    """When the host variables fail with a signature error, check whether the key saved on the page works."""
    s = s or {}
    sk = _clean(s.get("delta_api_key"))
    ss = _clean(s.get("delta_api_secret"))
    ek = _clean(os.environ.get("DELTA_API_KEY"))
    es = _clean(os.environ.get("DELTA_API_SECRET"))
    if not (sk and ss) or (sk == ek and ss == es):
        return ""
    try:
        _request(s, "GET", "/v2/wallet/balances", timeout=8, _use_env=False)
    except DeltaError:
        return ""
    return ("GOOD NEWS: the key saved earlier in the database DOES work. The values in the host "
            "variables DELTA_API_KEY and DELTA_API_SECRET are the wrong ones. Copy the working key "
            "and secret again from Delta into those two variables on Voroa, then redeploy.")


def test_connection(s):
    """Check the saved key. Returns a short plain-text summary; raises DeltaError on failure."""
    key, secret, _ = _creds(s)
    if not (key and secret):
        raise DeltaError("No Delta key found. Set DELTA_API_KEY and DELTA_API_SECRET on Voroa, or save the key on the page.")
    try:
        env, rows = wallet_balances(s)
    except DeltaError as exc:
        if "signature" in str(exc).lower():
            hint = _saved_key_hint(s)
            if hint:
                raise DeltaError(str(exc) + " " + hint)
        raise
    lines = [f"{sym}: {bal:,.4f} (available {avail:,.4f})" for sym, bal, avail in rows]
    prod = btcusd(s, use_cache=False)
    head = f"Connected to Delta {ENV_LABEL[env]}. BTCUSD product id {prod['id']}, tick {prod['tick_size']}."
    return head + "\nWallet: " + ("; ".join(lines) if lines else "no balance found on this account.")


def btcusd(s, use_cache=True):
    """The BTCUSD perpetual product (id, tick_size, contract_value). Cached for an hour."""
    _, _, env = _creds(s)
    hit = _PRODUCT_CACHE.get(env)
    if use_cache and hit and time.time() - hit[0] < _PRODUCT_TTL:
        return hit[1]
    products = _request(s, "GET", "/v2/products")
    if isinstance(products, dict):
        products = products.get("result") or []
    pick = None
    for p in products or []:
        if not isinstance(p, dict):
            continue
        if str(p.get("symbol") or "").upper() != SYMBOL:
            continue
        ctype = str(p.get("contract_type") or "").lower()
        if "perp" not in ctype and pick is not None:
            continue
        if str(p.get("state") or "live").lower() != "live" and pick is not None:
            continue
        pick = p
        if "perp" in ctype and str(p.get("state") or "live").lower() == "live":
            break
    if pick is None:
        raise DeltaError(f"The {SYMBOL} perpetual was not found on Delta {ENV_LABEL[env]}.")
    prod = {"id": int(pick["id"]), "tick_size": _f(pick.get("tick_size"), 0.5) or 0.5,
            "contract_value": _f(pick.get("contract_value"), 0.001) or 0.001}
    _PRODUCT_CACHE[env] = (time.time(), prod)
    return prod


# ------------------------------------------------------------------ orders

def _order(s, body):
    res = _request(s, "POST", "/v2/orders", body=body)
    if not isinstance(res, dict) or not res.get("id"):
        raise DeltaError("Delta did not confirm the order (no order id in the answer).")
    return res


def _order_by_id(s, oid):
    res = _request(s, "GET", f"/v2/orders/{int(oid)}")
    return res if isinstance(res, dict) else {}


def _open_orders(s, pid):
    res = _request(s, "GET", "/v2/orders", query={"product_id": int(pid)})
    items = res if isinstance(res, list) else (res or {}).get("result", []) if isinstance(res, dict) else []
    return [o for o in (items or []) if isinstance(o, dict) and str(o.get("state") or "").lower() == "open"]


def _cancel(s, pid, oid):
    """Cancel one order. Returns True when Delta accepted it. Never raises."""
    try:
        _request(s, "DELETE", "/v2/orders", body={"id": int(oid), "product_id": int(pid)})
        return True
    except Exception as exc:                                  # noqa: BLE001 - may already be filled or gone
        print(f"[delta] cancel {oid}: {exc}", flush=True)
        return False


def _position(s, pid):
    """Signed open position size (contracts) on the product: 0 when flat."""
    res = _request(s, "GET", "/v2/positions/margined", query={"product_ids": int(pid)})
    items = res if isinstance(res, list) else (res or {}).get("result", []) if isinstance(res, dict) else []
    total = 0
    for p in items or []:
        if isinstance(p, dict):
            total += int(_f(p.get("size")))
    return total


def _await_fill(s, oid, timeout=10):
    """Wait for an order to settle. Returns the order when it is closed (filled); raises otherwise."""
    end = time.time() + timeout
    last = {}
    while time.time() < end:
        last = _order_by_id(s, oid)
        state = str(last.get("state") or "").lower()
        if state == "closed":
            return last
        if state in ("rejected", "cancelled"):
            raise DeltaError(f"Delta did not fill the order (state: {state}).")
        time.sleep(1)
    raise DeltaError("Delta did not confirm the fill within 10 seconds. Check the order in the Delta app.")


def _entry_order(s, prod, lots, side_num, cid):
    return _order(s, {"product_id": prod["id"], "size": int(lots), "side": "buy" if side_num > 0 else "sell",
                      "order_type": "market_order", "time_in_force": "ioc",
                      "reduce_only": "false", "client_order_id": cid})


def limit_entry_mode(s):
    """True when the entry must be a post-only limit order (maker fee) instead of a market order."""
    return str((s or {}).get("delta_entry_mode") or "market").strip().lower() == "limit"


def _entry_limit_order(s, prod, lots, side_num, entry_price, cid):
    """Post-only limit entry at the trade's entry price: it rests in the book and pays the maker fee.

    post_only=true means Delta will not let it take liquidity: if it would match at once, the order
    is refused instead. A BUY rounds DOWN to the tick, a SELL UP, so the order always rests.
    """
    side = "buy" if side_num > 0 else "sell"
    px = _to_tick(entry_price, prod, favour_up=(side == "sell"))
    if px <= 0:
        raise DeltaError("The entry price is not valid.")
    return _order(s, {"product_id": prod["id"], "size": int(lots), "side": side,
                      "order_type": "limit_order", "limit_price": _fmt_px(px, prod),
                      "time_in_force": "gtc", "post_only": "true", "reduce_only": "false",
                      "client_order_id": cid}), px


def _await_fill_or_wait(s, oid, timeout):
    """Wait up to `timeout` seconds for a resting limit entry. Returns the order when it is filled or
    cancelled/rejected; returns None while the order is still waiting in the book."""
    end = time.time() + max(0, timeout)
    while True:
        last = _order_by_id(s, oid)
        state = str(last.get("state") or "").lower()
        if state in ("closed", "cancelled", "rejected"):
            return last
        if time.time() >= end:
            return None
        time.sleep(1)


def _close_order(s, prod, size, side_num, cid):
    """Market order that only reduces the position (closes part of it)."""
    return _order(s, {"product_id": prod["id"], "size": int(size), "side": "sell" if side_num > 0 else "buy",
                      "order_type": "market_order", "time_in_force": "ioc",
                      "reduce_only": "true", "client_order_id": cid})


def _place_stop(s, prod, size, side_num, stop_price, cid):
    """Reduce-only stop order at the exchange. BUY trades are closed by a sell stop, and back.

    A sell stop triggers when price falls to the stop, so the price rounds UP to the tick
    (slightly earlier exit, in the trade's favour); a buy stop rounds DOWN.
    """
    side = "sell" if side_num > 0 else "buy"
    px = _to_tick(stop_price, prod, favour_up=(side == "sell"))
    if px <= 0:
        raise DeltaError("The stop price is not valid.")
    return _order(s, {"product_id": prod["id"], "size": int(size), "side": side,
                      "order_type": "market_order", "stop_order_type": "stop_loss_order",
                      "stop_price": _fmt_px(px, prod), "stop_trigger_method": "last_traded_price",
                      "reduce_only": "true", "client_order_id": cid}), px


def _place_target(s, prod, size, side_num, target_price, cid):
    """Reduce-only limit order at the target. A sell limit rounds the price DOWN, a buy limit UP."""
    side = "sell" if side_num > 0 else "buy"
    px = _to_tick(target_price, prod, favour_up=(side == "buy"))
    if px <= 0:
        raise DeltaError("The target price is not valid.")
    return _order(s, {"product_id": prod["id"], "size": int(size), "side": side,
                      "order_type": "limit_order", "limit_price": _fmt_px(px, prod),
                      "time_in_force": "gtc", "reduce_only": "true", "post_only": "false",
                      "client_order_id": cid}), px


# ------------------------------------------------------------------ state persistence

def _save_trade(store, t):
    """Write this trade's delta block into the freshest state (keeps other changes), plus local state."""
    try:
        fresh = store.read("state")
        if fresh:
            uid = t.get("uid")
            for x in fresh.get("trades", []):
                if (uid and x.get("uid") == uid) or (not uid and x.get("id") == t.get("id")):
                    if isinstance(t.get("delta"), dict):
                        x["delta"] = t["delta"]
                    else:
                        x.pop("delta", None)
                    break
            store.write("state", fresh)
    except Exception as exc:                                  # noqa: BLE001
        print(f"[delta] could not save the trade state: {exc}", flush=True)


def _alert(msgs, title, body, priority=5, tags=None):
    msgs.append((title, body, priority, tags or ["rotating_light"]))


def _deliver(s, msgs):
    if not msgs:
        return
    send = engine._notifier(s)
    for title, body, priority, tags in msgs:
        print(f"[delta] {title}: {body}", flush=True)
        if send is not None:
            try:
                send(title, body, priority=priority, tags=tags)
            except Exception as exc:                          # noqa: BLE001 - a message must never stop trading
                print(f"[notify] {type(exc).__name__}: {exc}", flush=True)


# ------------------------------------------------------------------ trade actions

def _fail(s, store, t, msgs, text, close_position=True):
    """Record a Delta failure on the trade, make it safe, and alert once."""
    d = t.setdefault("delta", {})
    env = d.get("env") or _creds(s)[2]
    side_num = int(t.get("side_num") or 0)
    pid = d.get("product_id")
    if close_position and pid:
        try:
            pos = _position(s, pid)
            if pos:
                prod = btcusd(s)
                res = _close_order(s, prod, abs(pos), side_num, _cid(t.get("uid"), "x"))
                _await_fill(s, res.get("id"))
                print(f"[delta] safety close of {pos} lot(s) done", flush=True)
        except Exception as exc:                              # noqa: BLE001
            print(f"[delta] safety close failed: {exc}", flush=True)
    if pid:
        for key in ("stop_order_id", "target_order_id"):
            oid = d.get(key)
            if oid:
                _cancel(s, pid, oid)
    d.update(state="error", error=str(text), closed=True, closed_at=pd.Timestamp.now(tz="UTC").isoformat())
    _save_trade(store, t)
    _alert(msgs, f"Delta {ENV_LABEL[env]}: problem with the order",
           f"{text}\n\nThe trade stays open on paper only. Check your Delta {ENV_LABEL[env]} app now, "
           "and place or close the position yourself if needed.")


def _recover_placing(s, store, t, msgs):
    """A previous run stopped in the middle of placing the entry. Adopt or undo it safely."""
    d = t["delta"]
    prod = btcusd(s)
    pid = d.get("product_id") or prod["id"]
    d["product_id"] = pid
    try:
        o = _request(s, "GET", f"/v2/orders/client_order_id/{d.get('entry_cid')}")
    except DeltaError as exc:
        low = str(exc).lower()
        if "not found" in low or "not_found" in low or "does not exist" in low or "404" in low:
            t["delta"] = None                                  # the entry never reached Delta: try again
            _save_trade(store, t)
            return
        raise
    state = str((o or {}).get("state") or "").lower()
    if state in ("rejected", "cancelled", "open", "pending"):
        if state in ("rejected", "cancelled"):
            t["delta"] = None
        else:
            d["state"] = "pending_entry"                       # a resting limit entry: check it like any pending limit
        _save_trade(store, t)
        return
    # The entry filled but the run stopped before the stop/target were recorded: close it safely.
    try:
        pos = _position(s, pid)
        side_num = int(t.get("side_num") or 0)
        if pos:
            res = _close_order(s, prod, abs(pos), side_num, _cid(t.get("uid"), "x"))
            _await_fill(s, res.get("id"))
        for oo in _open_orders(s, pid):
            if str(oo.get("client_order_id") or "") in (d.get("stop_cid"), d.get("tgt_cid")):
                _cancel(s, pid, oo.get("id"))
    except Exception as exc:                                  # noqa: BLE001
        print(f"[delta] recovery cleanup: {exc}", flush=True)
    d.update(state="error", error="An earlier Delta placement was interrupted. Voroa closed the position for safety.",
             closed=True)
    _save_trade(store, t)
    env = d.get("env") or _creds(s)[2]
    _alert(msgs, f"Delta {ENV_LABEL[env]}: interrupted order was closed",
           "A previous Delta order was interrupted before its stop and target were saved. Voroa closed the "
           "position on Delta for safety. No position remains from that trade. "
           "Check your Delta app to confirm.")


def _open_on_delta(s, store, t, msgs):
    """Send a new paper trade to Delta: market entry, then a reduce-only stop and target."""
    env = _creds(s)[2]
    uid = t.get("uid") or f"id{t.get('id')}"
    lots = int(t.get("lots") or 0)
    if lots < 1:                                              # a non-Delta data source: size from the BTC qty
        lots = max(1, int(round(_f(t.get("qty")) / 0.001)))
    side_num = int(t.get("side_num") or 0)
    d = {"env": env, "state": "placing", "lots": lots, "lots_open": lots,
         "entry_cid": _cid(uid, "e"), "stop_cid": _cid(uid, "s"), "tgt_cid": _cid(uid, "t"),
         "at": pd.Timestamp.now(tz="UTC").isoformat()}
    t["delta"] = d
    _save_trade(store, t)
    entry_sent = False
    try:
        prod = btcusd(s)
        d["product_id"] = prod["id"]
        stop_px = _f(t.get("stop_price"))
        tgt_px = _f(t.get("target_price"))
        if stop_px <= 0 or tgt_px <= 0:
            raise DeltaError("The trade has no stop or target price, so no order was sent.")
        limit_entry = limit_entry_mode(s)
        d["entry_mode"] = "limit" if limit_entry else "market"
        if limit_entry:
            entry_px = _f(t.get("entry_price"))
            try:
                res, limit_px = _entry_limit_order(s, prod, lots, side_num, entry_px, d["entry_cid"])
            except DeltaError as exc:
                _not_entered(s, store, t, msgs,
                             f"The post-only limit entry at ${entry_px:,.2f} was not accepted ({exc}). "
                             "The price had already moved past it, so the order would have paid the taker fee.")
                return
            d["limit_price"] = limit_px
        else:
            res = _entry_order(s, prod, lots, side_num, d["entry_cid"])
        entry_sent = True
        d["entry_order_id"] = res.get("id")
        _save_trade(store, t)
        if limit_entry:
            filled = _await_fill_or_wait(s, d["entry_order_id"], LIMIT_ENTRY_WAIT)
            if filled is None:                                # still resting in the book
                d.update(state="pending_entry", entry_placed_at=pd.Timestamp.now(tz="UTC").isoformat())
                _save_trade(store, t)
                _alert(msgs, f"Delta {ENV_LABEL[env]}: limit {t.get('side')} entry waiting at ${d['limit_price']:,.2f}",
                       f"{lots} lot {t.get('side')} post-only limit order is resting in the book at "
                       f"${d['limit_price']:,.2f} (paper entry ${_f(t.get('entry_price')):,.2f}). It pays the maker fee.\n"
                       "When the price comes to it and it fills, Voroa places the stop and the target. If the paper "
                       "trade closes first, Voroa cancels the order.",
                       priority=4, tags=["hourglass"])
                return
            st = str(filled.get("state") or "").lower()
            if st != "closed":
                _not_entered(s, store, t, msgs,
                             f"Delta cancelled the post-only limit entry at ${_f(d.get('limit_price')):,.2f} "
                             f"(state: {st}). The price did not wait for the order, so no position was opened.")
                return
        else:
            filled = _await_fill(s, d["entry_order_id"])
        fill_px = _f(filled.get("average_fill_price"), _f(filled.get("limit_price")))
        d["entry_fill_price"] = fill_px or _f(t.get("entry_price"))
        stop_o, stop_rounded = _place_stop(s, prod, lots, side_num, stop_px, d["stop_cid"])
        d["stop_order_id"], d["stop_price"] = stop_o.get("id"), stop_rounded
        _save_trade(store, t)
        tgt_o, tgt_rounded = _place_target(s, prod, lots, side_num, tgt_px, d["tgt_cid"])
        d["target_order_id"], d["target_price"] = tgt_o.get("id"), tgt_rounded
        d.update(state="open", opened_at=pd.Timestamp.now(tz="UTC").isoformat())
        _save_trade(store, t)
        _alert(msgs, f"Delta {ENV_LABEL[env]}: {t.get('side')} {lots} lot opened on Delta",
               f"Entry filled at about ${d['entry_fill_price']:,.2f} (paper ${_f(t.get('entry_price')):,.2f}).\n"
               f"Stop ${d['stop_price']:,.2f} and target ${d['target_price']:,.2f} are placed on Delta.\n"
               "Voroa moves the stop and closes the parts by itself from here (Demo = fake money)."
               if env == "demo" else
               f"Entry filled at about ${d['entry_fill_price']:,.2f} (paper ${_f(t.get('entry_price')):,.2f}).\n"
               f"Stop ${d['stop_price']:,.2f} and target ${d['target_price']:,.2f} are placed on Delta.\n"
               "Voroa moves the stop and closes the parts by itself from here.",
               priority=5, tags=["rocket"])
    except Exception as exc:                                  # noqa: BLE001
        if not entry_sent:
            # nothing reached the market: safe to forget this attempt and report
            _fail(s, store, t, msgs, str(exc), close_position=False)
        else:
            _fail(s, store, t, msgs, str(exc), close_position=True)


def _not_entered(s, store, t, msgs, text):
    """The limit entry did not fill: no position exists on Delta and the trade stays on paper only."""
    d = t["delta"]
    env = d.get("env") or _creds(s)[2]
    d.update(state="not_entered", closed=True, closed_at=pd.Timestamp.now(tz="UTC").isoformat(), note=str(text))
    _save_trade(store, t)
    _alert(msgs, f"Delta {ENV_LABEL[env]}: limit entry not filled - paper only",
           f"{text}\n\nNo position was opened on Delta for this trade. The paper trade stays as it is.")


def _finish_late_fill(s, store, t, msgs):
    """The limit entry filled after the paper trade had already closed: close that position at the market."""
    d = t["delta"]
    env = d.get("env") or _creds(s)[2]
    uid = t.get("uid") or f"id{t.get('id')}"
    side_num = int(t.get("side_num") or 0)
    prod = btcusd(s)
    pid = d.get("product_id") or prod["id"]
    try:
        pos = _position(s, pid)
        if pos:
            res = _close_order(s, prod, abs(pos), side_num, _cid(uid, "x"))
            _await_fill(s, res.get("id"))
    except Exception as exc:                                  # noqa: BLE001
        if d.get("close_error") != str(exc):
            d["close_error"] = str(exc)
            _save_trade(store, t)
            _alert(msgs, f"Delta {ENV_LABEL[env]}: could not close the late limit fill",
                   f"{exc}\n\nThe limit entry filled after the paper trade had already closed, and the position "
                   f"could not be closed. Close it in your Delta {ENV_LABEL[env]} app. "
                   "Voroa will try again on its next pass.")
        return
    d.update(state="closed", closed=True, closed_at=pd.Timestamp.now(tz="UTC").isoformat())
    d.pop("close_error", None)
    _save_trade(store, t)
    _alert(msgs, f"Delta {ENV_LABEL[env]}: late limit fill closed",
           f"The limit entry at ${_f(d.get('entry_fill_price') or d.get('limit_price')):,.2f} filled after the paper "
           "trade had already closed. Voroa closed that position at the market on Delta. "
           "No position remains from this trade.", priority=4, tags=["white_check_mark"])


def _drop_pending_entry(s, store, t, msgs):
    """The paper trade closed while the limit entry was still resting: cancel the order (close a late fill)."""
    d = t["delta"]
    env = d.get("env") or _creds(s)[2]
    uid = t.get("uid") or f"id{t.get('id')}"
    side_num = int(t.get("side_num") or 0)
    prod = btcusd(s)
    pid = d.get("product_id") or prod["id"]
    _cancel(s, pid, d.get("entry_order_id"))
    try:
        pos = _position(s, pid)                               # the cancel can lose a race with a fill
    except Exception as exc:                                  # noqa: BLE001
        if d.get("close_error") != str(exc):
            d["close_error"] = str(exc)
            _save_trade(store, t)
            _alert(msgs, f"Delta {ENV_LABEL[env]}: could not check the position after cancelling the limit entry",
                   f"{exc}\n\nCheck your Delta {ENV_LABEL[env]} app. Voroa will try again on its next pass.")
        return
    if not pos:
        _not_entered(s, store, t, msgs,
                     f"The paper trade closed before the limit entry at ${_f(d.get('limit_price')):,.2f} filled. "
                     "The limit order was cancelled and no position was opened on Delta.")
        return
    try:
        res = _close_order(s, prod, abs(pos), side_num, _cid(uid, "x"))
        _await_fill(s, res.get("id"))
    except Exception as exc:                                  # noqa: BLE001
        if d.get("close_error") != str(exc):
            d["close_error"] = str(exc)
            _save_trade(store, t)
            _alert(msgs, f"Delta {ENV_LABEL[env]}: could not close the limit entry that filled just now",
                   f"{exc}\n\nThe paper trade closed, but the limit entry filled just before it was cancelled. "
                   f"Close the position in your Delta {ENV_LABEL[env]} app. Voroa will try again on its next pass.")
        return
    d.update(state="closed", closed=True, closed_at=pd.Timestamp.now(tz="UTC").isoformat())
    d.pop("close_error", None)
    _save_trade(store, t)
    _alert(msgs, f"Delta {ENV_LABEL[env]}: limit entry filled just before the cancel",
           f"The limit entry at ${_f(d.get('limit_price')):,.2f} filled while the paper trade was closing. "
           "Voroa cancelled nothing (the order was already filled) and closed the position at the market on Delta.",
           priority=4, tags=["white_check_mark"])


def _check_pending_entry(s, store, t, msgs):
    """A limit entry is resting in the book on Delta. When it fills, add the stop and the target.
    If the paper trade has closed in the meantime, cancel the order (or close a late fill)."""
    d = t["delta"]
    env = d.get("env") or _creds(s)[2]
    side_num = int(t.get("side_num") or 0)
    lots = max(1, int(d.get("lots") or 1))
    prod = btcusd(s)
    pid = d.get("product_id") or prod["id"]
    d["product_id"] = pid
    status = t.get("status")
    try:
        o = _order_by_id(s, d.get("entry_order_id"))
    except Exception as exc:                                  # noqa: BLE001 - try again next pass
        msg = f"limit entry check failed: {exc}"
        if d.get("last_sync_error") != msg:
            d["last_sync_error"] = msg
            _save_trade(store, t)
        return
    state = str(o.get("state") or "").lower()
    if state == "closed":
        d["entry_fill_price"] = _f(o.get("average_fill_price"), _f(o.get("limit_price"), _f(t.get("entry_price"))))
        _save_trade(store, t)
        if status != "OPEN":
            _finish_late_fill(s, store, t, msgs)
            return
        try:
            stop_o, stop_rounded = _place_stop(s, prod, lots, side_num, _f(t.get("stop_price")), d.get("stop_cid"))
            d["stop_order_id"], d["stop_price"] = stop_o.get("id"), stop_rounded
            _save_trade(store, t)
            tgt_o, tgt_rounded = _place_target(s, prod, lots, side_num, _f(t.get("target_price")), d.get("tgt_cid"))
            d["target_order_id"], d["target_price"] = tgt_o.get("id"), tgt_rounded
        except Exception as exc:                              # noqa: BLE001
            _fail(s, store, t, msgs,
                  f"The limit entry filled, but the stop or target could not be placed: {exc}", close_position=True)
            return
        d.update(state="open", opened_at=pd.Timestamp.now(tz="UTC").isoformat())
        _save_trade(store, t)
        _alert(msgs, f"Delta {ENV_LABEL[env]}: limit {t.get('side')} entry filled, {lots} lot",
               f"The limit entry filled at about ${d['entry_fill_price']:,.2f} "
               f"(paper ${_f(t.get('entry_price')):,.2f}).\n"
               f"Stop ${d['stop_price']:,.2f} and target ${d['target_price']:,.2f} are placed on Delta.\n"
               + ("Voroa moves the stop and closes the parts by itself from here (Demo = fake money)." if env == "demo"
                  else "Voroa moves the stop and closes the parts by itself from here."),
               priority=5, tags=["rocket"])
        return
    if state in ("rejected", "cancelled"):
        _not_entered(s, store, t, msgs,
                     f"Delta cancelled the limit entry order at ${_f(d.get('limit_price')):,.2f} (state: {state}). "
                     "The price did not come back to the entry price, so no position was opened.")
        return
    if status == "CLOSED":
        _drop_pending_entry(s, store, t, msgs)


def _do_partial(s, store, t, msgs):
    """Mirror the paper trade's 1:1 partial on Delta and move the stop to the fee-safe price."""
    d = t["delta"]
    env = d.get("env") or _creds(s)[2]
    uid = t.get("uid") or f"id{t.get('id')}"
    side_num = int(t.get("side_num") or 0)
    prod = btcusd(s)
    pid = d.get("product_id") or prod["id"]
    d["product_id"] = pid
    lots_total = max(1, int(d.get("lots") or 1))
    lots_open = max(1, int(d.get("lots_open") or lots_total))
    pct = max(0.0, min(100.0, _f(t.get("partial_tp_pct"))))
    close_lots = int(round(lots_total * pct / 100.0))
    if close_lots >= lots_open:
        close_lots = lots_open - 1                           # always keep at least 1 lot open
    d["partial_started"] = True
    _save_trade(store, t)
    try:
        if close_lots >= 1:
            # 1) close the 75% part at the market (reduce-only)
            res = _close_order(s, prod, close_lots, side_num, _cid(uid, "p"))
            _await_fill(s, res.get("id"))
            remaining = lots_open - close_lots
            # 2) place the new stop for the rest FIRST, then cancel the old stop
            new_stop, stop_rounded = _place_stop(s, prod, remaining, side_num, t.get("stop_price"),
                                                 _cid(uid, "s2"))
            old_stop = d.get("stop_order_id")
            d["stop_order_id"], d["stop_price"] = new_stop.get("id"), stop_rounded
            d["lots_open"] = remaining
            _save_trade(store, t)
            if old_stop and int(old_stop) != int(new_stop.get("id") or 0):
                _cancel(s, pid, old_stop)
            # 3) replace the target order with one for the rest
            tgt_note = ""
            try:
                new_tgt, tgt_rounded = _place_target(s, prod, remaining, side_num, t.get("target_price"),
                                                     _cid(uid, "t2"))
                old_tgt = d.get("target_order_id")
                d["target_order_id"], d["target_price"] = new_tgt.get("id"), tgt_rounded
                _save_trade(store, t)
                if old_tgt and int(old_tgt) != int(new_tgt.get("id") or 0):
                    _cancel(s, pid, old_tgt)
            except Exception as exc:                          # noqa: BLE001
                tgt_note = (f"\nThe target order could not be replaced ({exc}). The old target order stays; "
                            "check the Delta app.")
            d["partial_done"] = True
            _save_trade(store, t)
            _alert(msgs, f"Delta {ENV_LABEL[env]}: 1:1 hit, {close_lots} of {lots_total} lot closed",
                   f"Voroa closed {close_lots} lot at 1:1 on Delta.\n"
                   f"Stop moved to ${d['stop_price']:,.2f} for the rest ({remaining} lot): at this stop the whole "
                   "trade ends at zero or a small profit after all fees.\n"
                   f"Target for the rest: ${_f(d.get('target_price')):,.2f}.{tgt_note}",
                   priority=5, tags=["moneybag"])
        else:
            # 1 lot (or a remainder too small to split): move the WHOLE stop to the fee-safe price
            contract = _f(prod.get("contract_value"), 0.001) or 0.001
            qty_full = lots_open * contract
            lock_usd = _f(t.get("lock_profit_usd"))
            safe = engine._fee_safe_price(qty_full, _f(t.get("entry_price")), side_num,
                                          _f(t.get("fee_pct")), lock_usd, 0.0)
            if safe is None:
                safe = _f(t.get("stop_price"))
            entry = _f(t.get("entry_price"))
            safe = max(safe, entry) if side_num > 0 else min(safe, entry)
            new_stop, stop_rounded = _place_stop(s, prod, lots_open, side_num, safe, _cid(uid, "s2"))
            old_stop = d.get("stop_order_id")
            d["stop_order_id"], d["stop_price"] = new_stop.get("id"), stop_rounded
            d["partial_done"] = True
            _save_trade(store, t)
            if old_stop and int(old_stop) != int(new_stop.get("id") or 0):
                _cancel(s, pid, old_stop)
            _alert(msgs, f"Delta {ENV_LABEL[env]}: 1:1 hit, stop moved to break-even",
                   f"{lots_open} lot cannot be split into 75% and 25% on Delta (whole lots only), so the "
                   "whole lot stays open and nothing was closed.\n"
                   f"The stop of the whole lot moved to ${d['stop_price']:,.2f} (entry ${entry:,.2f}): at this "
                   "price the trade ends at zero or a small profit after all fees.\n"
                   f"Target stays ${_f(d.get('target_price')):,.2f}.",
                   priority=5, tags=["moneybag"])
    except Exception as exc:                                  # noqa: BLE001
        # The stop on Delta was not lost (the old stop stays when the new one could not be placed).
        d["error"] = str(exc)
        d["partial_error"] = str(exc)
        _save_trade(store, t)
        _alert(msgs, f"Delta {ENV_LABEL[env]}: problem at the 1:1 move",
               f"{exc}\n\nCheck the position in your Delta {ENV_LABEL[env]} app. "
               "Voroa will close it when the paper trade closes.")


def _move_stop(s, store, t, msgs):
    """Move the Delta stop order to the paper trade's trailed stop: place the new one first, then cancel the old."""
    d = t["delta"]
    uid = t.get("uid") or f"id{t.get('id')}"
    side_num = int(t.get("side_num") or 0)
    prod = btcusd(s)
    pid = d.get("product_id") or prod["id"]
    d["product_id"] = pid
    new_px = _f(t.get("stop_price"))
    cur_px = _f(d.get("stop_price"))
    if new_px <= 0 or abs(new_px - cur_px) < 0.005:
        return False
    lots_open = max(1, int(d.get("lots_open") or d.get("lots") or 1))
    new_stop, stop_rounded = _place_stop(s, prod, lots_open, side_num, new_px,
                                         _cid(uid, f"st{int(time.time()) % 100000}"))
    old_stop = d.get("stop_order_id")
    d["stop_order_id"], d["stop_price"] = new_stop.get("id"), stop_rounded
    _save_trade(store, t)
    if old_stop and int(old_stop) != int(new_stop.get("id") or 0):
        _cancel(s, pid, old_stop)
    return True


def _sync_stop_size(s, store, t):
    """Keep the resting stop (and our open-lot note) no bigger than the position Delta reports.

    The reduce-only limit target can fill in parts while the stop waits. Then Delta's position is
    smaller than the stop order that was placed for the full lot. Voroa replaces the stop with one
    for what is left (place the new one first, then cancel the old), and lowers lots_open so the
    final close never asks for more lots than exist. Returns True when something was changed.
    """
    d = t["delta"]
    uid = t.get("uid") or f"id{t.get('id')}"
    side_num = int(t.get("side_num") or 0)
    prod = btcusd(s)
    pid = d.get("product_id") or prod["id"]
    pos = _position(s, pid)
    # Only our own direction counts. A flat (or opposite) position means the exchange already closed it.
    left = abs(int(pos)) if pos and ((pos > 0) == (side_num > 0)) else 0
    if left <= 0:
        return False
    changed = False
    oid = d.get("stop_order_id")
    if oid:
        try:
            o = _order_by_id(s, oid)
            st = str(o.get("state") or "").lower()
            cur = int(_f(o.get("unfilled_size"), _f(o.get("size")))) if st == "open" else 0
        except Exception as exc:                              # noqa: BLE001 - leave the stop as it is
            print(f"[delta] stop size check {oid}: {exc}", flush=True)
            cur = 0
        if cur > left:
            new_stop, stop_rounded = _place_stop(s, prod, left, side_num, _f(t.get("stop_price")),
                                                 _cid(uid, f"sr{int(time.time()) % 100000}"))
            d["stop_order_id"], d["stop_price"] = new_stop.get("id"), stop_rounded
            d["stop_size"] = left
            _save_trade(store, t)
            if int(new_stop.get("id") or 0) != int(oid):
                _cancel(s, pid, oid)
            changed = True
    if int(d.get("lots_open") or 0) > left:
        d["lots_open"] = left
        _save_trade(store, t)
        changed = True
    return changed


def _do_close(s, store, t, msgs):
    """Close what is left on Delta when the paper trade closes, and cancel leftover orders."""
    d = t["delta"]
    env = d.get("env") or _creds(s)[2]
    uid = t.get("uid") or f"id{t.get('id')}"
    side_num = int(t.get("side_num") or 0)
    prod = btcusd(s)
    pid = d.get("product_id") or prod["id"]
    d["product_id"] = pid
    if d.get("partial_error") and not d.get("partial_done"):
        # A partial move was interrupted. Close by the position size Delta reports, not our note.
        pass
    lots_open = max(0, int(d.get("lots_open") or d.get("lots") or 1))
    err = None
    if lots_open > 0:
        try:
            res = _close_order(s, prod, lots_open, side_num, _cid(uid, "c"))
            _await_fill(s, res.get("id"))
        except Exception as exc:                              # noqa: BLE001
            # It is normal to fail here when Delta's own stop or target already closed the position.
            pos = None
            try:
                pos = _position(s, pid)
            except Exception as exc2:                         # noqa: BLE001
                print(f"[delta] position check after close error: {exc2}", flush=True)
            if pos not in (0, None):
                err = str(exc)
    if err:
        if d.get("close_error") != err:                       # alert once per different error
            d["close_error"] = err
            _save_trade(store, t)
            _alert(msgs, f"Delta {ENV_LABEL[env]}: could not close the position",
                   f"{err}\n\nThe position may still be open on Delta {ENV_LABEL[env]}. Voroa will try again "
                   "on its next pass. Check your Delta app.")
        return
    old_orders = [d.get("stop_order_id"), d.get("target_order_id")]
    for oid in old_orders:
        if oid:
            _cancel(s, pid, oid)
    d.update(closed=True, state="closed", closed_at=pd.Timestamp.now(tz="UTC").isoformat())
    d.pop("close_error", None)
    _save_trade(store, t)
    _alert(msgs, f"Delta {ENV_LABEL[env]}: {t.get('side')} position closed",
           f"Voroa closed the rest of the position on Delta ({engine._friendly_reason(t.get('exit_reason'))}) "
           "and cancelled its stop and target orders.\n"
           f"Paper exit ${_f(t.get('exit_price')):,.2f}.",
           priority=4, tags=["white_check_mark"])


# ------------------------------------------------------------------ one trade, then the pass

def _sync_trade(s, store, t, msgs):
    env = _creds(s)[2]
    d = t.get("delta")
    if isinstance(d, dict) and d.get("env") and d.get("env") != env:
        return                                                # a block from the other account (demo/live)
    status = t.get("status")
    if not isinstance(d, dict):
        if status != "OPEN" or not enabled(s):
            return
        if t.get("trigger") == "force-hours" and s.get("force_session_demo_only") and env != "demo":
            return                                            # a Demo-only off-hours session never sends to LIVE
        en_at = s.get("delta_enabled_at")
        if not en_at or not t.get("entry_time"):
            return
        try:
            if pd.Timestamp(t["entry_time"]) < pd.Timestamp(en_at):
                return                                        # opened before the switch was turned on
        except Exception:                                     # noqa: BLE001
            return
        _open_on_delta(s, store, t, msgs)
        return
    state = str(d.get("state") or "")
    if state == "placing":
        _recover_placing(s, store, t, msgs)
        return
    if state in ("error", "not_entered"):
        return
    if state == "pending_entry":
        _check_pending_entry(s, store, t, msgs)
        if str((t.get("delta") or {}).get("state") or "") != "open" or status != "OPEN":
            return
    if status == "OPEN":
        if state == "open":
            # The limit target can fill in parts: never let the stop order be bigger than what is left.
            try:
                _sync_stop_size(s, store, t)
            except Exception as exc:                          # noqa: BLE001 - the old stop stays in place
                msg = f"stop size check failed: {exc}"
                if d.get("last_sync_error") != msg:
                    d["last_sync_error"] = msg
                    _save_trade(store, t)
        if t.get("partial_done") and not d.get("partial_done") and not d.get("partial_started"):
            _do_partial(s, store, t, msgs)
            return
        if state == "open" and t.get("trail_after_1r"):
            # The paper stop trails the last closed candles after 1:1: keep the Delta stop in step.
            if d.get("stop_order_id") and abs(_f(t.get("stop_price")) - _f(d.get("stop_price"))) > 0.005:
                try:
                    _move_stop(s, store, t, msgs)
                except Exception as exc:                      # noqa: BLE001 - the old stop stays in place
                    d["last_sync_error"] = f"stop move failed: {exc}"
                    _save_trade(store, t)
            if (d.get("target_order_id") and not bool(t.get("trail_keep_target", True))):
                try:                                          # no final target on this trade: remove it on Delta
                    pid = d.get("product_id") or btcusd(s)["id"]
                    _cancel(s, pid, d["target_order_id"])
                    d["target_order_id"] = None
                    _save_trade(store, t)
                except Exception as exc:                      # noqa: BLE001
                    d["last_sync_error"] = f"target cancel failed: {exc}"
                    _save_trade(store, t)
        return
    if status == "CLOSED" and not d.get("closed"):
        _do_close(s, store, t, msgs)


def sync(store, s=None, notify=True):
    """One Delta pass over the trades. Never raises. Returns the phone messages it produced."""
    msgs = []
    try:
        s = engine.merge_settings(store.read("settings") if s is None else s)
    except Exception as exc:                                  # noqa: BLE001
        print(f"[delta] cannot read settings: {exc}", flush=True)
        return msgs
    key, secret, env = _creds(s)
    if not (key and secret):
        return msgs
    lock = None
    status_text = ""
    ok = True
    try:
        lock = store.acquire_lock("delta", 120)
        if not lock:
            return msgs
        state = store.read("state") or {}
        trades = state.get("trades", [])
        any_delta = any(isinstance(t.get("delta"), dict) and t["delta"].get("env") == env for t in trades)
        if not s.get("delta_enabled") and not any_delta:
            return msgs
        acted = []
        for t in trades:
            try:
                before = len(msgs)
                _sync_trade(s, store, t, msgs)
                if len(msgs) > before:
                    acted.append(str(t.get("id")))
            except Exception as exc:                          # noqa: BLE001
                ok = False
                msg = f"{type(exc).__name__}: {exc}"
                print(f"[delta] trade {t.get('id')}: {msg}", flush=True)
                d = t.get("delta")
                if isinstance(d, dict) and d.get("last_sync_error") != msg:
                    d["last_sync_error"] = msg
                    _save_trade(store, t)
                    _alert(msgs, f"Delta {ENV_LABEL[env]}: connection problem",
                           f"{msg}\n\nVoroa will try again on its next pass. Check the Delta app and the key.")
        status_text = ("Last Delta pass: " + (f"acted on trade(s) {', '.join(acted)}." if acted
                                              else "no change.")) if ok else "Last Delta pass had an error (see the phone message)."
    except Exception as exc:                                  # noqa: BLE001
        ok = False
        status_text = f"Delta pass failed: {type(exc).__name__}: {exc}"
        print(f"[delta] {status_text}", flush=True)
    finally:
        if lock:
            try:
                store.release_lock("delta", lock)
            except Exception:                                 # noqa: BLE001
                pass
    try:
        fresh = store.read("state")
        if fresh is not None:
            fresh["delta_status"] = {"at": pd.Timestamp.now(tz="UTC").isoformat(), "ok": ok, "text": status_text,
                                     "env": env}
            store.write("state", fresh)
    except Exception as exc:                                  # noqa: BLE001
        print(f"[delta] could not save the status: {exc}", flush=True)
    if notify:
        _deliver(s, msgs)
    return msgs
