# Gold Strategy Monitor

Public route: https://ziyik0612.me/gold/

The dashboard calculates six and twelve month gold momentum above Treasury bill carry, daily-return EWMA volatility, a twenty-session policy spread, an official monthly gold weight and a daily preview. The risk budget is 16% and exposure is capped at 100%, with no short positions. Inflation is context. Official reserves remain unconnected and do not enter this rule.

The original paper is based on Refinitiv spot gold. Its 0.752 Sharpe is not a result from this public-data implementation. Dated model calculations begin on 29 November 2026. There is no executed-trade or forward investment-return track record at connection.

## Gold source

Gold data: [GoldPrice.com](https://www.goldprice.com/gold-price-history). The public CSV needs no account or API key. The provider labels it as nominal USD per troy ounce daily closes, identifies Metals.dev for post-2014 observations, and states CC BY 4.0 with attribution in the CSV. The exact fixing clock is not disclosed. It is an indicative reference series, not an executable quote or an identical replacement for Refinitiv.

`scripts/gold_feed.py` downloads the CSV, checks its schema and attribution marker, rejects duplicate or invalid prices, excludes the current UTC date and weekend rows, and uses observations from 2015 onward. It never fills missing days. Coverage, freshness and extreme-move checks must pass before the calculator runs. The bulk gold history is not committed or re-served by this website.

The [source acceptance comparison](data/feed-validation.json) reports 732 shared daily observations and 34 shared month-end decisions against the private research source. Momentum scores agreed at every checked month end. Average absolute target differences were 1.37 percentage points, with a maximum of 7.79 points. Daily return correlation was 0.834, reflecting different daily observations. This operational comparison is not an untouched test or a new trading-performance backtest.

## Refresh and records

Run `python scripts/update-gold.py`. FRED supplies separate CSV responses for DGS2, DFF, DGS3MO and CPIAUCNS. The gold CSV and macro responses are validated, deterministic signals are calculated, and `gold/data/snapshot.json` is replaced atomically. Source URLs, date coverage and SHA-256 hashes are retained. `refresh-status.json` reports the collector's status separately from gold-model availability.

The script uses the Python standard library. If Python's HTTPS client times out or its local TLS trust path fails certificate validation, `gold_http.py` can use the installed curl client's normal certificate verification. Certificate and hostname validation remain enabled. Windows includes curl, as does the Ubuntu Actions runner. No credentials are required and no insecure TLS option is used.

If FRED's CSV route is unavailable, rates can come directly from Treasury's published constant-maturity XML and the New York Fed's EFFR API. CPI can use the official BLS API. The last successful public macro observations are retained in `data/macro-inputs.json` for temporary source outages. Their observation and original retrieval dates remain intact, retained delivery is labelled, and the calculator still rejects stale rate inputs. This cache contains government macro observations, not licensed gold history.

The GitHub Actions workflow runs daily at 06:37 UTC, equivalent to 14:37 in Hong Kong and Malaysia. The first verified run after connection must succeed on the remote runner, not just on the laptop. Scheduled jobs can be delayed.

Official monthly decisions are recorded under `data/decisions/gold-goldprice-v1` and frozen after their first recorded calculation. The launch decision is reconstructed from the previous completed month and is labelled. First observed daily calculations are retained under `data/observations/gold-goldprice-v1` without overwriting an earlier same-day record. These records are model calculations, not execution records or returns.

The browser withholds current allocations if the snapshot is older than 72 hours, the daily gold input is too old, or the holding month has rolled forward without a new decision. Independent macro freshness checks also apply. A failed core input never becomes zero allocation. The last valid gold calculation is retained only as stale history after a failed refresh, with its original date. A decision from another model/source version is never reused.

The visitor's allocation comparator stays in the browser and is not submitted or saved. Reloading reads the published snapshot. It does not place orders or refresh a broker connection.

## Verify

Run `python -m unittest discover -s scripts -p test_gold_model.py -v` and `node --check gold/dashboard.js`.

The tests cover timing, calendar carry, month-end boundaries, sizing caps, missing and stale inputs, attribution/schema checks, weekend exclusion, source-version separation, immutable records and monthly decision freezing. Synthetic test prices never appear as market data. The EWMA recurrence was checked against the original pandas implementation with zero numerical difference on the verification fixture.

The historical table, figure and unchanged PDF reproduce the public [gold research release](https://github.com/TINZY0612/gold-trading-research). Detailed research assumptions and statistical results remain there.
