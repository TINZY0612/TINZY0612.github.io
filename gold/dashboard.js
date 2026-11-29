/* Public snapshot renderer. This module never fetches licensed data or trades. */
'use strict';
const $ = id => document.getElementById(id);
const percent = (x, decimals = 1) => Number.isFinite(x) ? `${(x * 100).toFixed(decimals)}%` : 'Unavailable';
const points = x => Number.isFinite(x) ? `${x >= 0 ? '+' : ''}${x.toFixed(2)} pp` : 'Unavailable';
let state = null;
let signalReady = false;
const strategies = [
  {key:'mpv',name:'Momentum, policy and volatility',cagr:8.3,sharpe:.752,dd:-17.1,note:'The paper’s selected score rule. Its higher historical Sharpe comes with a lower compound return than buy and hold.'},
  {key:'mp',name:'Momentum and policy',cagr:8.2,sharpe:.721,dd:-17.0,note:'Combines the momentum and policy scores without volatility sizing.'},
  {key:'mv',name:'Momentum and volatility',cagr:9.7,sharpe:.688,dd:-27.0,note:'Trades the momentum score with historical volatility sizing.'},
  {key:'pv',name:'Policy and volatility',cagr:6.4,sharpe:.657,dd:-12.5,note:'Trades the policy score with historical volatility sizing.'},
  {key:'mr',name:'Momentum and official reserves forecasts',cagr:8.8,sharpe:.545,dd:-43.1,note:'Averages the two individual return forecasts. This differs from adding binary score signals.'},
  {key:'mi',name:'Momentum and inflation forecasts',cagr:8.9,sharpe:.554,dd:-43.1,note:'Averages the two individual return forecasts, then invests only when the average is positive.'},
  {key:'mean',name:'All five mean forecasts',cagr:9.4,sharpe:.589,dd:-41.5,note:'Averages five separately estimated return forecasts with equal weights.'},
  {key:'ols',name:'All five joint OLS',cagr:6.5,sharpe:.409,dd:-40.7,note:'Estimates all five predictors together using an expanding ordinary least squares regression.'},
  {key:'buyhold',name:'Buy and hold',cagr:11.2,sharpe:.627,dd:-44.6,note:'The fully invested gold benchmark over the same historical window.'}
];

function historical() {
  const option = strategies.find(s => s.key === $('strategy').value) || strategies[0];
  $('historical-sharpe').textContent = option.sharpe.toFixed(3);
  $('historical-return').textContent = option.cagr.toFixed(1) + '%';
  $('historical-drawdown').textContent = option.dd.toFixed(1) + '%';
  $('historical-note').textContent = option.note;
  for (const row of document.querySelectorAll('[data-strategy]')) row.classList.toggle('selected', row.dataset.strategy === option.key);
}

function position() {
  const value = $('current-allocation').value.trim();
  const output = $('position-result');
  if (!signalReady || !state?.official) {
    output.textContent = 'Waiting for a valid gold allocation.';
    return;
  }
  const current = Number(value);
  if (!value || !Number.isFinite(current) || current < 0 || current > 100) {
    output.textContent = 'Enter an allocation between 0% and 100%.';
    return;
  }
  const target = state.official.weight * 100;
  const gap = target - current;
  output.textContent = Math.abs(gap) < .05 ? 'Your allocation matches the displayed target to one decimal place.' :
    `${gap > 0 ? 'Below' : 'Above'} the model target by ${Math.abs(gap).toFixed(1)} percentage points.`;
}

function policyChart(rows) {
  const node = $('policy-chart');
  if (!Array.isArray(rows) || rows.length < 2) { node.textContent = 'Policy history is unavailable.'; return; }
  rows = rows.slice(-260);
  const width = 960, height = 300, pad = {l:65,r:20,t:24,b:44};
  const vals = rows.map(r => r.spread_pp).filter(Number.isFinite);
  if (vals.length !== rows.length) { node.textContent = 'Policy chart data failed validation.'; return; }
  let lo = Math.min(0,...vals), hi = Math.max(0,...vals);
  const margin = Math.max((hi-lo)*.15,.1); lo -= margin; hi += margin;
  const x = i => pad.l+i/(rows.length-1)*(width-pad.l-pad.r);
  const y = v => pad.t+(hi-v)/(hi-lo)*(height-pad.t-pad.b);
  const ticks = [lo, lo+(hi-lo)/2, hi];
  const line = rows.map((r,i) => `${i?'L':'M'}${x(i).toFixed(2)},${y(r.spread_pp).toFixed(2)}`).join(' ');
  const grid = ticks.map(v=>`<line x1="${pad.l}" y1="${y(v)}" x2="${width-pad.r}" y2="${y(v)}" stroke="#44473c" stroke-width="1"/><text x="${pad.l-12}" y="${y(v)+5}" text-anchor="end" fill="#b3afa2" font-size="14">${v.toFixed(2)}</text>`).join('');
  const dates = [0,Math.floor((rows.length-1)/2),rows.length-1].map((i,n)=>`<text x="${x(i)}" y="${height-12}" text-anchor="${n===0?'start':n===2?'end':'middle'}" fill="#b3afa2" font-size="14">${rows[i].date.slice(0,7)}</text>`).join('');
  // Values are validated numbers. Date strings come from ISO source parsing.
  node.innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-labelledby="policy-svg-title policy-svg-desc"><title id="policy-svg-title">Twenty-session two-year Treasury yield minus effective federal funds rate</title><desc id="policy-svg-desc">Percentage-point spread. A value below the dashed zero line gives the policy component a score of one. This is one input, not a complete buy signal.</desc>${grid}<line x1="${pad.l}" y1="${y(0)}" x2="${width-pad.r}" y2="${y(0)}" stroke="#ffb84d" stroke-dasharray="6 6"/><path d="${line}" fill="none" stroke="#58f0ff" stroke-width="2.8" vector-effect="non-scaling-stroke"/>${dates}</svg>`;
  const csv = 'date,spread_percentage_points\n'+rows.map(r=>`${r.date},${r.spread_pp.toFixed(6)}`).join('\n');
  if ($('policy-download').dataset.objectUrl) URL.revokeObjectURL($('policy-download').dataset.objectUrl);
  const url = URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));
  $('policy-download').href = url;
  $('policy-download').dataset.objectUrl = url;
  $('policy-download').hidden = false;
}

function render(data) {
  state = data;
  const generated = Date.parse(data.generated_at);
  const expired = !Number.isFinite(generated) || Date.now()-generated > 72*3600*1000 || generated > Date.now()+300000;
  const goldAge = data.preview ? Date.now()-Date.parse(data.preview.as_of+'T23:59:59Z') : Infinity;
  const monthMatches = data.official?.holding_month === new Date().toISOString().slice(0,7);
  const ready = data.gold_status === 'available' && data.official && data.preview && !expired && goldAge <= 5*86400000 && monthMatches;
  signalReady = Boolean(ready);
  const status = $('feed-status');
  status.dataset.expired = String(expired);
  status.textContent = expired ? 'Snapshot stale' : ready ? 'Signals available' : data.gold_status === 'stale' ? 'Gold data stale' : 'Gold feed pending';
  status.classList.toggle('ready',!!ready);
  $('monitor-title').textContent = ready ? 'Monthly model allocation' : 'Gold allocation unavailable';
  $('monitor-description').textContent = expired ? 'The published snapshot is over 72 hours old. Current calculations are withheld until refresh succeeds.' :
    data.gold_status==='available' && !monthMatches ? 'The next monthly decision is awaiting publication. Current allocation is withheld.' :
    data.gold_status==='available' && !ready ? 'Daily gold observations are stale. Current allocation is withheld.' : data.gold_message;
  $('updated-at').textContent = Number.isFinite(generated) ? new Date(generated).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}) : 'Unavailable';
  $('snapshot-link').href = 'data/snapshot.json';
  if (ready) {
    const official = data.official, preview = data.preview;
    $('official-weight').textContent = percent(official.weight);
    $('official-weight').classList.add('available');
    $('cash-weight').textContent = percent(official.cash_weight);
    $('official-date').textContent = official.as_of;
    $('holding-month').textContent = official.holding_month;
    $('preview-weight').textContent = percent(preview.weight);
    $('preview-date').textContent = preview.as_of;
    $('allocation-note').textContent = official.reconstructed_at_launch ? 'Reconstructed at launch from the last completed month. This is not a forecast recorded before that month began.' : 'Published monthly decision. A daily preview does not change this target.';
    $('momentum-value').textContent = preview.momentum_score.toFixed(1)+' / 1';
    $('momentum6').textContent = percent(preview.momentum6.excess_return,2)+' vs cash';
    $('momentum12').textContent = percent(preview.momentum12.excess_return,2)+' vs cash';
    $('volatility-value').textContent = percent(preview.volatility);
    $('volatility-multiplier').textContent = (data.risk_budget/preview.volatility).toFixed(2)+'×';
  } else {
    for (const id of ['official-weight','cash-weight','preview-weight','official-date','preview-date','holding-month','momentum-value','momentum6','momentum12','volatility-value','volatility-multiplier']) $(id).textContent = 'Unavailable';
    $('official-weight').classList.remove('available');
  }
  const gold = data.gold_source;
  $('gold-close').textContent = gold?.latest_close && !expired ? new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(gold.latest_close) : 'Unavailable';
  $('gold-close-date').textContent = gold?.as_of || 'Unavailable';
  $('gold-close-status').textContent = ready ? 'Completed provider daily close · USD per troy ounce' : 'Historical close only while the feed is unavailable or stale';
  $('forward-note').textContent = data.forward_start ? `Dated signal calculations began ${data.forward_start}. ${data.forward_observations} daily record${data.forward_observations===1?'':'s'} retained. These are model observations, not executed trades or investment returns. The historical backtest below remains separate.` : 'No live gold performance record exists yet. The chart below is the paper’s historical backtest.';
  const p = ready ? data.preview.policy : data.policy;
  if (p && !expired) {
    $('policy-value').textContent = p.score ? 'Supports exposure' : 'No policy support';
    $('policy-value').classList.toggle('accent',!!p.score);
    $('policy-spread').textContent = points(p.spread_pp);
    $('policy-dates').textContent = `Observations through ${p.as_of}. Prior-business-day cutoff ${p.rate_cutoff}.`;
    $('policy-score').textContent = p.score+' / 1';
  } else {
    $('policy-value').textContent = 'Unavailable';
    $('policy-value').classList.remove('accent');
    $('policy-spread').textContent = 'Unavailable';
    $('policy-score').textContent = 'Unavailable';
    $('policy-dates').textContent = 'Policy input is missing or the snapshot is stale.';
  }
  const c = data.inflation;
  $('inflation-value').textContent = c && !expired ? percent(c.annual_rate) : 'Unavailable';
  $('inflation-acceleration').textContent = c && !expired ? points(c.acceleration*100) : 'Unavailable';
  $('inflation-date').textContent = c ? `Comparable CPI month ${c.reference_month}. ${c.status==='stale'?'Source is stale. ':''}${c.comparison_gap ? `The latest index is for ${c.latest_index_reference}, but its required comparison history is incomplete. ` : ''}Current vintage. Missing months are not interpolated.` : 'CPI data are unavailable.';
  $('inflation-state').textContent = c?.status === 'stale' || expired ? 'Stale context' : 'Research context';
  $('reserves-value').textContent = 'Not connected';
  policyChart(data.policy_history);
  $('policy-chart-status').textContent = expired ? 'Historical context only. Snapshot is stale.' : `Historical policy component. Latest panel observation: ${p?.as_of || 'unavailable'}.`;
  $('source-status').textContent = data.warnings?.length ? data.warnings.join('. ')+'.' : `Gold and macro refresh checks passed. Model version ${data.model_version}.`;
  position();
}

async function load() {
  const button = $('reload');
  button.disabled = true;
  $('refresh-message').textContent = 'Loading the published snapshot…';
  try {
    const response = await fetch('data/snapshot.json?t='+Date.now(),{cache:'no-store'});
    if (!response.ok) throw new Error('Snapshot not found');
    const data = await response.json();
    if (data.schema !== 'ziyik.gold-monitor/v1' || data.model_version !== 'gold-goldprice-v1') throw new Error('Snapshot version is unsupported');
    render(data);
    $('refresh-message').textContent = 'Published snapshot loaded. Source dates are shown with each reading.';
  } catch (error) {
    state = null;
    signalReady = false;
    $('feed-status').textContent = 'Snapshot unavailable';
    $('feed-status').classList.remove('ready');
    $('monitor-title').textContent = 'Gold allocation unavailable';
    $('monitor-description').textContent = 'The published snapshot could not be loaded. No current allocation is available.';
    for (const id of ['official-weight','cash-weight','preview-weight','official-date','preview-date','holding-month','momentum-value','momentum6','momentum12','volatility-value','volatility-multiplier','policy-value','policy-spread','policy-score','inflation-value','inflation-acceleration']) $(id).textContent = 'Unavailable';
    $('official-weight').classList.remove('available');
    $('gold-close').textContent = 'Unavailable';
    $('policy-chart-status').textContent = 'Historical context only. The snapshot could not be reloaded.';
    $('refresh-message').textContent = 'Snapshot unavailable. Try reloading later.';
    position();
  } finally { button.disabled = false; }
}

$('strategy').addEventListener('change',historical);
$('current-allocation').addEventListener('input',position);
$('reload').addEventListener('click',load);
historical();
load();
setInterval(() => { if (state) render(state); }, 15*60*1000);
