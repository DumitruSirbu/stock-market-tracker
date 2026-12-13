"""Download the holdings of every ETF in data/holdings_sources.csv and print a one-line summary each.

Run from the project folder:  python scripts/check_countries.py
Quick sanity checks: an S&P 500 fund should be ~100% United States, a world fund ~60-73%,
and every total should be close to 100.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from etf import countries  # noqa: E402  (needs the path line above)

ROW = "{:<8} {:<28} {:>9} {:>8} {:>11}  {}"


def summary_row(ticker: str, split: dict) -> str:
    if not split["countries"]:
        return ROW.format(ticker, "-", "-", "-", "-", split["error"])
    shares = {k: v for k, v in split["countries"].items() if k != countries.CASH}
    top = max(shares, key=shares.get)
    total = sum(split["countries"].values())
    return ROW.format(ticker, f"{top} {shares[top]:.1f}%", len(shares), f"{total:.2f}",
                      split["as_of"] or "not stated", split["source"])


def main() -> None:
    print(ROW.format("Ticker", "Top country", "Countries", "Total %", "As of", "Source"))
    for ticker in countries.load_sources()["yf_ticker"]:
        print(summary_row(ticker.replace(".DE", ""), countries.country_split(ticker, force=True)), flush=True)


if __name__ == "__main__":
    main()
