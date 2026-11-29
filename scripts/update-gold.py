"""Publish public macro observations and validated gold model snapshots.

Missing gold history is an explicit unavailable state, never a zero allocation.
GoldPrice.com is the accepted daily feed. Its declared attribution is retained
and the raw gold history is not republished. TLS verification is always enabled.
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
import xml.etree.ElementTree as ET

from gold_model import VERSION, allocation, asof, policy_signal, validate_prices
from gold_feed import SOURCE_ID, SOURCE_PAGE, load_history
from gold_http import fetch

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "gold/data"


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
    try:
        raw, receipt = fetch(url,timeout=10)
        series = csv_series(raw,name,today)
        receipt.update(delivery='FRED CSV',retrieved_at=dt.datetime.now(dt.timezone.utc).isoformat())
        return name,series,receipt
    except Exception:
        pass
    try:
        if name=='CPIAUCNS':
            fallback='https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0'
            raw,receipt=fetch(fallback,timeout=15)
            doc=json.loads(raw)
            if doc.get('status')!='REQUEST_SUCCEEDED':raise ValueError('BLS request failed')
            series=doc['Results']['series'][0]
            if series['seriesID']!='CUUR0000SA0':raise ValueError('Unexpected BLS series')
            values={dt.date(int(r['year']),int(r['period'][1:]),1):float(r['value'])
                for r in series['data'] if r['period'].startswith('M') and r['period']!='M13'}
            receipt.update(delivery='BLS API, same CPI series as FRED CPIAUCNS')
        elif name=='DFF':
            fallback='https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json?'+urllib.parse.urlencode(
                {'startDate':str(today.year-2)+'-01-01','endDate':today.isoformat()})
            raw,receipt=fetch(fallback,timeout=15)
            rows=json.loads(raw)['refRates']
            if not rows or any(r['type']!='EFFR' for r in rows):raise ValueError('Unexpected New York Fed series')
            values={dt.date.fromisoformat(r['effectiveDate']):float(r['percentRate']) for r in rows}
            receipt.update(delivery='New York Fed EFFR, same effective-rate concept as DFF')
        else:
            field={'DGS2':'BC_2YEAR','DGS3MO':'BC_3MONTH'}[name]
            values,receipts,bodies={},[],[]
            namespace='{http://schemas.microsoft.com/ado/2007/08/dataservices}'
            for year in range(today.year-2,today.year+1):
                fallback='https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?'+urllib.parse.urlencode(
                    {'data':'daily_treasury_yield_curve','field_tdr_date_value':year})
                raw,part=fetch(fallback,timeout=15)
                root=ET.fromstring(raw)
                rows=root.findall('.//{http://schemas.microsoft.com/ado/2007/08/dataservices/metadata}properties')
                if not rows:raise ValueError('Empty Treasury XML feed')
                for row in rows:
                    date=row.find(namespace+'NEW_DATE');value=row.find(namespace+field)
                    if date is None or value is None or not value.text:continue
                    day=dt.date.fromisoformat(date.text[:10])
                    if day in values:raise ValueError('Duplicate Treasury date')
                    values[day]=float(value.text)
                receipts.append(part);bodies.append(raw)
            receipt={'url':'https://home.treasury.gov/treasury-daily-interest-rate-xml-feed',
                'sha256':hashlib.sha256(b'\n'.join(bodies)).hexdigest(),'bytes':sum(map(len,bodies)),
                'sha256_scope':'Annual XML responses concatenated in ascending year order with newline separators',
                'components':receipts,'delivery':'US Treasury constant-maturity par yield','field':field}
        values={d:v for d,v in values.items() if dt.date(today.year-5,1,1)<=d<today}
        if not values or any(not math.isfinite(v) or not -5<v<1000 for v in values.values()):
            raise ValueError('Fallback observation units or coverage changed')
        if name!='CPIAUCNS' and (today-max(values)).days>7:
            raise ValueError('Fallback government observations are stale')
        receipt['retrieved_at']=dt.datetime.now(dt.timezone.utc).isoformat()
        return name,values,receipt
    except Exception:
        cached=DATA/'macro-inputs.json'
        if not cached.exists():raise ValueError('Public macro routes are unavailable') from None
        item=json.loads(cached.read_text(encoding='utf-8'))['series'].get(name)
        if not item:raise ValueError('No retained macro series')
        values={dt.date.fromisoformat(d):float(v) for d,v in item['observations'] if dt.date.fromisoformat(d)<today}
        if not values:raise ValueError('Retained macro series is empty')
        receipt=dict(item['source'],delivery='Retained last-success observations',
            retained_delivery=item['source'].get('retained_delivery',item['source'].get('delivery')),
            latest_observation=max(values).isoformat(),retained=True)
        # The signal calculator still applies its observation-age checks.
        return name,values,receipt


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
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(load_rate, name, today): name for name in ("DGS2", "DFF", "DGS3MO", "CPIAUCNS")}
        for future in concurrent.futures.as_completed(jobs):
            try:
                name, series, source = future.result()
                rates[name] = series
                sources.append(dict(source,name=name))
                if source.get('retained'):
                    failures.append(name+' using retained public observations through '+max(series).isoformat())
            except Exception:
                failures.append(jobs[future] + " download or validation failed")
    result = {"schema": "ziyik.gold-monitor/v1", "model_version": VERSION,
        "generated_at": now.isoformat(), "risk_budget": .16,
        "gold_status": "unavailable", "official": None, "preview": None,
        "policy": None, "inflation": None, "policy_history": [],
        "reserves": {"status": "not_connected", "value": None,
            "note": "Official holdings feed is not connected. Excluded from the selected allocation rule."},
        "gold_message": "A validated daily spot-gold history feed is not connected.",
        "gold_source": {"id": SOURCE_ID, "name": "GoldPrice.com", "url": SOURCE_PAGE,
            "attribution": "Gold data: GoldPrice.com", "latest_close": None, "as_of": None},
        "sources": sources, "warnings": failures,
        "forward_start": None, "forward_observations": 0}
    result['_macro_cache']={'series':{name:{'observations':[[d.isoformat(),v] for d,v in sorted(series.items())],
        'source':next(s for s in sources if s['name']==name)} for name,series in rates.items()}}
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
    try:
        prices, source = load_history(today)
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
        decision_folder = DATA / "decisions" / VERSION
        decision_path = decision_folder / (previous_end.strftime("%Y-%m") + ".json")
        if decision_path.exists():
            frozen = json.loads(decision_path.read_text(encoding="utf-8"))
            if frozen.get("model_version") == VERSION:
                official = frozen["decision"]
        official["holding_month"] = today.strftime("%Y-%m")
        if "reconstructed_at_launch" not in official:
            official["reconstructed_at_launch"] = not any(decision_folder.glob("*.json"))
        result.update(gold_status="available", gold_message="Calculated from completed GoldPrice.com daily observations.",
                      official=official, preview=preview)
        result["gold_source"].update(latest_close=prices[latest], as_of=latest.isoformat())
        result["sources"].append(source)
    except Exception as exc:
        # Bounded, non-sensitive diagnostic categories. Never expose request
        # headers or provider credentials in the public snapshot.
        reason = str(exc) if isinstance(exc,ValueError) else "HTTPS download failed"
        result["warnings"].append("Gold feed unavailable: " + reason)
        result["gold_message"] = "Gold source or calculation failed validation. Current allocations are withheld."
    return result


def publish(result):
    DATA.mkdir(parents=True, exist_ok=True)
    cache=result.pop('_macro_cache',None)
    if cache and cache['series']:
        target=DATA/'macro-inputs.json'
        if target.exists():
            prior_cache=json.loads(target.read_text(encoding='utf-8'))
            prior_cache['series'].update(cache['series'])
            cache=prior_cache
        cache['generated_at']=result['generated_at']
        temporary=DATA/'macro-inputs.tmp'
        temporary.write_text(json.dumps(cache,separators=(',',':'),allow_nan=False),encoding='utf-8')
        os.replace(temporary,target)
    last_path = DATA / "snapshot.json"
    if last_path.exists() and result["official"] is None:
        prior = json.loads(last_path.read_text(encoding="utf-8"))
        if prior.get("official") is not None and prior.get("model_version")==VERSION:
            result.update(official=prior["official"], preview=prior.get("preview"), gold_status="stale",
                          gold_message="Last valid gold calculation retained. Refresh failed, so this is not a current signal.")
            result["gold_source"] = prior.get("gold_source",result.get("gold_source"))
    # Archive first observed inputs separately from a reconstructed backtest.
    # No forward performance exists until a valid model can begin tracking.
    if result["gold_status"] == "available":
        folder = DATA / "decisions" / VERSION
        folder.mkdir(parents=True,exist_ok=True)
        key = result["official"]["as_of"][:7]
        file = folder / (key + ".json")
        if not file.exists():
            file.write_text(json.dumps({"model_version": VERSION, "first_recorded_at": result["generated_at"],
                "decision": result["official"]}, indent=2, allow_nan=False), encoding="utf-8")
        snapshots = DATA / "observations" / VERSION
        snapshots.mkdir(parents=True,exist_ok=True)
        observation = snapshots / (result["generated_at"][:10]+".json")
        if not observation.exists():
            observation.write_text(json.dumps({"model_version": VERSION,
                "recorded_at": result["generated_at"], "gold_source": result["gold_source"],
                "preview":result["preview"], "official_signal_date":result["official"]["as_of"],
                "source_sha256":next(x["sha256"] for x in result["sources"] if x["name"]=="gold_daily")},indent=2,allow_nan=False),encoding="utf-8")
        result["forward_start"] = min(p.stem for p in snapshots.glob("*.json"))
        result["forward_observations"] = len(list(snapshots.glob("*.json")))
    result["sources"].sort(key=lambda x: x["name"])
    text = json.dumps(result, indent=2, allow_nan=False) + "\n"
    temporary = DATA / "snapshot.tmp"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, last_path)
    # Successful macro-only runs are also recorded. They are not successful
    # gold model forecasts and never create artificial returns or trades.
    status = {"checked_at": result["generated_at"], "gold_status": result["gold_status"],
              "model_version": VERSION,
              "policy_available": result["policy"] is not None, "warnings": result["warnings"]}
    (DATA / "refresh-status.json").write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    status = publish(build())
    print(json.dumps(status))
    if not status["policy_available"] and not json.loads((DATA / "snapshot.json").read_text())["inflation"]:
        raise SystemExit("Public macro refresh failed. No deployment should follow this run.")
