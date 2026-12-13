"""The curated list of ETFs plus your own broker-availability notes."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
UNIVERSE_CSV = DATA_DIR / "universe.csv"
BROKERS_CSV = DATA_DIR / "my_brokers.csv"

BROKER_CHOICES = ["Yes", "No", "Not checked"]


def justetf_url(isin: str) -> str:
    return f"https://www.justetf.com/en/etf-profile.html?isin={isin}"


def load_universe() -> pd.DataFrame:
    df = pd.read_csv(UNIVERSE_CSV, dtype=str).fillna("")
    df["ter_pct"] = pd.to_numeric(df["ter_pct"], errors="coerce")
    df["fund_size_eur_m"] = pd.to_numeric(df["fund_size_eur_m"], errors="coerce")
    df["inception"] = pd.to_datetime(df["inception"], errors="coerce")
    today = pd.Timestamp(date.today())
    df["age_years"] = ((today - df["inception"]).dt.days / 365.25).round(1)
    df["justetf_url"] = df["isin"].map(justetf_url)
    df = df[df["yf_ticker"] != ""].reset_index(drop=True)
    return df.merge(load_brokers(df), on="isin", how="left")


def load_brokers(universe: pd.DataFrame | None = None) -> pd.DataFrame:
    """Your notes on which broker offers each ETF.

    Interactive Brokers (EU entity) can generally trade any UCITS ETF listed on
    Xetra that has an EU KID, so it starts as "Yes (likely)". XTB's list varies
    by country, so it starts as "Not checked" until you look it up in the app.
    """
    if BROKERS_CSV.exists():
        b = pd.read_csv(BROKERS_CSV, dtype=str).fillna("Not checked")
    else:
        b = pd.DataFrame(columns=["isin", "ibkr", "xtb"])
    if universe is not None:
        missing = universe.loc[~universe["isin"].isin(b["isin"]), ["isin"]].copy()
        missing["ibkr"] = "Yes"
        missing["xtb"] = "Not checked"
        b = pd.concat([b, missing], ignore_index=True)
    return b[["isin", "ibkr", "xtb"]]


def save_brokers(b: pd.DataFrame) -> None:
    b[["isin", "ibkr", "xtb"]].to_csv(BROKERS_CSV, index=False)
