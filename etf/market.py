"""Prices and composition from Yahoo Finance (via yfinance), cached locally.

Yahoo data is for personal use only. Everything is stored in data/cache.sqlite
so the dashboard keeps working (with the last saved data) if Yahoo is down.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from .universe import DATA_DIR

DB = DATA_DIR / "cache.sqlite"
DEMO = os.environ.get("ETF_DEMO") == "1"  # fake data, for testing without internet


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(DB)
    con.execute("create table if not exists prices (ticker text, date text, close real, primary key (ticker, date))")
    con.execute("create table if not exists meta (key text primary key, value text, updated text)")
    return con


def _set_meta(con, key, value):
    con.execute("insert or replace into meta values (?,?,?)", (key, json.dumps(value), datetime.now().isoformat(timespec="seconds")))


def _get_meta(con, key):
    row = con.execute("select value, updated from meta where key=?", (key,)).fetchone()
    return (json.loads(row[0]), row[1]) if row else (None, None)


def last_update() -> str | None:
    with _db() as con:
        return _get_meta(con, "prices_updated")[1]


def _demo_prices(tickers: list[str]) -> pd.DataFrame:
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=252 * 12)
    out = {}
    for t in tickers:
        rng = np.random.default_rng(abs(hash(t)) % 2**32)
        start = rng.integers(0, 252 * 6)
        r = rng.normal(0.0003, 0.011, len(idx))
        s = pd.Series(100 * np.exp(np.cumsum(r)), index=idx)
        s.iloc[:start] = np.nan
        out[t] = s
    return pd.DataFrame(out)


def refresh_prices(tickers: list[str], force: bool = False) -> list[str]:
    """Download daily closes (dividend-adjusted) and store them. Returns tickers that failed."""
    with _db() as con:
        _, updated = _get_meta(con, "prices_updated")
        if not force and updated and datetime.fromisoformat(updated) > datetime.now() - timedelta(hours=12):
            return []
        if DEMO:
            wide = _demo_prices(tickers)
        else:
            import yfinance as yf
            raw = yf.download(tickers, period="max", interval="1d", auto_adjust=True,
                              progress=False, group_by="column", threads=True)
            wide = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]].rename(columns={"Close": tickers[0]})
        failed = []
        for t in tickers:
            s = wide[t].dropna() if t in wide else pd.Series(dtype=float)
            if s.empty:
                failed.append(t)
                continue
            con.executemany("insert or replace into prices values (?,?,?)",
                            [(t, d.strftime("%Y-%m-%d"), float(v)) for d, v in s.items()])
        _set_meta(con, "prices_updated", failed)
        return failed


def load_prices(tickers: list[str]) -> pd.DataFrame:
    """Wide table: one column per ticker, daily closes in EUR (Xetra listings)."""
    with _db() as con:
        q = f"select ticker, date, close from prices where ticker in ({','.join('?' * len(tickers))})"
        long = pd.read_sql_query(q, con, params=tickers, parse_dates=["date"])
    if long.empty:
        return pd.DataFrame()
    return long.pivot(index="date", columns="ticker", values="close").sort_index()


def composition(ticker: str, force: bool = False) -> dict:
    """Top holdings and sector weights as Yahoo reports them (often missing for UCITS ETFs)."""
    key = f"comp:{ticker}"
    with _db() as con:
        cached, updated = _get_meta(con, key)
        if cached is not None and not force and datetime.fromisoformat(updated) > datetime.now() - timedelta(days=7):
            return cached | {"as_of": updated[:10]}
        result = {"holdings": [], "sectors": {}, "error": None}
        if DEMO:
            result["holdings"] = [{"name": f"Company {i}", "weight": round(5 / i, 2)} for i in range(1, 11)]
            result["sectors"] = {"Technology": 25.0, "Financials": 15.0, "Health care": 11.0, "Industrials": 10.0, "Other": 39.0}
        else:
            try:
                import yfinance as yf
                fd = yf.Ticker(ticker).funds_data
                th = fd.top_holdings
                if th is not None and not th.empty:
                    name_col = "Name" if "Name" in th.columns else th.columns[0]
                    w_col = [c for c in th.columns if "Percent" in c or "weight" in c.lower()]
                    w_col = w_col[0] if w_col else th.columns[-1]
                    result["holdings"] = [{"name": str(r[name_col]), "weight": round(float(r[w_col]) * 100, 2)} for _, r in th.iterrows()]
                sw = fd.sector_weightings or {}
                result["sectors"] = {k.replace("_", " ").title(): round(float(v) * 100, 1) for k, v in sw.items() if v}
            except Exception as e:  # Yahoo often has no fund data for European listings
                result["error"] = str(e)[:200]
        if result["error"] is None:
            _set_meta(con, key, result)
        return result | {"as_of": datetime.now().strftime("%Y-%m-%d")}
