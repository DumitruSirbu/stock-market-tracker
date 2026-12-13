"""Performance and risk numbers computed from daily prices."""
from __future__ import annotations

import numpy as np
import pandas as pd


def _window(s: pd.Series, years: float) -> pd.Series | None:
    s = s.dropna()
    if s.empty:
        return None
    start = s.index[-1] - pd.DateOffset(days=int(365.25 * years))
    if s.index[0] > start + pd.Timedelta(days=7):
        return None  # not enough history
    return s[s.index >= start]


def annual_return(s: pd.Series, years: float) -> float | None:
    w = _window(s, years)
    if w is None or len(w) < 2:
        return None
    total = w.iloc[-1] / w.iloc[0]
    return (total ** (1 / years) - 1) if years >= 1 else total - 1


def ytd(s: pd.Series) -> float | None:
    s = s.dropna()
    if s.empty:
        return None
    prev = s[s.index.year < s.index[-1].year]
    return None if prev.empty else s.iloc[-1] / prev.iloc[-1] - 1


def volatility(s: pd.Series, years: float = 3) -> float | None:
    w = _window(s, years)
    if w is None or len(w) < 60:
        return None
    return float(np.log(w).diff().std() * np.sqrt(252))


def drawdown_series(s: pd.Series) -> pd.Series:
    s = s.dropna()
    return s / s.cummax() - 1


def max_drawdown(s: pd.Series, years: float | None = None) -> float | None:
    w = s.dropna() if years is None else _window(s, years)
    if w is None or w.empty:
        return None
    return float(drawdown_series(w).min())


def calendar_years(s: pd.Series) -> pd.Series:
    """Return per calendar year (only complete years plus the current one)."""
    s = s.dropna()
    if s.empty:
        return pd.Series(dtype=float)
    ye = s.groupby(s.index.year).last()
    first_year = s.index[0].year
    r = ye.pct_change()
    if s.index[0] <= pd.Timestamp(first_year, 1, 10):
        r.loc[first_year] = ye.loc[first_year] / s.iloc[0] - 1
    return r.dropna()


def summary(prices: pd.DataFrame) -> pd.DataFrame:
    rows = {}
    for t in prices.columns:
        s = prices[t].dropna()
        if s.empty:
            continue
        cy = calendar_years(s)
        rows[t] = {
            "ret_ytd": ytd(s),
            "ret_1y": annual_return(s, 1),
            "ret_3y": annual_return(s, 3),
            "ret_5y": annual_return(s, 5),
            "ret_10y": annual_return(s, 10),
            "vol_3y": volatility(s, 3),
            "mdd_5y": max_drawdown(s, 5),
            "mdd_all": max_drawdown(s),
            "worst_year": cy.min() if len(cy) else None,
            "history_years": round((s.index[-1] - s.index[0]).days / 365.25, 1),
            "price_date": s.index[-1].date(),
        }
    return pd.DataFrame.from_dict(rows, orient="index")


def monthly_plan(s: pd.Series, monthly_eur: float, start: pd.Timestamp) -> pd.DataFrame:
    """Invest a fixed amount on the first trading day of each month. Ignores broker fees and taxes."""
    s = s.dropna()
    s = s[s.index >= start]
    if s.empty:
        return pd.DataFrame()
    buy_days = s.groupby([s.index.year, s.index.month]).head(1)
    units = (monthly_eur / buy_days).reindex(s.index).fillna(0).cumsum()
    invested = pd.Series(monthly_eur, index=buy_days.index).reindex(s.index).fillna(0).cumsum()
    return pd.DataFrame({"invested": invested, "value": units * s})
