"""Publish public macro observations and validated gold model snapshots.

Missing gold history is an explicit unavailable state, never a zero allocation.
Optional gold CSV configuration is deliberately off until a feed has passed
coverage, close-definition, comparison and public-display checks. TLS validation
is always enabled. API keys must not be placed in CSV URLs or public files.
"""
import calendar
import concurrent.futures
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
from pathlib import Path
import urllib.parse
import urllib.request

from gold_model import VERSION, allocation, asof, policy_signal, validate_prices

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "gold/data"
MAX_BYTES = 4 * 1024 * 1024


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "ZiYik-Gold-Research/1.0"})
    with urllib.request.urlopen(request, timeout=35) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Source exceeded the response size limit")
    return raw, {"url": url, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


def csv_series(raw, column, today, gold=False):
    result = {}
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    date_column = "date" if gold else "observation_date"
    if not rows.fieldnames or date_column not in rows.fieldnames or column not in rows.fieldnames:
        raise ValueError("Source CSV schema changed")
    for row in rows:
        value = row[column]
        if value in ("", ".", None):
            continue
        day = dt.date.fromisoformat(row[date_column])
        if day >= today:
            continue
        if day in result:
            raise ValueError("Duplicate source date")
        number = float(value)
        if not math.isfinite(number) or (not gold and not -5 < number < 1000):
            raise ValueError("Source value or units changed")
        result[day] = number
    if not result:
        raise ValueError("Source returned no completed observations")
    return result


def load_rate(name, today):
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?" + urllib.parse.urlencode(
        {"id": name, "cosd": str(today.year - 5) + "-01-01"})
    raw, receipt = fetch(url)
    return name, csv_series(raw, name, today), receipt


def inflation_context(cpi, today, now):
    latest_index = max(cpi)
    for date in sorted(cpi, reverse=True):
        half = date.year * 12 + date.month - 1 - 6
        year, month = divmod(half, 12)
        six = dt.date(year, month + 1, 1)
        previous = date.replace(year=date.year - 1)
        six_previous = six.replace(year=six.year - 1)
        if not all(d in cpi for d in (previous, six, six_previous)):
            continue
        annual = cpi[date] / cpi[previous] - 1
        acceleration = annual - (cpi[six] / cpi[six_previous] - 1)
        reference_end = date.replace(day=calendar.monthrange(date.year,date.month)[1])
        return {"status": "stale" if (today-reference_end).days > 75 else "available",
            "reference_month": date.strftime("%Y-%m"), "annual_rate": annual,
            "acceleration": acceleration, "retrieved_at": now.isoformat(),
            "latest_index_reference": latest_index.strftime("%Y-%m"),
            "latest_index": cpi[latest_index],
            "comparison_gap": date != latest_index,
            "note": "Most recent reference month with all required comparison observations. No missing values are interpolated. Context only."}
    raise ValueError("CPI comparison history is incomplete")


def build(now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.date()
    rates, sources, failures = {}, [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(load_rate, name, today): name for name in ("DGS2", "DFF", "DGS3MO", "CPIAUCNS")}
        for future in concurrent.futures.as_completed(jobs):
            try:
                name, series, source = future.result()
                rates[name] = series
                sources.append(dict(name=name, **source))
            except Exception:
                failures.append(jobs[future] + " download or validation failed")
    result = {"schema": "ziyik.gold-monitor/v1", "model_version": VERSION,
        "generated_at": now.isoformat(), "risk_budget": .16,
        "gold_status": "unavailable", "official": None, "preview": None,
        "policy": None, "inflation": None, "policy_history": [],
        "reserves": {"status": "not_connected", "value": None,
            "note": "Official holdings feed is not connected. Excluded from the selected allocation rule."},
        "gold_message": "A validated daily spot-gold history feed is not connected.",
        "sources": sources, "warnings": failures,
        "forward_start": None, "forward_observations": 0}
    if "DGS2" in rates and "DFF" in rates:
        try:
            policy = policy_signal(rates["DGS2"], rates["DFF"], today)
            # The independent policy panel is current through the conservative
            # prior-business-day cutoff. It is not the complete allocation.
            result["policy"] = dict(status="available", **policy)
            for day in sorted(rates["DGS2"])[-550:]:
                if day >= today:
                    continue
                try:
                    item = policy_signal(rates["DGS2"], rates["DFF"], day)
                    result["policy_history"].append({"date": day.isoformat(), "spread_pp": item["spread_pp"]})
                except ValueError:
                    pass
        except ValueError:
            result["warnings"].append("Policy inputs are incomplete or stale")
    if "CPIAUCNS" in rates:
        cpi = rates["CPIAUCNS"]
        try:
            result["inflation"] = inflation_context(cpi,today,now)
        except (ValueError, KeyError, ZeroDivisionError):
            result["warnings"].append("CPI comparison history is incomplete")
    url = os.environ.get("GOLD_HISTORY_URL", "")
    validated = os.environ.get("GOLD_FEED_VALIDATED") == "true"
    if url and validated:
        try:
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme != "https" or parsed.username or parsed.password or parsed.query:
                raise ValueError("Gold source must be a public HTTPS CSV without credentials or query tokens")
            raw, source = fetch(url)
            prices = csv_series(raw, "close_usd_per_troy_oz", today, gold=True)
            validate_prices(prices, today)
            if any(k not in rates for k in ("DGS2", "DFF", "DGS3MO")):
                raise ValueError("Core rate inputs are unavailable")
            latest = max(prices)
            preview = allocation(prices, rates, latest)
            previous_end = today.replace(day=1) - dt.timedelta(days=1)
            official_date, _ = asof(prices, previous_end)
            if (previous_end - official_date).days > 7:
                raise ValueError("Completed month-end close is missing")
            official = allocation(prices, rates, official_date, month_end=True)
            # Preserve a published official decision instead of revising it
            # when the provider later changes its historical data.
            decision_path = DATA / "decisions" / (previous_end.strftime("%Y-%m") + ".json")
            if decision_path.exists():
                frozen = json.loads(decision_path.read_text(encoding="utf-8"))
                if frozen.get("model_version") == VERSION:
                    official = frozen["decision"]
            official["holding_month"] = today.strftime("%Y-%m")
            if "reconstructed_at_launch" not in official:
                official["reconstructed_at_launch"] = not any((DATA / "decisions").glob("*.json"))
            result.update(gold_status="available", gold_message="Validated completed daily spot-gold bars.",
                          official=official, preview=preview)
            result["sources"].append(dict(name="gold_daily", **source))
        except Exception:
            result["warnings"].append("Gold source or calculation failed validation. No allocation was published.")
            result["gold_message"] = "The daily gold feed did not pass the latest coverage or validation checks."
    elif url:
        result["gold_message"] = "Daily gold history is configured but has not passed feed validation."
    return result


def publish(result):
    DATA.mkdir(parents=True, exist_ok=True)
    last_path = DATA / "snapshot.json"
    if last_path.exists() and result["official"] is None:
        prior = json.loads(last_path.read_text(encoding="utf-8"))
        if prior.get("official") is not None:
            result.update(official=prior["official"], preview=prior.get("preview"), gold_status="stale",
                          gold_message="Last valid gold calculation retained. Refresh failed, so this is not a current signal.")
    # Archive first observed inputs separately from a reconstructed backtest.
    # No forward performance exists until a valid model can begin tracking.
    if result["gold_status"] == "available":
        folder = DATA / "decisions"
        folder.mkdir(exist_ok=True)
        key = result["official"]["as_of"][:7]
        file = folder / (key + ".json")
        if not file.exists():
            file.write_text(json.dumps({"model_version": VERSION, "first_published_at": result["generated_at"],
                "decision": result["official"]}, indent=2, allow_nan=False), encoding="utf-8")
    result["sources"].sort(key=lambda x: x["name"])
    text = json.dumps(result, indent=2, allow_nan=False) + "\n"
    temporary = DATA / "snapshot.tmp"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, last_path)
    # Successful macro-only runs are also recorded. They are not successful
    # gold model forecasts and never create artificial returns or trades.
    status = {"checked_at": result["generated_at"], "gold_status": result["gold_status"],
              "policy_available": result["policy"] is not None, "warnings": result["warnings"]}
    (DATA / "refresh-status.json").write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    status = publish(build())
    print(json.dumps(status))
    if not status["policy_available"] and not json.loads((DATA / "snapshot.json").read_text())["inflation"]:
        raise SystemExit("Public macro refresh failed. No deployment should follow this run.")
