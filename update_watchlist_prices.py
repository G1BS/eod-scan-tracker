"""
update_watchlist_prices.py
---------------------------
Runs once daily (after NSE close) via GitHub Actions. For every 'active'
row in watchlist_items:
  1. Fetches today's close price via yfinance
  2. Records it in watchlist_price_history
  3. Classifies the move as As Expected / Against Expectation / Reversed /
     Flat / Target Hit, and writes that back onto watchlist_items

Requires env vars: SUPABASE_URL, SUPABASE_SERVICE_KEY
"""

import os
import math
from datetime import date

import requests
import yfinance as yf

MOVE_THRESHOLD_PCT = 2.0  # below this magnitude, a move counts as "Flat"


def sb_headers(service_key):
    return {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
    }


def fetch_active_watchlist(base_url, headers):
    resp = requests.get(
        f"{base_url}/rest/v1/watchlist_items",
        headers=headers,
        params={"status": "eq.active", "select": "*"},
    )
    resp.raise_for_status()
    return resp.json()


def yf_symbol(ticker: str) -> str:
    # Assume NSE unless the user already typed an exchange suffix
    if "." in ticker:
        return ticker.upper()
    return f"{ticker.upper()}.NS"


def get_close_price(ticker: str):
    sym = yf_symbol(ticker)
    hist = yf.Ticker(sym).history(period="5d")
    if hist.empty:
        return None
    closes = hist["Close"].dropna()  # drop any NaN rows (holidays, partial data)
    if closes.empty:
        return None
    price = float(closes.iloc[-1])
    if math.isnan(price) or math.isinf(price):
        return None
    return round(price, 2)


def safe_num(x):
    """Guard against NaN/Inf ever reaching a JSON payload."""
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if (math.isnan(f) or math.isinf(f)) else f


def classify(entry_price, direction, latest_price, target, prior_peak_favorable):
    sign = 1 if direction == "bullish" else -1
    pct_change = (latest_price - entry_price) / entry_price * 100
    adjusted = pct_change * sign  # positive = moving in your favor

    peak_favorable = max(prior_peak_favorable or 0, adjusted)

    target_hit = False
    if target:
        target_hit = (direction == "bullish" and latest_price >= target) or \
                     (direction == "bearish" and latest_price <= target)

    if target_hit:
        status = "Target Hit"
    elif adjusted >= MOVE_THRESHOLD_PCT:
        status = "As Expected"
    elif adjusted <= -MOVE_THRESHOLD_PCT:
        status = "Reversed" if (prior_peak_favorable or 0) >= MOVE_THRESHOLD_PCT else "Against Expectation"
    else:
        status = "Flat"

    return pct_change, peak_favorable, status


def check_exit(entry_price, direction, latest_price, target, stop_loss):
    """Return an automatic target/stop outcome when the daily close crosses a level."""
    if direction == "bearish":
        if stop_loss is not None and latest_price >= stop_loss:
            return "Stop Loss Hit"
        if target is not None and latest_price <= target:
            return "Target Hit"
    else:
        if stop_loss is not None and latest_price <= stop_loss:
            return "Stop Loss Hit"
        if target is not None and latest_price >= target:
            return "Target Hit"
    return None


def main():
    base_url = os.environ["SUPABASE_URL"].rstrip("/")
    service_key = os.environ["SUPABASE_SERVICE_KEY"]
    headers = sb_headers(service_key)
    today = str(date.today())

    items = fetch_active_watchlist(base_url, headers)
    print(f"Found {len(items)} active watchlist item(s).")

    for item in items:
        ticker = item["ticker"]
        try:
            price = get_close_price(ticker)
            if price is None:
                print(f"  {ticker}: no valid price data today (holiday/NaN), skipping.")
                continue

            pct_change, peak_favorable, status = classify(
                entry_price=item["entry_price"],
                direction=item["direction"],
                latest_price=price,
                target=item.get("target"),
                prior_peak_favorable=item.get("peak_favorable_pct"),
            )
            exit_status = check_exit(
                item["entry_price"], item.get("direction", "bullish"), price,
                item.get("target"), item.get("stop_loss"),
            )

            # 1. Record daily price history (upsert on unique watchlist_id+date)
            history_resp = requests.post(
                f"{base_url}/rest/v1/watchlist_price_history",
                headers={**headers, "Prefer": "resolution=merge-duplicates"},
                json=[{"watchlist_id": item["id"], "price_date": today, "price": safe_num(price)}],
            )
            history_resp.raise_for_status()

            # 2. Update the summary row
            update_resp = requests.patch(
                f"{base_url}/rest/v1/watchlist_items",
                headers=headers,
                params={"id": f"eq.{item['id']}"},
                json={
                    "latest_price": safe_num(price),
                    "latest_price_date": today,
                    "pct_change": safe_num(round(pct_change, 2)),
                    "peak_favorable_pct": safe_num(round(peak_favorable, 2)),
                    "computed_status": status,
                    **({"computed_status": exit_status, "status": "closed"} if exit_status else {}),
                },
            )
            update_resp.raise_for_status()
            print(f"  {ticker}: {price} ({pct_change:+.2f}%) -> {exit_status or status}")

        except Exception as e:
            print(f"  {ticker}: FAILED - {type(e).__name__}: {e}")

    print("Done.")


if __name__ == "__main__":
    main()
