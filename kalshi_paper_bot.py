#!/usr/bin/env python3
"""One-shot Kalshi market evaluator with paper-only trade logging.

This script only reads public market data. It never authenticates or submits orders.
"""

import argparse
import csv
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote

import requests

DEFAULT_BASE_URL = "https://external-api.kalshi.com/trade-api/v2"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticker", required=True, help="Kalshi market ticker")
    parser.add_argument(
        "--fair-probability",
        required=True,
        type=Decimal,
        help="Your estimated probability of YES, from 0 to 1 (exclusive)",
    )
    parser.add_argument(
        "--min-edge-cents",
        type=Decimal,
        default=Decimal("3"),
        help="Minimum estimated edge over the YES ask, in cents (default: 3)",
    )
    parser.add_argument(
        "--max-price-cents",
        type=Decimal,
        default=Decimal("95"),
        help="Maximum simulated YES purchase price, in cents (default: 95)",
    )
    parser.add_argument(
        "--contracts", type=int, default=1, help="Contracts to paper trade (default: 1)"
    )
    parser.add_argument(
        "--log",
        default="paper_trades.csv",
        help="CSV paper-trade log path (default: paper_trades.csv)",
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("KALSHI_BASE_URL", DEFAULT_BASE_URL),
        help="Kalshi Trade API v2 base URL (or KALSHI_BASE_URL)",
    )
    return parser.parse_args()


def as_cents(market, cents_field, dollars_field):
    """Return a price as Decimal cents, handling API integer/dollar fields."""
    value = market.get(cents_field)
    if value is not None:
        return Decimal(str(value))
    value = market.get(dollars_field)
    if value is not None:
        return Decimal(str(value)) * 100
    return None


def fetch_market(base_url, ticker):
    url = f"{base_url.rstrip('/')}/markets/{quote(ticker, safe='')}"
    response = requests.get(url, timeout=15)
    response.raise_for_status()
    payload = response.json()
    market = payload.get("market", payload)
    if not isinstance(market, dict):
        raise ValueError("Unexpected market response format")
    return market


def append_paper_trade(path, ticker, contracts, ask_cents, fair_probability, edge_cents):
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    has_header = file_path.exists() and file_path.stat().st_size > 0
    with file_path.open("a", newline="", encoding="utf-8") as csvfile:
        writer = csv.writer(csvfile)
        if not has_header:
            writer.writerow(
                ["timestamp_utc", "ticker", "side", "contracts", "simulated_price_cents", "fair_probability", "edge_cents", "simulated_cost_cents"]
            )
        writer.writerow(
            [
                datetime.now(timezone.utc).isoformat(),
                ticker,
                "yes",
                contracts,
                str(ask_cents),
                str(fair_probability),
                str(edge_cents),
                str(ask_cents * contracts),
            ]
        )


def main():
    args = parse_args()
    if not (Decimal("0") < args.fair_probability < Decimal("1")):
        print("--fair-probability must be between 0 and 1 (exclusive).", file=sys.stderr)
        return 2
    if args.contracts < 1:
        print("--contracts must be at least 1.", file=sys.stderr)
        return 2
    if args.min_edge_cents < 0 or not (Decimal("0") < args.max_price_cents <= 100):
        print("Price and edge limits are out of range.", file=sys.stderr)
        return 2

    try:
        market = fetch_market(args.base_url, args.ticker)
    except (requests.RequestException, ValueError) as exc:
        print(f"Could not retrieve market: {exc}", file=sys.stderr)
        return 1

    status = str(market.get("status", "unknown")).lower()
    if status not in ("unknown", "open", "active"):
        print(f"Market is not open (status: {status}); no paper trade recorded.")
        return 0

    ask_cents = as_cents(market, "yes_ask", "yes_ask_dollars")
    if ask_cents is None or ask_cents <= 0 or ask_cents > 100:
        print("No valid YES ask price in the API response; no paper trade recorded.")
        return 0

    fair_value_cents = args.fair_probability * 100
    edge_cents = fair_value_cents - ask_cents
    print(f"Market: {market.get('ticker', args.ticker)} ({status})")
    print(f"YES ask: {ask_cents}¢ | Your fair value: {fair_value_cents:.2f}¢ | Estimated edge: {edge_cents:.2f}¢")

    if ask_cents > args.max_price_cents:
        print(f"No paper trade: ask exceeds max price ({args.max_price_cents}¢).")
        return 0
    if edge_cents < args.min_edge_cents:
        print(f"No paper trade: edge is below the minimum ({args.min_edge_cents}¢).")
        return 0

    try:
        append_paper_trade(args.log, args.ticker, args.contracts, ask_cents, args.fair_probability, edge_cents)
    except OSError as exc:
        print(f"Could not write paper-trade log: {exc}", file=sys.stderr)
        return 1
    print(
        f"PAPER BUY YES: {args.contracts} contract(s) at {ask_cents}¢; "
        f"simulated cost {ask_cents * args.contracts}¢. Logged to {args.log}."
    )
    print("No live order was sent.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except InvalidOperation:
        print("Invalid decimal value supplied.", file=sys.stderr)
        raise SystemExit(2)
