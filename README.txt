BTC Momentum-Level Study + Demo (paper) Trader
==============================================
Simulation only. No real orders, no exchange accounts, no trading credentials.

Files
  main.py       Render entry point: starts the dashboard, the background trader and a keep-alive pinger
  app.py        Streamlit page: Study | Live P&L | Trading activity | Settings
  signals.py    Signal engine (your original logic + the fixes)
  engine.py     Paper-trading rules, P&L, summaries
  providers.py  Public candle APIs: Binance -> (Delta India BTCUSD perp, Coinbase, Kraken = USD) -> Bybit -> OKX -> KuCoin
  store.py      Upstash Redis (REST) or local JSON-file fallback
  render.yaml   Render blueprint (free plan, Singapore region)

Trading rules (all editable in Settings)
  * Trading hours only. The trader acts on the historical study's window: Tuesday and
    Wednesday (Thursday is skipped by default - Settings: "Skip Thursday"), 19:00-23:00 IST,
    judged by the signal candle's close time. Signals at any other time are logged as skipped
    and never traded. Every still-open position is closed at 23:00 IST, profit or loss
    (exit reason WINDOW_END).
  * Trade direction (v26 rule). A signal's side depends on the pattern:
      - STRONG CLOSE through the level = continuation. The trade goes with the pattern's own
        side: a strong close ABOVE the level is a BUY, a strong close BELOW it is a SELL, even
        when that goes against the level's origin direction.
      - REJECTION off the level = the level holding. The trade follows the level's origin
        direction, exactly as the Historical event study shows it: Bullish-origin level -> BUY,
        Bearish-origin level -> SELL.
    If a signal has no usable
    direction (a bare level touch, or a rejection on a level with no Bullish/Bearish origin),
    the trade is skipped. There is no switch for the rule and the Force button does not lift
    it. The event study shows the side the rule gives each row in its trade_side column.
  * Only a defined pattern is a signal. A strong close through the level or a rejection off it
    makes the event a signal; a bare level touch with no pattern is shown on the Study tab as
    "not a signal (no pattern)", its trade column is empty, and the trader never acts on it -
    not in the window, not on a restart, and not through the Force button.
  * Today's levels only. The trader enters only on a level from the current IST day, in the
    window and in the Force button alike. A restart, a catch-up or a carry-in can no longer
    carry yesterday's signal into today: rows from earlier days are history. A restart still
    cannot trade the same signal twice. A level that already gave a trade that is now closed is
    finished: the trader waits for a signal from another new level. While a trade of that
    direction is still open it is simply kept (one position at a time), and an opposite signal
    flips it.
  * Today's newest signal, both sides. The Force button first drops every level made on an
    earlier day, then takes the newest SIGNAL by signal (world) time, whatever side the direction
    rule gives - a strong close trades its pattern's side and a rejection its level's origin - so
    a trade is never refused for where the price sits on the chart. A bare level touch is not a
    signal and cannot be forced. A level from an earlier day is never carried into today, and a
    signal that fires today off yesterday's level is skipped instead of blocking the day.
  * No gap filter (removed in v33). The entry is taken however far the price is past its own
    level. The old minimum and maximum distance settings and their Settings fields are gone,
    and any saved values are dropped. 2026 test (1 lot, current rules, gap filter off):
    57 trades, 25 wins, gross -$2.30, fees $4.90, net -$7.20 (about -Rs 670). The same year
    at gap 0.50% gave 6 trades and +$1.67 (about +Rs 155); at gap 0.75% it gave -$0.95.
  * No old-signal carry-in (default OFF). The window's first cycle no longer takes a signal
    from before 19:00 at the current price. Only a signal that closes inside the window is
    traded. Tick "carry-in" in Settings to turn the old behaviour back on.
  * Stop at the previous structure (fixed 22 Dec 2026). The stop is the extreme of the last N
    candles up to and including the signal candle (N = 'Previous structure lookback', default
    10 candles = 50 minutes): the LOWEST low for a BUY, the HIGHEST high for a SELL. Before this,
    the stop used the last swing low/high that needed 10 candles on each side to be confirmed, so
    it could be a stale 50-minute-old swing only a few dollars from the entry (trade #3 on
    22 Dec: BUY 44,860, stop 44,833.50, stopped in 1 candle, then price went to 45,500+).
  * 1h 20-EMA trend filter (default ON, v35, 23 Dec 2026). Above the 1h 20-EMA: BUY signals
    only. Below it: SELL signals only. A signal against the trend is skipped (auto and Force).
    The side checked is the side the trade would take (a rejection follows its level's origin).
    The 1h closes come from 300 closed 1h candles; if that fetch fails, the loaded candles are
    resampled to the hour. Settings: "1h 20-EMA trend filter". The page shows the current 1h
    trend under the Latest signal box.
  * Partial target at 1:1 + trailing stop (default ON, v35, 23 Dec 2026). When the price
    reaches the 1:1 distance (the same as the stop), 75% of the lot is closed there and that
    profit is booked; the stop of the rest moves to a fee-safe price at or past the entry, and
    the rest then TRAILS: the stop moves to the lowest low (BUY) or highest high (SELL) of the
    last 2 closed 5m candles, only forward, never back. The 1.5R final target stays active
    (`tp_rr`, default 1.5R). The trade ends at the trailed stop, that final target, the
    opposite signal or 23:00 IST. Settings: "Close this % of the lot at the 1:1 target" (0 =
    off), "Final target for the rest of the lot", "Trail the stop after 1:1", "Trailing stop
    candles" (N, default 2) and "Keep the 1.5R final target while the stop trails". On Delta the
    75% part is closed and the stop order is replaced as it trails (new stop first, then the old
    one is cancelled); the phone message says so at the 1:1 close. If fees are charged on both
    parts, both are included in the trade's result.
  * v35 replay (23 Dec 2026, 1 lot, fee 0.059% per side, final rules with the 1h 20-EMA trend
    filter, 75% at 1:1, rest trails the last 2 closed candles, 1.5R target kept):
      2025: 36 trades, 19 wins (52.8%), gross +$1.58, fees $4.31, net -$2.72 (about -Rs 253).
            Exits: STOP 25, WINDOW_END 10, TARGET 1.
      2026: 32 trades, 14 wins (43.8%), gross -$3.06, fees $2.69, net -$5.74 (about -Rs 534).
            Exits: STOP 17, WINDOW_END 13, TARGET 2.
    Both years still lose: fees are bigger than the gross profit in 2025, and 2026 is negative
    before fees. Details in the chat. The 1h trend filter checks the side the trade takes
    (the earlier v34 replay checked the pattern's raw side for rejections).
  * 16 Dec 2026 replays (2025 year):
      - All four new defaults (gap 0.75, no carry-in, no Thursday, 75% at 1:1 + rest to 1.5R):
        1 trade in the whole year, -$0.52. The 2025 window had only 7 in-window signals; just
        1 was on Tue/Wed with a 0.75%+ gap. The new defaults cut trading a lot.
      - Old entries (gap 0.45 + carry-in + Thursday) with only the new target, 1.5R + 75% at
        1:1: 110 trades, 44 wins, gross -$13.98, fees $13.27, net -$27.25, total R -39.97
        (exits STOP 65, WINDOW_END 42, TARGET 2, REVERSED 1). Against the 1:1 target at the
        same entries: -$20.62. In 2025 the 1.5R target was hit only twice, and the moved stop
        turned many small winners into breakeven. The partial target did not help this sample.
  * Automatic window trades per IST day: a Settings field (1-50, default 4). The worker's
    window entries are capped at that many per IST date, flips included. The Force button is the
    test lane: it is never counted and has no daily limit.
  * Carry-in when the window opens (Settings, on by default). The window is only four hours,
    and a qualifying pattern lands inside it on barely one evening in three, so at the window's
    first cycle the trader also takes that IST day's newest signal even if its candle closed
    before 19:00 (e.g. 14:15). It enters at the current price, keeps the 23:00 IST close, counts
        toward the day's cap, and happens at most once a day - only when no automatic trade has been
    made that day yet. Untick it to trade only signals whose own candle closed inside the
    window.
  * Force trading hours (Live P&L tab). Start a 30 min / 1 hour / 2 hour / 4 hour session and the
    clock stops mattering: for as long as it runs the trader takes TODAY's signals automatically,
    exactly as it does inside the window, with NO limit on how many. On Start it also takes
    today's newest signal straight away at the live price, so the session begins with a trade
    instead of waiting for the next one. Only the hours change: today's levels, a defined
    pattern, the direction rule, one position at a time, your settings filters and the exit rules
    all work exactly as usual, and Window trading must be RUNNING (Stop also ends the session).
    When the session ends, any position it opened is closed at the market (exit reason
    FORCE_END); those trades are tagged trigger 'force-hours', never count toward the window's
    daily cap, and keep the app awake so the trader can manage them. Inside the real Tue-Thu
    window the normal rules win (daily cap + the 23:00 close). The end time is saved, so a
    restart can neither extend nor cancel a session, and a forgotten session switches itself off
    when its end time passes. A checkbox in Settings ('Allow the Force trading hours buttons')
    can hide the buttons.
  * Flip on the opposite signal. An opposite signal closes the open position at that signal's
    price, win or lose (exit reason REVERSED), and immediately opens the other side. The Force
    button flips the same way, so you never have to close the old trade by hand first. A trade
    carried over from an older build (it may still say mode TEST, the removed second lane) is
    adopted into the one lane, so it is flipped and managed like every other position instead of
    being ignored.
  * Bad-direction cleanup. A rejection that somehow sits against its level's origin (only
    possible from an older build or a force entry made before the rule) is closed by the worker
    at the latest price with exit reason ORIGIN_FIX. A strong-close trade is never touched: it
    is allowed to sit against the origin, because its side comes from the pattern.
  * Sizing and exits. Entry at the signal candle's close (live price for a startup catch-up and
    the Force button). Lot $20 notional, initial balance $5,000. On Delta Exchange India data
    (BTCUSD perpetual) the trade is sized by a lot quantity instead, the same as the exchange's
    own quantity box: 1 lot = 0.001 BTC (about $59 at $59,000), 10 lots = 0.01 BTC. The simulated
    fee and P&L use that real notional. Other providers keep the USD-notional size. A trade ends
    at its previous-structure stop (STOP), the final 1.5R target (TARGET), the opposite signal
    (REVERSED), the 23:00 IST close (WINDOW_END), the end of a Force trading hours session
    (FORCE_END), a manual Stop (STOPPED), or the optional time exit (Max holding candles, default
    none). No moving-average exit. Fees default 0 (simulated setting).
  * Start now = trade now. On startup, or when Start is pressed, the trader takes the newest
    signal if its own candle closed inside the trading window, however old it is, and it passes
    the rules (the day's cap included). It never replays older history, and a restart
    cannot duplicate a trade. If the window is already shut at that moment the trade has no
    23:00 close and runs until the opposite signal, Stop or the time exit.
  * future_high_excursion_pct is measured AFTER the signal, so it is analysis only,
    never an entry condition.

Trader controls (Live P&L tab)
  One control: Window trading = signals inside Tue-Thu 19:00-23:00 IST.
  Start = new trades allowed (and the newest fresh signal is taken now).
  Pause = no new trades, an open trade keeps running, the app stays awake.
  Stop  = no new trades AND the open trade is closed at the live price. Never refused.
  When trading is Stopped with no open trade, the app stops pinging itself so Render can sleep
  (saves free instance hours). An outside pinger (cron-job.org) will keep waking it - pause
  that job too.
  Optional (Settings): 'Let Render sleep outside the trade window' + a cron-job.org job that
  pings only Tue-Thu ~18:30-23:30 IST uses roughly 65 instance hours a month instead of ~744.

Force trade now (the unlimited test lane)
  Below it, 'Force trading hours' turns the click into a session: Start 30 min / 1 hour / 2 hours /
  4 hours (buttons to extend by 30 min or an hour, and 'End force hours now'), and for as long as
  the session runs the trader takes today's signals by itself, with no limit, then closes any
  position still open at the market when the session ends. That is the way to let it trade
  outside Tue-Thu 19:00-23:00 IST without pressing Force for every trade.
  A manual test entry, so YOU are the consent for the one thing a human click should decide:
  the trading hours. It places ONE trade instantly at the live price following TODAY's newest
  SIGNAL (a strong close or a rejection), on the side the direction rule gives: a strong close
  trades its pattern's side, a rejection follows the level's origin (Bullish-origin -> BUY,
  Bearish-origin -> SELL). A bare level touch is not a signal, so it is never forced. A level from an earlier day is never
  carried into today: yesterday's signal cannot put on today's trade.
  It works inside or outside Tue-Thu 19:00-23:00 IST, and a trade forced outside the hours has
  no 23:00 close (it runs until the opposite signal, Stop, or the time exit).
  Forced trades are never counted in the automatic window cap, so the test lane is unlimited.
  Everything else still applies: Window trading must be RUNNING, the side follows the direction
  rule, your level-invalidated / origin-filter / data-currency settings are checked, and only
  one position is held at a time (an opposite one is flipped first). Anything blocked shows the
  reason and places nothing.

Price provider (sidebar)
  Auto chain, or choose Binance / Delta Exchange India (BTCUSD perp) / Bybit / OKX / KuCoin /
  Coinbase (USD) / Kraken (USD).
  A named provider is tried first; tick "fall back" to let the others take over if it fails.
  'Apply these study settings + provider to the trader' saves them for the background worker.
  Delta Exchange India (BTCUSD perpetual, public candles, no API key or account): USD-quoted and
  INR-margined, up to 2000 candles per request. Fees are 0.05% taker and 0.02% maker per side on
  the notional, plus 18% GST (0.059% / 0.0236% per side) - enter that in 'Fee per side (%)' in
  Settings if you want Delta's costs in the paper P&L.

Event rules (sidebar)
  Improved (default: stricter invalidation, one event per candle, cooldown 6) or Legacy (first version, cooldown 3).

INR display + automatic USD -> INR capturer
  Equity, balance, unrealized and realized P&L, the equity curve, the open-position P&L and the
  trades table (including its CSV) are shown in rupees.
  The USD -> INR rate comes from ExchangeRate-API with our own free key (1,500 requests a month,
  quota resets on the 5th; one call an hour is about 750 a month). If that key ever fails or runs
  out, it falls back to public no-key sources (open.er-api.com, then frankfurter.dev, then
  fxratesapi.com; a built-in 88 is used only if all of them fail).
  The background worker captures it once an hour and stores it with the account data, and the
  page re-captures it if the stored rate is more than an hour old. Settings shows the rate and
  when it was captured, with a 'Refresh rate now' button.
  Pin a rate in Settings ('USD -> INR rate', 0 = auto-captured) so the rupees stop moving.
  BTC prices, entry/exit prices and fees stay in USD.

Delta Exchange orders (demo or live)
  Settings -> 'Delta Exchange orders': save the API key and secret, pick Demo or LIVE and turn the
  master switch ON. Only trades opened AFTER the switch was turned on are sent. Each trade gets
  an entry, a reduce-only stop and a reduce-only limit target; Voroa mirrors the 1:1 partial, the
  trailed stop move and the close. Fees on the notional: taker 0.05%, maker 0.02% per side (+18% GST).
  'Limit entry' (off by default): the entry is a POST-ONLY limit order at the paper entry price
  (a BUY rounds down to the tick, a SELL up), so the entry and the limit target are both maker
  orders: about 0.04% for the round trip instead of 0.07%. A limit entry rests in the book:
    - if it is still waiting after 30 seconds the trade stays open on paper and the order waits;
    - each check (after every candle close) looks at the order: when it fills, the stop and the
      target are placed at once. When the paper trade closes first, the order is cancelled and
      the trade counts as not entered; a fill that lands at the same moment is closed at the market;
    - post-only never takes liquidity: if the price has already moved past the entry price the
      order is refused and the trade stays on paper only;
    - the stop is still a stop-market order, so a stop-out pays the taker fee.
  While the limit entry waits, the Delta side has no stop (there is no position yet). After it
  fills the stop is placed at the next check, so the unprotected time is up to one candle (5 min).

Reset the demo account to any balance
  Settings -> 'Reset demo account': type any starting balance in rupees for that reset. The
  balance applies to this reset only; tick 'Also save this as the normal starting balance' to
  make it the saved default too. Resetting deletes all trades and restarts from that balance
  (stored as USD at the rate shown).

Environment variables (set on Render, never in code)
  UPSTASH_REDIS_REST_URL     from the Upstash console (REST API section)
  UPSTASH_REDIS_REST_TOKEN   from the Upstash console

Run locally (Windows 11)
  python -m venv .venv
  .venv\Scripts\activate
  python -m pip install -r requirements.txt
  python main.py            (trader + dashboard)   or   streamlit run app.py   (dashboard only)
