# Gold Strategy Monitor

Public route: https://ziyik0612.me/gold/

The initial public release shows observed Federal Reserve policy rates, a historical policy-spread chart, published CPI context and the original research results. Daily spot-gold history and the official-reserves feed remain unconnected. Gold weights, momentum and EWMA volatility are explicitly unavailable. Unavailable does not mean zero allocation.

The original paper is based on Refinitiv spot gold. Its 0.752 Sharpe is not a result from this public-data monitor. There is no forward trading track record at launch.

## Refresh

`python scripts/update-gold.py` uses only the Python standard library. It fetches separate FRED CSV responses for DGS2, DFF, DGS3MO and CPIAUCNS, validates their schemas and dates, and atomically replaces `gold/data/snapshot.json`. Source URLs and response SHA-256 hashes are recorded. `refresh-status.json` reports collector status separately from model availability.

The GitHub Actions workflow runs daily at 06:37 UTC. Publication depends on successful Pages deployment. Scheduled runs can be delayed. The browser withholds current readings when the published snapshot is older than 72 hours. Independent source freshness limits still apply. Retained historical policy-chart observations are labelled as historical when a snapshot is stale.

The workflow is intentionally successful when gold is unconnected and macro refresh succeeds. This is not evidence that the gold model ran. Read `gold_status` and the warnings. A complete macro download failure fails the scheduled job after writing its status and does not deploy a misleading fresh snapshot.

## Connect a validated gold feed

Before enabling a feed, record its source, public display and derived-data permissions, close convention, USD per troy ounce units, daily coverage, missing-day treatment and comparison with the original source. Rerun and label the public-data backtest separately. Do not upload licensed raw observations into this site.

The optional environment variable `GOLD_HISTORY_URL` accepts a public HTTPS CSV with exactly documented fields `date,close_usd_per_troy_oz`. No credentials or query tokens are accepted. An explicit `GOLD_FEED_VALIDATED=true` enables it only after the review above. No gold feed is configured by this release. Repository variables for these names are read by the workflow. Future keyed APIs need a server-side secret and a dedicated adapter; never put a key in a URL, browser code or committed file.

The calculator preserves the 16% budget, six/twelve month excess-return scores, twenty Treasury-session policy spread and EWMA centre of mass 60. Monthly decisions are frozen after first publication. Decisions reconstructed at launch are labelled. Daily previews are not daily executions. The allocation comparator stays in the visitor's browser.

## Verify

Run `python -m unittest discover -s scripts -p test_gold_model.py -v` and `node --check gold/dashboard.js`. Tests cover prior-date information, incomplete and stale inputs, calendar carry, month-end boundaries, sizing caps, CSV validation and stale-last-good handling. Synthetic test prices are not published as market history.

The displayed historical table and figure reproduce the public [gold research release](https://github.com/TINZY0612/gold-trading-research). Research code, assumptions, statistical tests and source limitations remain there. The current website changes do not revise the paper.
