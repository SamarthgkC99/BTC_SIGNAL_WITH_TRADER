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
    url = os.environ.get("RENDER_EXTERNAL_URL")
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
        time.sleep(3600)


def worker():
    """Run one cycle right after each candle closes (plus once at start-up)."""
    last_done, retries = None, 0
    while True:
        try:
            settings = engine.merge_settings(STORE.read("settings"))
            minutes = INTERVAL_MIN[settings["interval"]]
        except Exception as exc:                                  # noqa: BLE001
            print(f"[worker] cannot read settings: {exc}", flush=True)
            minutes = 5
        now = pd.Timestamp.now(tz="UTC")
        boundary = now.floor(f"{minutes}min")
        if last_done != boundary and now >= boundary + pd.Timedelta(seconds=4):
            try:
                providers.log_ip(STORE)
            except Exception:                                  # noqa: BLE001
                pass
            ok = engine.run_cycle(STORE)
            retries = 0 if ok else retries + 1
            if ok or retries >= 6:                                # give up on this candle after ~6 tries
                last_done, retries = boundary, 0
            time.sleep(10 if not ok else 1)
        time.sleep(10)


def main():
    proc = start_streamlit()
    for target in (worker, pinger, fx_capturer):
        threading.Thread(target=target, daemon=True).start()

    def stop(*_):
        proc.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while proc.poll() is None:
        time.sleep(5)
    sys.exit(proc.returncode or 1)


if __name__ == "__main__":
    main()
