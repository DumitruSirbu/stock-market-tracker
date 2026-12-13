"""Country split of each ETF, computed from the provider's own holdings file.

How it works, step by step (no AI involved, just arithmetic):
1. Download the full holdings file that the fund provider publishes (iShares CSV,
   Xtrackers Excel, ...). The download address for each ETF is in
   data/holdings_sources.csv.
2. Add up the weight of every holding per country.
3. Save the result in data/cache.sqlite, so it is downloaded at most once a week.

ETFs without a usable file (empty row in holdings_sources.csv, or a failed
download) show a link to justETF instead.
"""
from __future__ import annotations

import io
import re
from datetime import datetime, timedelta

import pandas as pd

from . import market
from .universe import DATA_DIR

SOURCES_CSV = DATA_DIR / "holdings_sources.csv"
MAX_AGE = timedelta(days=7)
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
CASH = "Cash and other"

# Providers write some countries differently; show one name per country.
COUNTRY_ALIASES = {
    "United States of America": "United States", "USA": "United States", "US": "United States",
    "Korea (South)": "South Korea", "Korea, Republic of": "South Korea", "Republic of Korea": "South Korea", "Korea": "South Korea",
    "Taiwan (Republic of China)": "Taiwan", "Taiwan, Province of China": "Taiwan",
    "Great Britain": "United Kingdom", "UK": "United Kingdom",
    "Hong Kong SAR": "Hong Kong", "China (Mainland)": "China",
    "Russian Federation": "Russia", "Turkiye": "Turkey", "Türkiye": "Turkey",
    "Czech Republic": "Czechia", "Netherlands (the)": "Netherlands",
}
NOT_A_COUNTRY = {"", "-", "nan", "none", "n/a", "cash", "cash and/or derivatives", "european union", "other", "others"}


def load_sources() -> pd.DataFrame:
    if not SOURCES_CSV.exists():
        return pd.DataFrame(columns=["yf_ticker", "provider", "parser", "url", "page"])
    return pd.read_csv(SOURCES_CSV, dtype=str).fillna("")


def _clean_country(name) -> str:
    n = str(name).strip()
    if n.lower() in NOT_A_COUNTRY:
        return CASH
    return COUNTRY_ALIASES.get(n, n)


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(",", "", regex=False).str.replace("%", "", regex=False).str.strip(),
                         errors="coerce")


def _find_header(rows: list[list[str]], must: list[str]) -> int:
    for i, r in enumerate(rows[:60]):
        cells = [str(c).strip().lower() for c in r]
        if all(any(m in c for c in cells) for m in must):
            return i
    raise ValueError(f"no header row with {must}")


def _col(df: pd.DataFrame, *names: str) -> str:
    low = {str(c).strip().lower(): c for c in df.columns}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    for n in names:
        for lc, c in low.items():
            if n.lower() in lc:
                return c
    raise ValueError(f"none of {names} in columns {list(df.columns)}")


def _date_in(text: str) -> str | None:
    """First date found in a bit of text, as YYYY-MM-DD."""
    for pat in (r"\d{4}-\d{2}-\d{2}", r"\d{2}/\d{2}/\d{4}", r"\d{2}\.\d{2}\.\d{4}",
                r"[A-Z][a-z]{2,8}\.? \d{1,2}, \d{4}", r"\d{1,2} [A-Z][a-z]{2,8} \d{4}", r"\d{1,2}-[A-Z][a-z]{2}-\d{4}"):
        m = re.search(pat, text)
        if m:
            d = pd.to_datetime(m.group(0).replace(".", "/") if "." in m.group(0) and "/" not in m.group(0) else m.group(0),
                               errors="coerce", dayfirst="/" in m.group(0) or "." in m.group(0))
            if pd.notna(d):
                return d.strftime("%Y-%m-%d")
    return None


# ---------------------------------------------------------------- parsers
# Each parser takes the downloaded bytes and returns (holdings table with
# "country" and "weight" columns, as-of date or None).

def parse_ishares_csv(raw: bytes):
    text = raw.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    rows = [l.split(",") for l in lines]
    h = _find_header(rows, ["weight (%)", "location"])
    df = pd.read_csv(io.StringIO("\n".join(lines[h:])), dtype=str, on_bad_lines="skip")
    asset = df[_col(df, "Asset Class")].fillna("") if any("asset class" in str(c).lower() for c in df.columns) else None
    out = pd.DataFrame({"country": df[_col(df, "Location")], "weight": _num(df[_col(df, "Weight (%)")])})
    if asset is not None:
        out.loc[~asset.str.lower().isin(["equity", "equities"]), "country"] = CASH
    return out.dropna(subset=["weight"]), _date_in("\n".join(lines[:h]))


def parse_xtrackers_xlsx(raw: bytes):
    sheet = pd.read_excel(io.BytesIO(raw), header=None, dtype=str).fillna("")
    rows = sheet.values.tolist()
    h = _find_header(rows, ["country", "weight"])
    df = sheet.iloc[h + 1:].copy()
    df.columns = [str(c).strip() for c in rows[h]]
    w = _num(df[_col(df, "Weighting", "Weight")])
    if w.dropna().sum() < 2:  # weights given as fractions (0.05 = 5%)
        w = w * 100
    out = pd.DataFrame({"country": df[_col(df, "Country")], "weight": w})
    if any("type of security" in c.lower() or "asset class" in c.lower() for c in df.columns):
        t = df[_col(df, "Type of Security", "Asset Class")].str.lower()
        out.loc[~t.str.contains("equity|share|stock", na=False) & (t != ""), "country"] = CASH
    head = " ".join(" ".join(map(str, r)) for r in rows[:h])
    return out.dropna(subset=["weight"]), _date_in(head)


def parse_ssga_xlsx(raw: bytes):
    sheet = pd.read_excel(io.BytesIO(raw), header=None, dtype=str).fillna("")
    rows = sheet.values.tolist()
    h = _find_header(rows, ["country", "weight"])
    df = sheet.iloc[h + 1:].copy()
    df.columns = [str(c).strip() for c in rows[h]]
    out = pd.DataFrame({"country": df[_col(df, "Trade Country Name", "Country of Risk", "Country")],
                        "weight": _num(df[_col(df, "Percent of Fund", "Weight")])})
    head = " ".join(" ".join(map(str, r)) for r in rows[:h])
    return out.dropna(subset=["weight"]), _date_in(head)


PARSERS = {
    "ishares_csv": parse_ishares_csv,
    "xtrackers_xlsx": parse_xtrackers_xlsx,
    "ssga_xlsx": parse_ssga_xlsx,
}


# ---------------------------------------------------------------- core
def by_country(holdings: pd.DataFrame) -> pd.Series:
    """Sum weights per country, as % of the fund, largest first."""
    h = holdings.copy()
    h["country"] = h["country"].map(_clean_country)
    s = h.groupby("country")["weight"].sum()
    s = s[s.abs() >= 0.005]
    total = s.sum()
    if total > 0 and abs(total - 100) > 0.5:  # rescale small rounding gaps so the split adds up to 100
        s = s / total * 100
    cash = s.pop(CASH) if CASH in s else None
    s = s.sort_values(ascending=False)
    if cash is not None and abs(cash) >= 0.05:
        s[CASH] = cash
    return s.round(2)


def _download(url: str) -> bytes:
    import requests
    r = requests.get(url, headers={"User-Agent": UA, "Accept": "*/*"}, timeout=60)
    r.raise_for_status()
    if not r.content or r.content[:15].lower().startswith((b"<!doctype html", b"<html")):
        raise ValueError("the provider returned a web page instead of a file")
    return r.content


def country_split(ticker: str, force: bool = False) -> dict:
    """{'countries': {name: %}, 'as_of', 'source', 'url', 'error'} for one ETF, cached for a week."""
    key = f"countries:{ticker}"
    with market._db() as con:
        cached, updated = market._get_meta(con, key)
    if cached is not None and not force and datetime.fromisoformat(updated) > datetime.now() - MAX_AGE:
        return cached | {"fetched": updated[:10]}

    src = load_sources()
    row = src[src["yf_ticker"] == ticker]
    result = {"countries": {}, "as_of": None, "source": None, "url": None, "page": None, "error": None}
    if market.DEMO:  # fake numbers, for testing the screens without internet
        return result | {"countries": {"United States": 64.0, "Japan": 5.5, "United Kingdom": 3.3, "China": 2.7,
                                       "Canada": 2.6, "France": 2.3, "Switzerland": 2.2, "Germany": 2.0, "Taiwan": 1.9,
                                       "India": 1.8, "Australia": 1.7, "South Korea": 1.1, "Netherlands": 1.0,
                                       "Spain": 0.8, "Sweden": 0.7, CASH: 0.4},
                         "as_of": "2026-12-12", "source": "Demo", "fetched": "today"}
    if row.empty or not row.iloc[0]["parser"]:
        result["error"] = "The provider publishes no holdings file we can read for this ETF."
        return result | {"fetched": None}
    r = row.iloc[0]
    result.update(source=r["provider"], url=r["url"], page=r.get("page") or None)
    try:
        holdings, as_of = PARSERS[r["parser"]](_download(r["url"]))
        split = by_country(holdings)
        if split.empty:
            raise ValueError("the file had no holdings with a country")
        result.update(countries=split.to_dict(), as_of=as_of)
    except Exception as e:
        result["error"] = f"Download or reading failed: {str(e)[:160]}"
        if cached is not None:  # keep showing the last good data
            return cached | {"fetched": updated[:10], "stale_error": result["error"]}
        return result | {"fetched": None}
    with market._db() as con:
        market._set_meta(con, key, result)
    return result | {"fetched": datetime.now().strftime("%Y-%m-%d")}


def top_n(countries: dict, n: int = 10) -> pd.Series:
    """Largest n countries plus one 'All other countries' bar."""
    s = pd.Series(countries, dtype=float)
    cash = s.pop(CASH) if CASH in s else None
    s = s.sort_values(ascending=False)
    if len(s) > n:
        s = pd.concat([s.iloc[:n], pd.Series({"All other countries": s.iloc[n:].sum()})])
    if cash is not None:
        s[CASH] = cash
    return s
