# ETF dashboard

A personal, local dashboard for learning about EUR UCITS ETFs: what they cost, how risky they are,
what's inside, how they compare, and what monthly investing would have looked like.
For learning, not financial advice.

## Run it (macOS)

```bash
cd etf-dashboard
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Your browser opens at http://localhost:8501. The first start downloads price history for all ETFs
(about a minute). After that, prices refresh at most twice a day, or with the "Refresh prices now" button.

Next time you only need:

```bash
cd etf-dashboard && source .venv/bin/activate && streamlit run app.py
```

## Pages

- **Explore**: all ETFs with filters (type, region, sector, Acc/Dist, TER, size, broker). Sorted by a simple
  beginner checklist and cost, not by past returns.
- **Fund details**: key facts, price and drawdown charts, return per year, top holdings and sectors, links to justETF.
- **Compare**: what €10,000 became in 2 to 6 ETFs over a chosen period, and how deep each fell.
- **Monthly investing**: invest a fixed amount every month and see the result.
- **My brokers**: mark which ETFs you can buy at Interactive Brokers and XTB. Saved in `data/my_brokers.csv`.
- **Learn**: short explanations and a glossary.

## Where the data comes from

| Data | Source | Notes |
| --- | --- | --- |
| ETF list and facts (TER, size, Acc/Dist, replication, domicile, inception) | `data/universe.csv`, checked against justETF in Dec 2026 | Edit this file to add or remove ETFs. Confirm facts on the issuer's page before buying. |
| Daily prices (Xetra, EUR, dividends included) | Yahoo Finance via `yfinance` | Personal use only. Cached in `data/cache.sqlite`. |
| Top holdings and sectors | Yahoo Finance via `yfinance` | Often missing for European ETFs; the app links to justETF instead. |

To add an ETF, add a row to `data/universe.csv` with its Yahoo ticker (Xetra tickers end in `.DE`) and ISIN.

## Not included yet

Country split (how much is US), tracking difference, portfolio tracking. See the justETF link on each fund for the first two.
