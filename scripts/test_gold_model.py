"""Offline numerical and fail-closed tests. Synthetic prices are never published."""
import datetime as dt
import importlib.util
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import gold_model as model
import gold_feed

SPEC = importlib.util.spec_from_file_location('gold_update', Path(__file__).with_name('update-gold.py'))
update = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(update)


def fixture():
    start = dt.date(2022, 1, 3)
    dates = [start + dt.timedelta(days=i) for i in range(1500) if (start + dt.timedelta(days=i)).weekday() < 5]
    prices = {d: 1000 * math.exp(.0003*i + .04*math.sin(i/11)) for i, d in enumerate(dates)}
    rates = {name: {d: value for d in dates} for name, value in [('DGS2',3.0),('DFF',4.0),('DGS3MO',2.0)]}
    return prices, rates, dates


class ModelChecks(unittest.TestCase):
    def test_policy_sign_and_units(self):
        _, rates, dates = fixture()
        p = model.policy_signal(rates['DGS2'], rates['DFF'], dates[-1])
        self.assertEqual(p['score'], 1)
        self.assertAlmostEqual(p['spread_pp'], -1)

    def test_policy_does_not_use_same_day_rates(self):
        _, rates, dates = fixture()
        rates['DGS2'][dates[-1]] = 99
        self.assertAlmostEqual(model.policy_signal(rates['DGS2'],rates['DFF'],dates[-1])['spread_pp'],-1)

    def test_policy_needs_twenty_sessions(self):
        day = dt.date(2026,11,27)
        with self.assertRaises(ValueError): model.policy_signal({day:3},{day:4},day)

    def test_stale_policy_is_not_zero(self):
        _, rates, dates = fixture()
        with self.assertRaises(ValueError): model.policy_signal(rates['DGS2'],rates['DFF'],dates[-1]+dt.timedelta(days=20))

    def test_allocation_formula_and_cap(self):
        prices, rates, dates = fixture()
        result = model.allocation(prices,rates,dates[-1])
        expected = min(1,((result['momentum_score']+result['policy']['score'])/2)*.16/result['volatility'])
        self.assertAlmostEqual(result['weight'],expected)
        self.assertTrue(0 <= result['weight'] <= 1)
        self.assertAlmostEqual(result['weight']+result['cash_weight'],1)

    def test_future_gold_does_not_change_today(self):
        prices, rates, dates = fixture()
        cutoff = dates[-50]
        before = model.allocation(prices,rates,cutoff)
        changed = {d:p if d<=cutoff else p*10 for d,p in prices.items()}
        self.assertEqual(before,model.allocation(changed,rates,cutoff))

    def test_cash_carry_uses_actual_calendar_days(self):
        prices, rates, dates = fixture()
        out = model.momentum(prices,rates['DGS3MO'],dates[-1],6)
        elapsed = (dt.date.fromisoformat(out['end'])-dt.date.fromisoformat(out['start'])).days
        self.assertAlmostEqual(out['cash_carry'],1.02**(elapsed/365.25)-1,places=12)

    def test_month_end_uses_whole_lookback_month(self):
        prices,rates,_ = fixture()
        last = dt.date(2025,2,28)
        out = model.momentum(prices,rates['DGS3MO'],last,6,month_end=True)
        self.assertEqual(out['start'],'2024-08-30')

    def test_zero_volatility_is_not_infinite_weight(self):
        prices,_,_ = fixture()
        with self.assertRaises(ValueError): model.ewma_volatility({d:1000 for d in prices})

    def test_incomplete_history_is_not_a_bearish_signal(self):
        _,rates,dates = fixture()
        with self.assertRaises(ValueError): model.allocation({d:1000+i for i,d in enumerate(dates[-100:])},rates,dates[-1])

    def test_future_or_partial_bar_fails_validation(self):
        prices,_,dates = fixture()
        with self.assertRaises(ValueError): model.validate_prices(prices,dates[-1])

    def test_wrong_csv_schema_and_duplicate_dates(self):
        for raw in [b'date,close\n2026-11-20,100\n',b'date,close_usd_per_troy_oz\n2026-11-20,100\n2026-11-20,101\n']:
            with self.assertRaises(ValueError): update.csv_series(raw,'close_usd_per_troy_oz',dt.date(2026,11,29),gold=True)

    def test_cpi_missing_year_uses_explicitly_dated_complete_comparison(self):
        cpi = {dt.date(y,m,1):100+y-2024+m/10 for y in (2024,2025,2026) for m in range(1,13)}
        del cpi[dt.date(2025,10,1)]
        cpi = {d:v for d,v in cpi.items() if d<=dt.date(2026,10,1)}
        now = dt.datetime(2026,11,29,tzinfo=dt.timezone.utc)
        out = update.inflation_context(cpi,now.date(),now)
        self.assertEqual(out['reference_month'],'2026-09')
        self.assertEqual(out['latest_index_reference'],'2026-10')
        self.assertTrue(out['comparison_gap'])
        self.assertEqual(out['status'],'available')

    def test_missing_gold_does_not_publish_zero(self):
        with patch.object(update,'load_rate',side_effect=ValueError('offline')),patch.object(update,'load_history',side_effect=ValueError('offline')):
            out = update.build(dt.datetime(2026,11,29,tzinfo=dt.timezone.utc))
        self.assertIsNone(out['official'])
        self.assertIsNone(out['preview'])
        self.assertEqual(out['gold_status'],'unavailable')
        self.assertEqual(len(out['warnings']),5)

    def test_failed_refresh_preserves_last_valid_as_stale(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(update,'DATA',Path(folder)):
            previous = {'model_version':model.VERSION,'official':{'weight':.4,'as_of':'2026-10-30'},'preview':{'weight':.5}}
            (Path(folder)/'snapshot.json').write_text(update.json.dumps(previous))
            out = {'official':None,'preview':None,'gold_status':'unavailable','gold_message':'missing','sources':[],
                   'generated_at':'2026-11-29T00:00:00+00:00','warnings':[],'policy':None}
            update.publish(out)
            self.assertEqual(out['gold_status'],'stale')
            self.assertEqual(out['official']['weight'],.4)
            self.assertEqual(out['official']['as_of'],'2026-10-30')

    def test_feed_drops_weekends_without_filling_missing_days(self):
        prices,_,dates=fixture()
        rows=['date,close_usd_per_troy_oz']+[f'{d.isoformat()},{v}' for d,v in prices.items()]
        saturday=dt.date(2022,1,8)
        rows.append(f'{saturday.isoformat()},1000')
        rows.append('# Source: GoldPrice.com. License: CC BY 4.0')
        parsed,skipped=gold_feed.parse_history('\n'.join(rows).encode(),dates[-1]+dt.timedelta(days=1))
        self.assertEqual(parsed,prices)
        self.assertEqual(skipped['weekend_rows'],1)
        self.assertNotIn(saturday,parsed)

    def test_feed_requires_attribution_and_unique_dates(self):
        raw=b'date,close_usd_per_troy_oz\n2026-11-27,3652\n'
        with self.assertRaisesRegex(ValueError,'attribution'):
            gold_feed.parse_history(raw,dt.date(2026,11,29))
        raw+=b'2026-11-27,3653\n# GoldPrice.com CC BY 4.0\n'
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            gold_feed.parse_history(raw,dt.date(2026,11,29))

    def test_first_real_signal_is_recorded_and_monthly_decision_is_frozen(self):
        prices,rates,dates=fixture()
        today=dates[-1]+dt.timedelta(days=1)
        now=dt.datetime.combine(today,dt.time(8),dt.timezone.utc)
        def rate(name,unused):
            if name=='CPIAUCNS':raise ValueError('not part of this test')
            return name,rates[name],{'name':name,'sha256':'test'}
        with tempfile.TemporaryDirectory() as folder,patch.object(update,'DATA',Path(folder)),patch.object(update,'load_rate',side_effect=rate),patch.object(update,'load_history',return_value=(prices,{'name':'gold_daily','sha256':'test'})):
            first=update.build(now)
            self.assertEqual(first['gold_status'],'available')
            update.publish(first)
            self.assertEqual(first['forward_observations'],1)
            self.assertTrue(first['official']['reconstructed_at_launch'])
            frozen=first['official'].copy()
            with patch.object(update,'allocation',side_effect=lambda *args,**kwargs:dict(frozen,weight=.99)):
                second=update.build(now+dt.timedelta(hours=1))
            self.assertEqual(second['official'],frozen)
            update.publish(second)
            self.assertEqual(second['forward_observations'],1)

    def test_an_old_model_version_is_not_reused_as_current_history(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(update,'DATA',Path(folder)):
            previous={'model_version':'another-provider','official':{'weight':.4}}
            (Path(folder)/'snapshot.json').write_text(update.json.dumps(previous))
            out={'official':None,'gold_status':'unavailable','sources':[],
                 'generated_at':'2026-11-29T00:00:00+00:00','policy':None,'warnings':[]}
            update.publish(out)
            self.assertIsNone(out['official'])
            self.assertEqual(out['gold_status'],'unavailable')

    def test_government_yield_fallback_selects_three_month_not_three_year(self):
        def download(url,**kwargs):
            if 'fred.stlouisfed.org' in url:raise TimeoutError('network test')
            year=update.urllib.parse.parse_qs(update.urllib.parse.urlsplit(url).query)['field_tdr_date_value'][0]
            xml=f'''<feed xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata" xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices"><m:properties><d:NEW_DATE>{year}-11-25T00:00:00</d:NEW_DATE><d:BC_3MONTH>4.34</d:BC_3MONTH><d:BC_2YEAR>4.61</d:BC_2YEAR><d:BC_3YEAR>9.99</d:BC_3YEAR></m:properties></feed>'''
            return xml.encode(),{'url':url,'sha256':'fixture'}
        with patch.object(update,'fetch',side_effect=download):
            _,values,source=update.load_rate('DGS3MO',dt.date(2026,11,29))
        self.assertEqual(values[dt.date(2026,11,25)],4.34)
        self.assertEqual(source['field'],'BC_3MONTH')

    def test_effective_funds_fallback_uses_ny_fed_percent_units(self):
        def download(url,**kwargs):
            if 'fred.stlouisfed.org' in url:raise TimeoutError('network test')
            return update.json.dumps({'refRates':[{'type':'EFFR','effectiveDate':'2026-11-25','percentRate':3.88}]}).encode(),{'url':url,'sha256':'fixture'}
        with patch.object(update,'fetch',side_effect=download):
            _,values,source=update.load_rate('DFF',dt.date(2026,11,29))
        self.assertEqual(values[dt.date(2026,11,25)],3.88)
        self.assertIn('New York Fed',source['delivery'])

    def test_network_failure_retains_original_observation_and_retrieval_dates(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(update,'DATA',Path(folder)),patch.object(update,'fetch',side_effect=TimeoutError('network test')):
            cached={'series':{'DGS2':{'observations':[['2026-11-25',4.61]],'source':{'name':'DGS2','url':'https://fred.stlouisfed.org','retrieved_at':'2026-11-27T12:00:00Z','delivery':'FRED CSV'}}}}
            (Path(folder)/'macro-inputs.json').write_text(update.json.dumps(cached))
            _,values,source=update.load_rate('DGS2',dt.date(2026,11,29))
        self.assertTrue(source['retained'])
        self.assertEqual(source['retrieved_at'],'2026-11-27T12:00:00Z')
        self.assertEqual(max(values),dt.date(2026,11,25))


if __name__ == '__main__':
    unittest.main()
