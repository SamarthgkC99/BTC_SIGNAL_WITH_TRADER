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
    return subprocess.Popen(cmd)


def pinger():
    url = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL")
    while url:
        time.sleep(600)
        try:
            s = engine.merge_settings(STORE.read("settings"))
            reason = engine.needs_awake(s, STORE.read("state") or {})
            if reason is None:                                        # everything stopped: let Render sleep
                print("[pinger] nothing needs the app awake: not pinging", flush=True)
                continue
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


def worker():
    """Run one cycle right after each candle closes (plus once at start-up)."""
    last_done, retries = None, 0
    last_read, settings = 0.0, None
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
            try:
                providers.log_ip(STORE)
            except Exception:                                  # noqa: BLE001
                pass
            ok = engine.run_cycle(STORE)
            try:
                delta.sync(STORE)                             # mirror the paper trades on Delta when switched on
            except Exception as exc:                      # noqa: BLE001
                print(f"[delta] {type(exc).__name__}: {exc}", flush=True)
            retries = 0 if ok else retries + 1
            if ok or retries >= 6:                                # give up on this candle after ~6 tries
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
    proc = start_streamlit()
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
