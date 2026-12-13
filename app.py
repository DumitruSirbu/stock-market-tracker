"""ETF dashboard: a personal, learning-oriented view of EUR UCITS ETFs.

Run with:  streamlit run app.py
"""
from __future__ import annotations

import inspect

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from etf import countries, market, metrics
from etf.learn import CONCEPTS, GLOSSARY
from etf.universe import BROKER_CHOICES, load_brokers, load_universe, save_brokers

st.set_page_config(page_title="ETF dashboard", layout="wide")

# Streamlit 1.50 (the newest that runs on macOS's built-in Python 3.9) has no width= for charts
# and shows a yellow warning box if it gets one; newer versions prefer width= over use_container_width.
CHART_HAS_WIDTH = "width" in inspect.signature(st.plotly_chart).parameters


def show_chart(fig) -> None:
    """Draw a Plotly chart at full width, on old and new Streamlit versions."""
    if CHART_HAS_WIDTH:
        st.plotly_chart(fig, width="stretch")
    else:
        st.plotly_chart(fig, use_container_width=True)


def tip(term: str) -> str:
    what, why = GLOSSARY[term]
    return f"{what}\n\nWhy it matters: {why}"


def pct(x, digits=1):
    return None if x is None or pd.isna(x) else round(x * 100, digits)


# ---------------------------------------------------------------- data
@st.cache_data(ttl=3600, show_spinner=False)
def get_data():
    uni = load_universe()
    failed = market.refresh_prices(uni["yf_ticker"].tolist())
    prices = market.load_prices(uni["yf_ticker"].tolist())
    summ = metrics.summary(prices) if not prices.empty else pd.DataFrame()
    df = uni.merge(summ, left_on="yf_ticker", right_index=True, how="left")
    df["diversified"] = df["category"].eq("Global") | (df["category"].eq("Region") & df["sector"].eq("All"))
    df["checklist"] = (
        df["diversified"].astype(int)
        + (df["ter_pct"] <= 0.25).astype(int)
        + (df["fund_size_eur_m"] >= 500).astype(int)
        + (df["age_years"] >= 5).astype(int)
    )
    return df, prices, failed


with st.spinner("Loading prices (first run downloads full history, about a minute)..."):
    df, prices, failed = get_data()

# ---------------------------------------------------------------- sidebar
st.sidebar.title("ETF dashboard")
page = st.sidebar.radio("Page", ["Explore", "Fund details", "Compare", "Monthly investing", "My brokers", "Learn"])

st.sidebar.divider()
st.sidebar.caption("Can I buy it?")
broker_filter = st.sidebar.selectbox(
    "Show ETFs available at",
    ["Any broker", "Interactive Brokers", "XTB", "Both"],
    help="Set availability on the 'My brokers' page. XTB starts as 'Not checked'.",
)
hide_unbuyable = st.sidebar.checkbox("Hide ETFs marked 'No'", value=True)

upd = market.last_update()
st.sidebar.divider()
st.sidebar.caption(f"Prices updated: {upd or 'never'} · Source: Yahoo Finance (personal use)")
if failed:
    st.sidebar.warning(f"No prices for: {', '.join(failed)}")
if st.sidebar.button("Refresh prices now"):
    market.refresh_prices(df["yf_ticker"].tolist(), force=True)
    st.cache_data.clear()
    st.rerun()


def apply_broker_filter(d: pd.DataFrame) -> pd.DataFrame:
    ok = {"Interactive Brokers": d["ibkr"] == "Yes", "XTB": d["xtb"] == "Yes",
          "Both": (d["ibkr"] == "Yes") & (d["xtb"] == "Yes")}
    if broker_filter in ok:
        d = d[ok[broker_filter]]
    if hide_unbuyable:
        d = d[~((d["ibkr"] == "No") & (d["xtb"] == "No"))]
    return d



def country_note(cs: dict, r) -> str:
    """One line saying where the numbers come from, or why there are none."""
    if cs["countries"]:
        method = cs.get("method") or "Weights of all holdings added up per country."
        note = (f"Source: {source_link(cs)}, holdings as of {cs.get('as_of') or 'date not stated in the file'}, "
                f"downloaded {cs.get('fetched') or 'today'}. {method}")
        if cs.get("note"):
            note += f" {cs['note']}"
        if cs.get("stale_error"):
            note += f" The latest refresh failed, so this is the last saved copy ({cs['stale_error']})."
        return note
    return f"{cs.get('error') or 'No country data.'} See the countries on the [justETF profile]({r['justetf_url']})."


def source_link(cs: dict) -> str:
    """Link to the downloaded file, or to the fund page when the data came from a web API."""
    provider = cs.get("source") or "provider"
    if cs.get("url"):
        return f"[{provider} holdings file]({cs['url']})"
    if cs.get("page"):
        return f"{provider} data ([fund page]({cs['page']}))"
    return provider


def show_country_split(cs: dict, r) -> None:
    if not cs["countries"]:
        st.info(country_note(cs, r))
        return
    allc = pd.Series(cs["countries"], dtype=float)
    top = countries.top_n(cs["countries"], 10)
    left, right = st.columns([3, 2])
    with left:
        colors = ["#95a5a6" if k in ("All other countries", countries.CASH) else "#2e86c1" for k in top.index]
        fig = go.Figure(go.Bar(x=top.values[::-1], y=top.index[::-1], orientation="h", marker_color=colors[::-1],
                               text=[f"{v:.1f}%" for v in top.values[::-1]], textposition="outside"))
        fig.update_layout(height=40 + 30 * len(top), margin=dict(t=10, b=10, r=40), xaxis_title="% of fund")
        show_chart(fig)
    with right:
        n = len(allc.drop(countries.CASH, errors="ignore"))
        biggest = allc.drop(countries.CASH, errors="ignore")
        st.metric("Largest country", f"{biggest.index[0]} {biggest.iloc[0]:.1f}%" if n else "n/a")
        st.metric("Number of countries", n)
        with st.expander("All countries (table)"):
            st.dataframe(pd.DataFrame({"Country": allc.index, "% of fund": allc.values.round(2)}),
                         hide_index=True, width="stretch")
    st.caption(country_note(cs, r))

label = dict(zip(df["yf_ticker"], df["yf_ticker"].str.replace(".DE", "", regex=False) + " · " + df["name"]))

# ---------------------------------------------------------------- pages
if page == "Explore":
    st.title("Explore ETFs")
    st.info(
        "Sorted by the beginner checklist and cost, not by past returns. "
        "Past returns are shown, but they do not predict the future. Hover column headers for explanations.",
    )
    c1, c2, c3, c4 = st.columns(4)
    cats = c1.multiselect("Type", ["Global", "Region", "Sector", "Theme"], default=["Global", "Region", "Sector", "Theme"])
    regions = c2.multiselect("Region", sorted(df["region"].unique()))
    sectors = c3.multiselect("Sector / theme", sorted(df["sector"].unique()))
    dist = c4.multiselect("Acc / Dist", ["Acc", "Dist"], default=["Acc", "Dist"], help=tip("Acc / Dist"))
    c5, c6 = st.columns(2)
    max_ter = c5.slider("Max TER %", 0.0, 0.7, 0.7, 0.01, help=tip("TER"))
    min_size = c6.select_slider("Min fund size (€m)", [0, 100, 500, 1000, 5000, 10000], value=0, help=tip("Fund size"))

    d = df[df["category"].isin(cats) & df["distribution"].isin(dist) & (df["ter_pct"] <= max_ter) & (df["fund_size_eur_m"].fillna(0) >= min_size)]
    if regions:
        d = d[d["region"].isin(regions)]
    if sectors:
        d = d[d["sector"].isin(sectors)]
    d = apply_broker_filter(d).sort_values(["checklist", "ter_pct", "fund_size_eur_m"], ascending=[False, True, False])

    table = pd.DataFrame({
        "Ticker": d["yf_ticker"].str.replace(".DE", "", regex=False),
        "Name": d["name"],
        "Type": d["category"],
        "Region": d["region"],
        "Sector": d["sector"],
        "Checklist": d["checklist"].astype(str) + "/4",
        "TER %": d["ter_pct"],
        "Size €m": d["fund_size_eur_m"],
        "Acc/Dist": d["distribution"],
        "Age (y)": d["age_years"],
        "Volatility 3y %": d["vol_3y"].map(pct),
        "Max drawdown 5y %": d["mdd_5y"].map(pct),
        "Return 1y %": d["ret_1y"].map(pct),
        "Return 5y %/yr": d["ret_5y"].map(pct),
        "IBKR": d["ibkr"],
        "XTB": d["xtb"],
        "Details": d["justetf_url"],
    })
    st.dataframe(
        table, hide_index=True, width="stretch", height=min(38 * (len(table) + 1), 900),
        column_config={
            "Checklist": st.column_config.TextColumn(help=tip("Beginner checklist")),
            "TER %": st.column_config.NumberColumn(format="%.2f", help=tip("TER")),
            "Size €m": st.column_config.NumberColumn(format="%d", help=tip("Fund size")),
            "Acc/Dist": st.column_config.TextColumn(help=tip("Acc / Dist")),
            "Volatility 3y %": st.column_config.NumberColumn(help=tip("Volatility")),
            "Max drawdown 5y %": st.column_config.NumberColumn(help=tip("Max drawdown")),
            "Return 1y %": st.column_config.NumberColumn(help=tip("Return")),
            "Return 5y %/yr": st.column_config.NumberColumn(help=tip("Return")),
            "Details": st.column_config.LinkColumn(display_text="justETF", help="Full holdings, countries, sectors, tracking difference"),
        },
    )
    st.caption(f"{len(table)} of {len(df)} ETFs. Fund facts (TER, size) from justETF, checked Dec 2026: confirm on the issuer page before buying.")

    st.subheader("Risk vs cost at a glance")
    sc = d.dropna(subset=["vol_3y"])
    if not sc.empty:
        fig = px.scatter(sc, x="ter_pct", y=sc["vol_3y"] * 100, color="category", size=sc["fund_size_eur_m"].fillna(100).clip(lower=100) ** 0.5,
                         hover_name="name", labels={"ter_pct": "TER %", "y": "Volatility 3y %", "category": "Type"})
        fig.update_layout(height=420, margin=dict(t=10))
        show_chart(fig)
        st.caption("Bottom-left is cheap and calm. Bubble size is fund size. Sector and theme funds sit top-right: more expensive and bumpier.")

elif page == "Fund details":
    st.title("Fund details")
    pick = st.selectbox("ETF", df["yf_ticker"], format_func=label.get)
    r = df[df["yf_ticker"] == pick].iloc[0]
    st.subheader(r["name"])
    links = f"[justETF profile]({r['justetf_url']})"
    if r.get("issuer_url"):
        links += f" · [Issuer page]({r['issuer_url']})"
    st.markdown(f"ISIN **{r['isin']}** · Xetra ticker **{pick.replace('.DE', '')}** · Index: {r['index_name']} · {links}")

    k = st.columns(6)
    k[0].metric("TER", f"{r['ter_pct']:.2f}%", help=tip("TER"))
    k[1].metric("Fund size", f"€{r['fund_size_eur_m']:,.0f}m" if pd.notna(r["fund_size_eur_m"]) else "n/a", help=tip("Fund size"))
    k[2].metric("Acc / Dist", r["distribution"], help=tip("Acc / Dist"))
    k[3].metric("Replication", r["replication"] or "n/a", help=tip("Replication"))
    k[4].metric("Domicile", r["domicile"], help=tip("Domicile"))
    k[5].metric("Checklist", f"{r['checklist']}/4", help=tip("Beginner checklist"))

    k = st.columns(5)
    k[0].metric("Return 1y", f"{pct(r['ret_1y'])}%" if pd.notna(r["ret_1y"]) else "n/a", help=tip("Return"))
    k[1].metric("Return 5y / yr", f"{pct(r['ret_5y'])}%" if pd.notna(r["ret_5y"]) else "n/a", help=tip("Return"))
    k[2].metric("Volatility 3y", f"{pct(r['vol_3y'])}%" if pd.notna(r["vol_3y"]) else "n/a", help=tip("Volatility"))
    k[3].metric("Max drawdown (all data)", f"{pct(r['mdd_all'])}%" if pd.notna(r["mdd_all"]) else "n/a", help=tip("Max drawdown"))
    k[4].metric("Worst calendar year", f"{pct(r['worst_year'])}%" if pd.notna(r["worst_year"]) else "n/a", help=tip("Worst year"))

    if pick in prices:
        s = prices[pick].dropna()
        left, right = st.columns([3, 2])
        with left:
            st.markdown("**Price (EUR, dividends included)** and **drawdown from previous peak**")
            fig = go.Figure(go.Scatter(x=s.index, y=s, name="Price", line=dict(width=1.5)))
            fig.update_layout(height=300, margin=dict(t=10, b=10))
            show_chart(fig)
            dd = metrics.drawdown_series(s) * 100
            fig = go.Figure(go.Scatter(x=dd.index, y=dd, fill="tozeroy", line=dict(width=1, color="#c0392b"), name="Drawdown %"))
            fig.update_layout(height=200, margin=dict(t=10, b=10), yaxis_title="%")
            show_chart(fig)
        with right:
            st.markdown("**Return per calendar year**")
            cy = metrics.calendar_years(s) * 100
            fig = go.Figure(go.Bar(x=cy.index.astype(str), y=cy.round(1), marker_color=["#27ae60" if v >= 0 else "#c0392b" for v in cy]))
            fig.update_layout(height=520, margin=dict(t=10, b=10), yaxis_title="%")
            show_chart(fig)
        st.caption(f"Price history from {s.index[0].date()} to {s.index[-1].date()}. Xetra listing in EUR, so returns include EUR/USD moves.")

    st.subheader("What's inside")
    with st.spinner("Fetching composition..."):
        comp = market.composition(pick)
    a, b = st.columns(2)
    with a:
        st.markdown("**Top holdings**")
        if comp["holdings"]:
            h = pd.DataFrame(comp["holdings"])
            fig = px.bar(h[::-1], x="weight", y="name", orientation="h", labels={"weight": "% of fund", "name": ""})
            fig.update_layout(height=360, margin=dict(t=10))
            show_chart(fig)
            st.caption(f"Top {len(h)} = {h['weight'].sum():.1f}% of the fund.")
        else:
            st.write("Yahoo has no holdings data for this ETF.")
    with b:
        st.markdown("**Sectors**")
        if comp["sectors"]:
            sec = pd.Series(comp["sectors"]).sort_values()
            fig = px.bar(x=sec.values, y=sec.index, orientation="h", labels={"x": "% of fund", "y": ""})
            fig.update_layout(height=360, margin=dict(t=10))
            show_chart(fig)
        else:
            st.write("Yahoo has no sector data for this ETF.")
    st.caption(
        f"Source: Yahoo Finance, as of {comp['as_of']}. Full holdings: "
        f"see the [justETF profile]({r['justetf_url']}) or the issuer's factsheet."
    )

    st.subheader("Which countries the money is in")
    with st.spinner("Downloading the provider's holdings file (first time only, then saved for a week)..."):
        cs = countries.country_split(pick)
    show_country_split(cs, r)

elif page == "Compare":
    st.title("Compare ETFs")
    default = [t for t in ["VWCE.DE", "SXR8.DE", "EUNK.DE", "XDWT.DE"] if t in label]
    picks = st.multiselect("Pick 2–6 ETFs", df["yf_ticker"], default=default, format_func=label.get, max_selections=6)
    if len(picks) >= 2:
        sub = prices[picks].dropna(how="all")
        common_start = max(sub[t].first_valid_index() for t in picks)
        years = st.slider("Period (years)", 1, 15, 5)
        start = max(common_start, sub.index[-1] - pd.DateOffset(years=years))
        if start > sub.index[-1] - pd.DateOffset(years=years):
            st.warning(f"Not all funds have {years} years of history. Comparing from {start.date()}.")
        w = sub[sub.index >= start].ffill()
        growth = w / w.iloc[0] * 10000
        st.markdown("**What €10,000 would have become** (dividends reinvested, before taxes and broker fees)")
        fig = go.Figure([go.Scatter(x=growth.index, y=growth[t], name=label[t][:45]) for t in picks])
        fig.update_layout(height=420, margin=dict(t=10), yaxis_title="€", legend=dict(orientation="h", y=-0.15))
        show_chart(fig)

        dd = w / w.cummax() - 1
        st.markdown("**How deep each one fell** (drawdown from previous peak)")
        fig = go.Figure([go.Scatter(x=dd.index, y=dd[t] * 100, name=t.replace(".DE", "")) for t in picks])
        fig.update_layout(height=260, margin=dict(t=10), yaxis_title="%")
        show_chart(fig)

        rows = []
        for t in picks:
            r = df[df["yf_ticker"] == t].iloc[0]
            s = w[t]
            yrs = (s.index[-1] - s.index[0]).days / 365.25
            rows.append({
                "ETF": label[t], "TER %": r["ter_pct"], "Size €m": r["fund_size_eur_m"],
                "Return %/yr (period)": pct((s.iloc[-1] / s.iloc[0]) ** (1 / yrs) - 1) if yrs >= 1 else None,
                "Volatility %": pct(metrics.volatility(s, min(yrs, 3))),
                "Max drawdown %": pct(dd[t].min()),
                "Checklist": f"{r['checklist']}/4",
            })
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption("A higher return over one period often comes with a deeper drawdown. Try changing the period: rankings flip.")

        st.markdown("**Which countries the money is in** (% of each fund)")
        with st.spinner("Downloading holdings files (first time only, then saved for a week)..."):
            splits = {t: countries.country_split(t) for t in picks}
        have = {t: cs for t, cs in splits.items() if cs["countries"]}
        if have:
            table = pd.DataFrame({t.replace(".DE", ""): pd.Series(cs["countries"], dtype=float) for t, cs in have.items()}).fillna(0)
            main = table.drop(index=countries.CASH, errors="ignore").max(axis=1).sort_values(ascending=False)
            keep = list(main.index[:8])
            rest = table.drop(index=keep + [countries.CASH], errors="ignore").sum()
            shown = pd.concat([table.loc[keep], rest.to_frame("All other countries").T])
            if countries.CASH in table.index:
                shown.loc[countries.CASH] = table.loc[countries.CASH]
            fig = go.Figure([go.Bar(name=c, y=shown.columns, x=shown.loc[c], orientation="h",
                                    hovertemplate=f"{c}: %{{x:.1f}}%<extra></extra>") for c in shown.index])
            fig.update_layout(barmode="stack", height=90 + 45 * len(shown.columns), margin=dict(t=10),
                              xaxis_title="% of fund", legend=dict(orientation="h", y=-0.25))
            show_chart(fig)
            st.dataframe(shown.round(1).rename_axis("Country").reset_index(), hide_index=True, width="stretch")
        for t, cs in splits.items():
            r = df[df["yf_ticker"] == t].iloc[0]
            st.caption(f"**{t.replace('.DE', '')}**: {country_note(cs, r)}")
    else:
        st.write("Pick at least two ETFs.")

elif page == "Monthly investing":
    st.title("Monthly investing simulator")
    st.write("What if you had invested the same amount on the first trading day of every month?")
    c1, c2, c3 = st.columns(3)
    picks = c1.multiselect("ETFs", df["yf_ticker"], default=[t for t in ["VWCE.DE", "SXR8.DE"] if t in label], format_func=label.get, max_selections=4)
    amount = c2.number_input("Per month (€)", 25, 10000, 200, 25)
    years = c3.slider("Years back", 1, 15, 5)
    if picks:
        start = prices.index[-1] - pd.DateOffset(years=years)
        fig = go.Figure()
        rows = []
        for t in picks:
            plan = metrics.monthly_plan(prices[t], amount, start)
            if plan.empty:
                continue
            fig.add_scatter(x=plan.index, y=plan["value"], name=t.replace(".DE", ""))
            last = plan.iloc[-1]
            rows.append({"ETF": label[t], "Started": plan.index[0].date(), "Invested €": round(last["invested"]),
                         "Value now €": round(last["value"]), "Gain €": round(last["value"] - last["invested"]),
                         "Lowest point vs invested €": round((plan["value"] - plan["invested"]).min())})
        if rows:
            fig.add_scatter(x=plan.index, y=plan["invested"], name="Money put in", line=dict(dash="dash", color="grey"))
            fig.update_layout(height=420, margin=dict(t=10), yaxis_title="€")
            show_chart(fig)
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            st.caption("Ignores broker fees, currency conversion fees and taxes. If a fund is younger than the period, it starts at its first price. "
                       "'Lowest point' shows the worst moment: how far below your deposits you were.")

elif page == "My brokers":
    st.title("Where can I buy each ETF?")
    st.write(
        "Mark each ETF as available or not at your brokers. Saved to `data/my_brokers.csv` on your computer.\n\n"
        "- **Interactive Brokers**: as a client of an EU entity you can usually buy any UCITS ETF listed on Xetra that has an EU KID, "
        "so these start as Yes. US-listed ETFs (like VOO or QQQ) are normally blocked for EU retail clients because they have no KID.\n"
        "- **XTB**: the ETF list depends on your country entity. Search each ticker or ISIN in the XTB app and mark it here."
    )
    b = load_brokers(df[["isin"]]).merge(df[["isin", "yf_ticker", "name"]], on="isin")
    b["Ticker"] = b["yf_ticker"].str.replace(".DE", "", regex=False)
    edited = st.data_editor(
        b[["Ticker", "name", "isin", "ibkr", "xtb"]], hide_index=True, width="stretch", disabled=["Ticker", "name", "isin"],
        column_config={"ibkr": st.column_config.SelectboxColumn("Interactive Brokers", options=BROKER_CHOICES),
                       "xtb": st.column_config.SelectboxColumn("XTB", options=BROKER_CHOICES),
                       "name": "Name", "isin": "ISIN"},
        height=38 * (len(b) + 1),
    )
    if st.button("Save", type="primary"):
        save_brokers(edited)
        st.cache_data.clear()
        st.success("Saved.")

else:
    st.title("Learn the basics")
    st.warning("This dashboard is for learning, not financial advice. Check the official KID and factsheet before investing.")
    for title, text in CONCEPTS:
        with st.expander(title, expanded=title == CONCEPTS[0][0]):
            st.write(text)
    st.subheader("Glossary")
    for term, (what, why) in GLOSSARY.items():
        st.markdown(f"**{term}**: {what}  \n*Why it matters:* {why}")
