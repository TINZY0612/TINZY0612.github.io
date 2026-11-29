"""Accepted free spot-gold feed, with explicit source and close conventions."""
import csv
import datetime as dt
import io
import math

from gold_http import fetch
from gold_model import validate_prices

SOURCE_ID = 'goldprice-metalsdev-daily'
SOURCE_URL = 'https://www.goldprice.com/gold-price-history.csv'
SOURCE_PAGE = 'https://www.goldprice.com/gold-price-history'
CALCULATION_START = dt.date(2015, 1, 1)


def parse_history(raw, today):
    lines = raw.decode('utf-8-sig').splitlines()
    if not any('CC BY 4.0' in line and 'GoldPrice.com' in line
               for line in lines if line.lstrip().startswith('#')):
        raise ValueError('Provider attribution/licence marker needs review')
    rows = csv.DictReader(io.StringIO('\n'.join(
        line for line in lines if not line.lstrip().startswith('#'))))
    if rows.fieldnames != ['date', 'close_usd_per_troy_oz']:
        raise ValueError('Gold history CSV schema changed')
    prices, seen = {}, set()
    skipped = {'weekend_rows': 0, 'open_or_future_rows': 0, 'pre_2015_rows': 0}
    for row in rows:
        day = dt.date.fromisoformat(row['date'])
        if day in seen:
            raise ValueError('Duplicate provider date')
        seen.add(day)
        value = float(row['close_usd_per_troy_oz'])
        if not math.isfinite(value) or value <= 0:
            raise ValueError('Nonpositive or invalid gold price')
        if day >= today:
            skipped['open_or_future_rows'] += 1
        elif day < CALCULATION_START:
            skipped['pre_2015_rows'] += 1
        elif day.weekday() > 4:
            # Some newer provider rows carry Friday's value into weekends.
            # They are not independent trading observations for the EWMA.
            skipped['weekend_rows'] += 1
        else:
            prices[day] = value
    validate_prices(prices, today)
    return prices, skipped


def load_history(today):
    raw, receipt = fetch(SOURCE_URL)
    prices, skipped = parse_history(raw, today)
    receipt.update(name='gold_daily', source_id=SOURCE_ID,
        provider='GoldPrice.com', attribution='Gold data: GoldPrice.com',
        source_page=SOURCE_PAGE, provider_stated_licence='CC BY 4.0',
        units='USD per troy ounce', first_observation=min(prices).isoformat(),
        latest_observation=max(prices).isoformat(), observations=len(prices),
        close_convention='Provider date-labelled daily close. Exact fixing time is not disclosed.',
        underlying_source='Metals.dev for post-2014 rows, according to the provider history page.',
        calendar='Completed Monday-to-Friday date labels only. No interpolation or forward filling.',
        excluded=skipped)
    return prices, receipt
