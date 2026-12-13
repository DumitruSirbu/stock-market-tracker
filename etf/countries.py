"""Country split of each ETF, computed from the provider's own holdings file.

How it works, step by step (no AI involved, just arithmetic):
1. Download the full list of holdings that the fund provider publishes. Each
   provider does this differently (iShares CSV, Vanguard JSON, Xtrackers Excel,
   ...), so there is one small "fetch" function per provider. Which one to use,
   and the address to download from, is in data/holdings_sources.csv.
2. Read the file with the matching "parse" function: one row per holding, with
   its country and its weight in % of the fund. Cash, currency forwards and
   futures go to "Cash and other".
3. Add up the weights per country.
4. Save the result in data/cache.sqlite, so it is downloaded at most once a week.

ETFs without a usable file (empty parser in holdings_sources.csv, or a failed
download) show a link to justETF instead.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta
from typing import Callable, NamedTuple, Optional

import pandas as pd
import pycountry
import requests

from . import market
from .universe import DATA_DIR, UNIVERSE_CSV

SOURCES_CSV = DATA_DIR / "holdings_sources.csv"
MAX_AGE = timedelta(days=7)
TIMEOUT_SECONDS = 60
BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept": "*/*",
}
CASH = "Cash and other"
SMALLEST_WEIGHT_SHOWN = 0.005

# Providers write some countries differently; show one name per country.
COUNTRY_ALIASES = {
    "United States of America": "United States", "USA": "United States", "US": "United States",
    "Korea (South)": "South Korea", "Korea, Republic of": "South Korea", "Republic of Korea": "South Korea",
    "Korea": "South Korea",
    "Taiwan (Republic of China)": "Taiwan", "Taiwan, Province of China": "Taiwan", "Taiwan Region": "Taiwan",
    "Great Britain": "United Kingdom", "UK": "United Kingdom",
    "Hong Kong SAR": "Hong Kong", "China (Mainland)": "China",
    "Russian Federation": "Russia", "Turkiye": "Turkey", "Türkiye": "Turkey",
    "Czech Republic": "Czechia", "Netherlands (the)": "Netherlands", "Netherlands, Kingdom of the": "Netherlands",
    "Viet Nam": "Vietnam",
}
NOT_A_COUNTRY = {"", "-", "nan", "none", "n/a", "cash", "cash and/or derivatives", "european union", "other", "others"}


class Holdings(NamedTuple):
    """What every parser returns: rows with "country" and "weight" (in %), the as-of date, and optionally
    a sentence on how the countries were worked out (shown under the chart instead of the default)."""
    table: pd.DataFrame
    as_of: Optional[str]
    method: Optional[str] = None


def load_sources() -> pd.DataFrame:
    """data/holdings_sources.csv with the ISIN of each ETF added from data/universe.csv."""
    columns = ["yf_ticker", "provider", "parser", "fund_id", "url", "page"]
    if not SOURCES_CSV.exists():
        return pd.DataFrame(columns=columns + ["isin"])
    sources = pd.read_csv(SOURCES_CSV, dtype=str).fillna("")
    isins = pd.read_csv(UNIVERSE_CSV, dtype=str, usecols=["yf_ticker", "isin"])
    return sources.merge(isins, on="yf_ticker", how="left").fillna("")


# ---------------------------------------------------------------- downloading
def _get(url: str) -> bytes:
    response = requests.get(url, headers=BROWSER_HEADERS, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    if not response.content or response.content[:15].lower().startswith((b"<!doctype html", b"<html")):
        raise ValueError("the provider returned a web page instead of a file")
    return response.content


def _post_json(url: str, body: dict) -> dict:
    response = requests.post(url, json=body, headers=BROWSER_HEADERS, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.json()


def fetch_from_url(source) -> bytes:
    """Xtrackers, SPDR and VanEck: the file sits at a fixed address."""
    return _get(source["url"])


# iShares: the download address needs the fund's "portfolio ID". It is saved in
# holdings_sources.csv; if the url cell is empty it is looked up by ISIN.
ISHARES_SEARCH_URL = "https://www.ishares.com/varnish-api/core-search/search/products"
ISHARES_FILE_URL = (
    "https://www.ishares.com/varnish-api/uk-retail01-product-data/product-data/api/v1/get-fund-document"
    "?appType=PRODUCT_PAGE&appSubType=ISHARES&targetSite={site}&locale={locale}"
    "&portfolioId={portfolio_id}&userType=individual&asOfDate=&component=holdings"
)
# German-domiciled funds (ISIN starting with DE) are only on the German iShares site.
ISHARES_SITES = {
    "uk": {"site": "ishares-uk", "search_locale": "en-gb", "file_locale": "en_GB"},
    "de": {"site": "de-ishares-v2", "search_locale": "de-de", "file_locale": "en_DE"},
}


def fetch_ishares(source) -> bytes:
    return _get(source["url"] or ishares_file_url(source["yf_ticker"], source["isin"]))


def ishares_file_url(yf_ticker: str, isin: str) -> str:
    site = ISHARES_SITES["de" if isin.startswith("DE") else "uk"]
    params = {"query": isin, "start": 0, "rows": 5, "site": site["site"],
              "locale": site["search_locale"], "userType": "individual"}
    response = requests.get(ISHARES_SEARCH_URL, params=params, headers=BROWSER_HEADERS, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    results = response.json().get("results") or []
    ticker = yf_ticker.split(".")[0]
    # The search is by ISIN, so one result is the fund. With several, keep the one listing our ticker
    # (iShares does not list every exchange ticker, e.g. 2B78 is missing).
    match = results if len(results) == 1 else [r for r in results if ticker in (r.get("fundTicker") or [])]
    if not match:
        raise ValueError(f"iShares search found {len(results)} funds for ISIN {isin}, none with ticker {ticker}")
    return ISHARES_FILE_URL.format(site=site["site"], locale=site["file_locale"],
                                   portfolio_id=match[0]["portfolioId"])


# Vanguard: the website's GraphQL API gives Vanguard's own country breakdown of the fund, and the full
# holdings (at most 1500 per page), which are only used if the breakdown is missing.
VANGUARD_PAGE_SIZE = 1500
VANGUARD_MAX_PAGES = 20
VANGUARD_QUERY = """
query($portIds: [String!]!, $lastItemKey: String) {
  borHoldings(portIds: $portIds) {
    holdings(limit: %d, lastItemKey: $lastItemKey) {
      totalHoldings lastItemKey
      items { bloombergIsoCountry marketValuePercentage securityType effectiveDate }
    }
  }
}""" % VANGUARD_PAGE_SIZE


VANGUARD_ALLOCATION_QUERY = """
query($portIds: [String!]!) {
  funds(portIds: $portIds) { marketAllocation { date countryName fundMktPercent regionName } }
}"""


def fetch_vanguard(source) -> bytes:
    """Country breakdown and all holdings of one fund (source fund_id = Vanguard port ID), as JSON."""
    answer = _vanguard_query(source["url"], VANGUARD_ALLOCATION_QUERY, {"portIds": [source["fund_id"]]})
    allocation = answer["funds"][0]["marketAllocation"] if answer.get("funds") else []
    return json.dumps({"allocation": allocation or [], "holdings": _vanguard_holdings(source)}).encode()


def _vanguard_holdings(source) -> list:
    items, last_key = [], None
    for _ in range(VANGUARD_MAX_PAGES):
        page = _vanguard_page(source["url"], source["fund_id"], last_key)
        items += page["items"]
        last_key = page["lastItemKey"]
        if not last_key or len(items) >= page["totalHoldings"]:
            return items
    raise ValueError(f"Vanguard returned more than {VANGUARD_MAX_PAGES} pages of holdings")


def _vanguard_page(url: str, port_id: str, last_key: Optional[str]) -> dict:
    funds = _vanguard_query(url, VANGUARD_QUERY, {"portIds": [port_id], "lastItemKey": last_key})["borHoldings"]
    return (funds[0] if isinstance(funds, list) else funds)["holdings"]


def _vanguard_query(url: str, query: str, variables: dict) -> dict:
    answer = _post_json(url, {"query": query, "variables": variables})
    if answer.get("errors"):
        raise ValueError(f"Vanguard API error: {answer['errors'][0].get('message')}")
    return answer["data"]


# Amundi: holdings come from the website's product API (source fund_id = ISIN).
AMUNDI_CONTEXT = {"countryOfRegistration": "DEU", "lang": "en", "userProfile": "RETAIL", "bcp47Code": "en-DE",
                  "languageCode": "en", "languageName": "English"}
AMUNDI_FIELDS = ["date", "type", "isin", "name", "weight", "countryOfRisk"]


def fetch_amundi(source) -> bytes:
    body = {"context": AMUNDI_CONTEXT, "productIds": [source["fund_id"]], "productType": "PRODUCT",
            "composition": {"compositionFields": AMUNDI_FIELDS}}
    return json.dumps(_post_json(source["url"], body)).encode()


# ---------------------------------------------------------------- reading the files
def parse_ishares_csv(raw: bytes) -> Holdings:
    """Weight = market value / total market value. The file's own "Weight (%)" column is rounded to
    2 decimals, which loses up to 1.6% in funds with thousands of tiny holdings."""
    lines = raw.decode("utf-8-sig", errors="replace").splitlines()
    rows = list(csv.reader(lines))
    header = _header_row(rows, {"Location", "Market Value", "Asset Class"})
    df = pd.read_csv(io.StringIO("\n".join(lines[header:])), dtype=str)
    market_value = _number(df["Market Value"])
    table = pd.DataFrame({"country": df["Location"], "weight": market_value / market_value.sum() * 100})
    table.loc[df["Asset Class"].str.strip() != "Equity", "country"] = CASH
    return Holdings(table.dropna(subset=["weight"]), _date_from(rows[0][1] if len(rows[0]) > 1 else ""))


XTRACKERS_EQUITY_TYPES = {"Equities", "Depository Receipts"}


def parse_xtrackers_xlsx(raw: bytes) -> Holdings:
    """Weights are fractions (0.05 = 5%). The file states no holdings date."""
    df = _excel_table(raw, {"Country", "Weighting", "Type of Security"})
    table = pd.DataFrame({"country": df["Country"], "weight": _number(df["Weighting"]) * 100})
    table.loc[~df["Type of Security"].str.strip().isin(XTRACKERS_EQUITY_TYPES), "country"] = CASH
    return Holdings(table.dropna(subset=["weight"]), None)


SPDR_COUNTRY_NOTE = "Country is where the stock trades, not where the company is based."


def parse_spdr_xlsx(raw: bytes) -> Holdings:
    sheet = _excel_sheet(raw)
    df = _excel_table(raw, {"Trade Country Name", "Percent of Fund"})
    table = pd.DataFrame({"country": df["Trade Country Name"], "weight": _number(df["Percent of Fund"])})
    as_of_row = [r for r in sheet if str(r[0]).strip().lower().startswith("holdings as of")]
    return Holdings(table.dropna(subset=["weight"]), _date_from(as_of_row[0][1]) if as_of_row else None)


VANGUARD_BREAKDOWN_METHOD = "Vanguard's own country breakdown of the fund (published monthly), as of {date}."
VANGUARD_HOLDINGS_METHOD = (
    "Vanguard's country breakdown was missing, so the weights of all holdings were added up per country. "
    "Here country is where the stock is listed, not where the company is based: for example, Chinese "
    "companies listed in Hong Kong count as Hong Kong. Vanguard publishes holdings once a month.")
ALLOWED_GAP_FROM_100 = 1.0


def parse_vanguard_json(raw: bytes) -> Holdings:
    """Vanguard's own country breakdown if it is usable, otherwise the holdings added up per country."""
    data = json.loads(raw)
    breakdown = vanguard_country_breakdown(data["allocation"])
    if breakdown is not None:
        as_of = _date_from(breakdown.attrs["date"])
        return Holdings(breakdown, as_of, VANGUARD_BREAKDOWN_METHOD.format(date=as_of))
    holdings = _vanguard_holdings_by_country(data["holdings"])
    return holdings._replace(method=VANGUARD_HOLDINGS_METHOD)


def vanguard_country_breakdown(allocation: list) -> Optional[pd.DataFrame]:
    """Pick the fund's country table out of Vanguard's "marketAllocation" answer, or None if there is none.

    The answer is several tables one after another (a country appearing again means a new table starts).
    One of them also has region subtotal rows (rows without a country name), which would count everything
    twice. We use the first table that has no subtotal rows and adds up to about 100%.
    """
    for rows in _split_into_tables(allocation):
        if any(not row["countryName"] for row in rows):
            continue
        table = pd.DataFrame({"country": [row["countryName"] for row in rows],
                              "weight": [row["fundMktPercent"] or 0.0 for row in rows]})
        if abs(table["weight"].sum() - 100) <= ALLOWED_GAP_FROM_100:
            table.attrs["date"] = max(row["date"] for row in rows)
            return table
    return None


def _split_into_tables(allocation: list) -> list:
    tables, seen = [[]], set()
    for row in allocation:
        key = row["countryName"] or f"subtotal {row['regionName']}"
        if key in seen:
            tables.append([])
            seen = set()
        seen.add(key)
        tables[-1].append(row)
    return [rows for rows in tables if rows]


def _vanguard_holdings_by_country(items: list) -> Holdings:
    """Country is an ISO code ("US"); only rows whose security type starts with "EQ." are shares."""
    items = pd.DataFrame(items)
    is_share = items["securityType"].fillna("").str.startswith("EQ.")
    countries = items["bloombergIsoCountry"].fillna("").map(country_name_from_code).where(is_share, CASH)
    table = pd.DataFrame({"country": countries, "weight": pd.to_numeric(items["marketValuePercentage"])})
    return Holdings(table.dropna(subset=["weight"]), _date_from(items["effectiveDate"].dropna().max()))


AMUNDI_EQUITY_TYPES = {"EQUITY_ORDINARY", "PREFERENCE_SHARES", "DEPOSITORY_RECEIPT"}


def parse_amundi_json(raw: bytes) -> Holdings:
    """Country of risk; weights are fractions (0.05 = 5%)."""
    rows = json.loads(raw)["products"][0]["composition"]["compositionData"]
    items = pd.DataFrame([r["compositionCharacteristics"] for r in rows])
    countries = items["countryOfRisk"].where(items["type"].isin(AMUNDI_EQUITY_TYPES), CASH)
    table = pd.DataFrame({"country": countries, "weight": pd.to_numeric(items["weight"]) * 100})
    return Holdings(table.dropna(subset=["weight"]), _date_from(items["date"].dropna().max()))


def parse_vaneck_json(raw: bytes) -> Holdings:
    data = json.loads(raw)
    items = pd.DataFrame(data["Holdings"])
    countries = items["Country"].where(items["AssetClass"] == "Stock", CASH)
    table = pd.DataFrame({"country": countries, "weight": _number(items["Weight"])})
    return Holdings(table.dropna(subset=["weight"]), _date_from(data.get("AsOfDate") or ""))


class Provider(NamedTuple):
    fetch: Callable[[pd.Series], bytes]
    parse: Callable[[bytes], Holdings]
    note: Optional[str] = None


# The "parser" column of holdings_sources.csv picks one of these.
PROVIDERS = {
    "ishares_csv": Provider(fetch_ishares, parse_ishares_csv),
    "vanguard_json": Provider(fetch_vanguard, parse_vanguard_json),
    "xtrackers_xlsx": Provider(fetch_from_url, parse_xtrackers_xlsx),
    "spdr_xlsx": Provider(fetch_from_url, parse_spdr_xlsx, SPDR_COUNTRY_NOTE),
    "amundi_json": Provider(fetch_amundi, parse_amundi_json),
    "vaneck_json": Provider(fetch_from_url, parse_vaneck_json),
}
# These use a web API (POST request), so their "url" is not a link a person can open.
API_PARSERS = {"vanguard_json", "amundi_json"}


# ---------------------------------------------------------------- small helpers for the parsers
def country_name_from_code(code: str) -> str:
    """"US" -> "United States". Unknown codes are kept as they are, so they stand out."""
    country = pycountry.countries.get(alpha_2=code) if code else None
    if country is None:
        return code
    return getattr(country, "common_name", country.name)


def _clean_country(name) -> str:
    text = str(name).strip()
    if text.lower() in NOT_A_COUNTRY:
        return CASH
    return COUNTRY_ALIASES.get(text, text)


def _number(column: pd.Series) -> pd.Series:
    text = column.astype(str).str.replace(",", "", regex=False).str.replace("%", "", regex=False).str.strip()
    return pd.to_numeric(text, errors="coerce")


def _header_row(rows: list, required: set) -> int:
    """Index of the first row whose cells include all the required column names."""
    for index, row in enumerate(rows[:60]):
        if required <= {str(cell).strip() for cell in row}:
            return index
    raise ValueError(f"no header row with the columns {sorted(required)}")


def _excel_sheet(raw: bytes) -> list:
    return pd.read_excel(io.BytesIO(raw), header=None, dtype=str).fillna("").values.tolist()


def _excel_table(raw: bytes, required: set) -> pd.DataFrame:
    rows = _excel_sheet(raw)
    header = _header_row(rows, required)
    return pd.DataFrame(rows[header + 1:], columns=[str(c).strip() for c in rows[header]])


def _date_from(text: str) -> Optional[str]:
    """"10/Dec/2026", "10-Dec-2026" or "2026-12-10T00:00:00" -> "2026-12-10"."""
    text = str(text).strip()
    is_iso = text[:4].isdigit()
    date = pd.to_datetime(text[:10] if is_iso else text, errors="coerce", dayfirst=not is_iso)
    return None if pd.isna(date) else date.strftime("%Y-%m-%d")


# ---------------------------------------------------------------- core
def by_country(holdings: pd.DataFrame) -> pd.Series:
    """Sum weights per country, as % of the fund, largest first, "Cash and other" last."""
    table = holdings.assign(country=holdings["country"].map(_clean_country))
    split = table.groupby("country")["weight"].sum()
    split = split[split.abs() >= SMALLEST_WEIGHT_SHOWN]
    cash = split.pop(CASH) if CASH in split else None
    split = split.sort_values(ascending=False)
    if cash is not None:
        split[CASH] = cash
    return split.round(2)


def country_split(ticker: str, force: bool = False) -> dict:
    """{'countries': {name: %}, 'as_of', 'source', 'url', 'page', 'note', 'error', 'fetched'} for one ETF.

    Saved for a week. If a refresh fails, the last good result is returned with 'stale_error' set.
    """
    key = f"countries:{ticker}"
    with market._db() as con:
        cached, updated = market._get_meta(con, key)
    if cached is not None and not force and datetime.fromisoformat(updated) > datetime.now() - MAX_AGE:
        return cached | {"fetched": updated[:10]}
    if market.DEMO:
        return _demo_split()

    result = _download_split(ticker)
    if result["error"]:
        if cached is not None:  # keep showing the last good data
            return cached | {"fetched": updated[:10], "stale_error": result["error"]}
        return result | {"fetched": None}
    with market._db() as con:
        market._set_meta(con, key, result)
    return result | {"fetched": datetime.now().strftime("%Y-%m-%d")}


def _download_split(ticker: str) -> dict:
    result = {"countries": {}, "as_of": None, "source": None, "url": None, "page": None, "note": None,
              "method": None, "error": None}
    sources = load_sources()
    match = sources[sources["yf_ticker"] == ticker]
    if match.empty or not match.iloc[0]["parser"]:
        result["error"] = "The provider publishes no holdings file we can read for this ETF."
        return result
    source = match.iloc[0]
    if source["parser"] not in PROVIDERS:
        result["error"] = f"Unknown parser '{source['parser']}' in holdings_sources.csv."
        return result
    provider = PROVIDERS[source["parser"]]
    result.update(source=source["provider"], page=source["page"] or None, note=provider.note,
                  url=None if source["parser"] in API_PARSERS else source["url"] or None)
    try:
        holdings = provider.parse(provider.fetch(source))
        split = by_country(holdings.table)
        if split.empty:
            raise ValueError("the file had no holdings with a country")
        result.update(countries=split.to_dict(), as_of=holdings.as_of, method=holdings.method)
    except Exception as error:  # any download or format problem: show the reason instead of crashing
        result["error"] = f"Download or reading failed: {str(error)[:160]}"
    return result


def _demo_split() -> dict:
    """Fake numbers, for testing the screens without internet."""
    countries = {"United States": 64.0, "Japan": 5.5, "United Kingdom": 3.3, "China": 2.7, "Canada": 2.6,
                 "France": 2.3, "Switzerland": 2.2, "Germany": 2.0, "Taiwan": 1.9, "India": 1.8, "Australia": 1.7,
                 "South Korea": 1.1, "Netherlands": 1.0, "Spain": 0.8, "Sweden": 0.7, CASH: 0.4}
    return {"countries": countries, "as_of": "2026-12-12", "source": "Demo", "url": None, "page": None,
            "note": None, "method": None, "error": None, "fetched": "today"}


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
