"""Render entry point: python main.py

  * starts the Streamlit dashboard as a child process on $PORT,
  * runs the paper-trading worker in a background thread (works even if nobody
    has the page open), and
  * pings the app's own public URL every 10 minutes while something needs it awake
    (trading running/paused or an open trade); when trading is STOPPED it stops pinging so
    Render's free plan can sleep and save instance hours.
"""
import os
import signal
import subprocess
import sys
import threading
import time

import pandas as pd
import requests

import delta
import engine
import providers
from signals import INTERVAL_MIN
from store import Store

STORE = Store()


def start_streamlit():
    port = os.environ.get("PORT", "8501")
    cmd = [sys.executable, "-m", "streamlit", "run", "app.py", "--server.port", port,
           "--server.address", "0.0.0.0", "--server.headless", "true",
           "--browser.gatherUsageStats", "false"]
    return subprocess.Popen(cmd), port


def wait_for_streamlit(proc, port, timeout=150):
    """Wait until the page answers before starting the background threads.

    On the free instance (0.1 CPU) a worker cycle at the same moment as Streamlit's own
    start-up can starve the page, so its health check fails.  The page gets the CPU first.
    """
    url = f"http://127.0.0.1:{port}/_stcore/health"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            if requests.get(url, timeout=2).status_code < 400:
                return True
        except Exception:                                         # noqa: BLE001
            pass
        time.sleep(2)
    return False


def _sleep_notice(s, url):
    """Send one Telegram message before the app lets Render put it to sleep."""
    try:
        send = engine._notifier(s)
        if send is None:
            return
        when = engine._fmt_ist(pd.Timestamp.now(tz="UTC"))
        send("BTC trader: app is going to sleep",
             "Nothing needs the app awake now, so Render will put it to sleep in about "
             "15 minutes.\n\n"
             "Your settings and trades are saved. Open this link to wake it, and it will "
             "continue from the same point:\n"
             f"{url}\n\n"
             f"Time: {when}")
        print("[pinger] sleep message sent", flush=True)
    except Exception as exc:                                          # noqa: BLE001
        print(f"[pinger] cannot send the sleep message: {exc}", flush=True)


def pinger():
    url = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL")
    told_sleep = False
    while url:
        time.sleep(600)
        try:
            s = engine.merge_settings(STORE.read("settings"))
            reason = engine.needs_awake(s, STORE.read("state") or {})
            if reason is None:                                        # everything stopped: let Render sleep
                print("[pinger] nothing needs the app awake: not pinging", flush=True)
                if not told_sleep:
                    _sleep_notice(s, url)
                    told_sleep = True
                continue
            told_sleep = False
            requests.get(url, timeout=20)
        except Exception as exc:                                      # noqa: BLE001
            print(f"[pinger] {exc}", flush=True)


def fx_capturer():
    """Capture the public USD -> INR rate once an hour so the dashboard's rupee figures stay fresh."""
    while True:
        try:
            rate, source, captured = providers.usd_inr_quote()
            STORE.write("usd_inr", {"rate": rate, "captured_utc": captured, "source": source})
            print(f"[fx] ₹{rate:,.2f} per $1 from {source}", flush=True)
        except Exception as exc:                                      # noqa: BLE001
            print(f"[fx] cannot capture the USD->INR rate: {exc}", flush=True)
        time.sleep(7200)


def _candle_seen(store, expected_open):
    """True when the saved state has already processed the candle that opened at `expected_open`."""
    try:
        seen = (store.read("state") or {}).get("last_candle_time")
        return bool(seen) and pd.Timestamp(seen) >= pd.Timestamp(expected_open)
    except Exception:                                         # noqa: BLE001 - keep the normal timing
        return True


def worker():
    """Run one cycle right after each candle closes (plus once at start-up)."""
    last_done, retries = None, 0
    last_read, settings = 0.0, None
    ip_day = None
    while True:
        if settings is None or time.monotonic() - last_read >= 60:   # read settings once a minute
            try:
                settings = engine.merge_settings(STORE.read("settings"))
            except Exception as exc:                              # noqa: BLE001
                print(f"[worker] cannot read settings: {exc}", flush=True)
                settings = None
            last_read = time.monotonic()
        try:
            minutes = INTERVAL_MIN[(settings or {}).get("interval", "5m")]
        except Exception:                                         # noqa: BLE001
            minutes = 5
        now = pd.Timestamp.now(tz="UTC")
        boundary = now.floor(f"{minutes}min")
        if last_done != boundary and now >= boundary + pd.Timedelta(seconds=4):
            today_utc = pd.Timestamp.now(tz="UTC").date()
            if today_utc != ip_day:                           # address lookup once a day, not every candle
                ip_day = today_utc
                try:
                    providers.log_ip(STORE)
                except Exception:                              # noqa: BLE001
                    pass
            # The candle that just closed opened `minutes` before this boundary.
            expected = boundary - pd.Timedelta(minutes=minutes)
            # Inside the trading window only: if Delta has not published the new closed candle yet,
            # check again every 5 seconds, for at most 30 seconds after the close.
            quick_until = (boundary + pd.Timedelta(seconds=30)
                           if engine._in_window(settings or {}, boundary) else None)
            ok, seen_new = True, False
            while True:
                ok = engine.run_cycle(STORE)
                if ok and _candle_seen(STORE, expected):
                    seen_new = True
                    break
                if ok:                                         # no new closed candle yet
                    if quick_until is None or pd.Timestamp.now(tz="UTC") >= quick_until:
                        break
                    time.sleep(5)
                    continue
                retries += 1
                if retries >= 6:                               # give up on this candle after ~6 tries
                    break
                time.sleep(5)
            try:
                delta.sync(STORE)                             # mirror the paper trades on Delta when switched on
            except Exception as exc:                      # noqa: BLE001
                print(f"[delta] {type(exc).__name__}: {exc}", flush=True)
            if seen_new or ok or retries >= 6:                # done with this candle
                last_done, retries = boundary, 0
        time.sleep(15)


def telegram_bot():
    """Reply to any Telegram message from the saved chat with the current trader status."""
    offset = None
    last_read, s = 0.0, None
    while True:
        try:
            if s is None or time.monotonic() - last_read >= 30:       # read settings every 30 seconds
                s = engine.merge_settings(STORE.read("settings"))
                last_read = time.monotonic()
            token = str(s.get("notify_telegram_token") or "").strip()
            chats = engine._telegram_chats(s)
            if not (token and chats):
                offset = None
                s = None
                time.sleep(30)
                continue
            r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                             params={"offset": offset, "timeout": 25}, timeout=40)
            data = r.json()
            if not data.get("ok"):
                print(f"[bot] getUpdates failed: {data.get('description')}", flush=True)
                time.sleep(20)
                continue
            for upd in data.get("result", []):
                offset = int(upd["update_id"]) + 1
                msg = upd.get("message") or {}
                cid = str((msg.get("chat") or {}).get("id") or "")
                if not cid:
                    continue
                if cid not in chats:                          # unknown chat: only tell it its ID
                    try:
                        providers.telegram_send(
                            token, cid, "BTC trader: add this chat",
                            f"Your chat ID is {cid}.\n\nSend this number to the trader owner. "
                            "After it is added, this chat gets every new signal. "
                            "Any message here then shows the latest status.")
                    except Exception as exc:                  # noqa: BLE001
                        print(f"[bot] reply to new chat failed: {type(exc).__name__}: {exc}", flush=True)
                    continue
                state = STORE.read("state") or {}
                try:
                    status = engine.status_text(s, state)
                except Exception as exc:                      # noqa: BLE001
                    status = f"Could not read the trader state: {type(exc).__name__}: {exc}"
                providers.telegram_send(token, cid, "BTC trader status", status)
        except Exception as exc:                              # noqa: BLE001
            print(f"[bot] {type(exc).__name__}: {exc}", flush=True)
            time.sleep(15)


def main():
    proc, port = start_streamlit()
    ready = wait_for_streamlit(proc, port)
    if proc.poll() is not None:
        sys.exit(proc.returncode or 1)
    print(f"[start] page health: {'ok' if ready else 'not seen in time'}, starting background threads", flush=True)
    for target in (worker, pinger, fx_capturer, telegram_bot):
        threading.Thread(target=target, daemon=True).start()

    def stop(*_):
        proc.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while proc.poll() is None:
        time.sleep(30)
    sys.exit(proc.returncode or 1)


if __name__ == "__main__":
    main()
