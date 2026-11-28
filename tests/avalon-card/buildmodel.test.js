// Node test for buildModel(). Run from the repo root:  node tests/avalon-card/buildmodel.test.js
// No dependencies, no HA, no network. Exit code 0 = every door green.
'use strict';
const assert = require('assert');
const path = require('path');
const { fixtures: F } = require('./fixtures.js');
const card = require(path.join(__dirname, '..', '..', 'www', 'avalon-card', 'avalon-card.js'));
const { buildModel } = card;

let doors = 0, failed = 0;
const pending = [];
function door(name, fn) {
  doors++;
  const bad = (e) => { failed++; console.log('FAIL ' + name + '\n       ' + String(e.message).split('\n').join('\n       ')); };
  try {
    const r = fn();
    if (r && typeof r.then === 'function') pending.push(r.then(() => console.log('ok   ' + name), bad));
    else console.log('ok   ' + name);
  } catch (e) { bad(e); }
}

const text = (m) => m.rows.map((r) => r.text);
const DASH = '–';
const NM = 'not measured';

// ---------- 1. the three menu14 cards
door('winter: rows, centre, sentence as drawn', () => {
  const m = buildModel(F.winter.input);
  assert.strictEqual(m.state, 'ok');
  assert.deepStrictEqual(text(m), ['0%', '0%', '38%', '62%', '100%', '6 of 24']);
  assert.deepStrictEqual(m.rows.map((r) => r.label), ['Solar', 'Battery', 'Grid (renewable)', 'Grid (not renewable)', 'Heat', 'Hours mined']);
  assert.strictEqual(m.kwhText, '2.6 kWh used');
  assert.strictEqual(m.centre.text, '21.5c');
  assert.strictEqual(m.centre.sub, 'avg c/kWh');
  assert.strictEqual(m.sentence, '38% renewable, at 21.5c a kWh, over 6 hours of mining.');
});
door('cloudy: average 6.4c (solar and battery at 0c), 69% renewable', () => {
  const m = buildModel(F.cloudy.input);
  assert.deepStrictEqual(text(m), ['45%', '10%', '14%', '31%', '0%', '7.3 of 24']);
  assert.strictEqual(m.centre.text, '6.4c');
  assert.strictEqual(m.sentence, '69% renewable, at 6.4c a kWh, over 7.3 hours of mining.');
  assert.strictEqual(m.kwhText, '3.1 kWh used');
});
door('sunny: average 0.2c, 97% renewable', () => {
  const m = buildModel(F.sunny.input);
  assert.deepStrictEqual(text(m), ['90%', '6%', '1%', '3%', '0%', '7.3 of 24']);
  assert.strictEqual(m.centre.text, '0.2c');
  assert.strictEqual(m.sentence, '97% renewable, at 0.2c a kWh, over 7.3 hours of mining.');
});
door('ring slices run clockwise solar, battery, renewable grid, other grid and close to 1', () => {
  const m = buildModel(F.cloudy.input);
  assert.strictEqual(m.ring.kind, 'ok');
  assert.deepStrictEqual(m.ring.slices.map((s) => s.id), ['solar', 'battery', 'grid_renewable', 'grid_other']);
  assert.strictEqual(m.ring.slices[0].from, 0);
  for (let i = 1; i < 4; i++) assert.ok(Math.abs(m.ring.slices[i].from - m.ring.slices[i - 1].to) < 1e-9);
  assert.ok(Math.abs(m.ring.slices[3].to - 1) < 1e-9);
  assert.ok(Math.abs(m.ring.hours - 7.3 / 24) < 1e-9);
  assert.strictEqual(m.ring.heat, 0);
});
door('bars: Amber $/kWh becomes cents (0.142 $ -> 14.2c) and mined hours sum to the day', () => {
  const m = buildModel(F.cloudy.input);
  assert.strictEqual(m.chart.kind, 'bars');
  assert.strictEqual(m.chart.bars.length, 24);
  assert.strictEqual(m.chart.bars[13].cents, 11);       // C_PRICE[13] = 11c, fixture holds 0.11
  assert.strictEqual(m.chart.bars[7].cents, 38);
  const mined = m.chart.bars.reduce((s, b) => s + b.mined, 0);
  assert.ok(Math.abs(mined - 7.3) < 1e-9, 'mined ' + mined);
  assert.strictEqual('hint' in m.chart, false);
  assert.strictEqual(m.chart.paidText, 'average 6.4c');
  assert.strictEqual(m.chart.highest.text, 'highest 46c');
  assert.strictEqual(m.chart.lowest.text, 'lowest 11c');
});
door('cost counter is cents, price series is dollars: no double conversion', () => {
  const m = buildModel(F.winter.input);
  assert.strictEqual(F.winter.input.today.hourly[0].price, 0.21);   // dollars in
  assert.strictEqual(m.chart.bars[0].cents, 21);                    // cents out
  assert.strictEqual(m.centre.text, '21.5c');                       // counter already cents
});

// ---------- 2. not measured (menu14)
door('not measured: four rows say not measured, heat/hours real, ring dashed, centre dash', () => {
  const m = buildModel(F.not_measured.input);
  assert.deepStrictEqual(text(m), [NM, NM, NM, NM, '0%', '7.3 of 24']);
  assert.deepStrictEqual(m.rows.slice(0, 4).map((r) => r.kind), ['nm', 'nm', 'nm', 'nm']);
  assert.strictEqual(m.ring.kind, 'nm');
  assert.deepStrictEqual(m.ring.slices, []);
  assert.ok(Math.abs(m.ring.hours - 7.3 / 24) < 1e-9);
  assert.strictEqual(m.centre.text, DASH);
  assert.strictEqual(m.centre.dim, true);
  assert.strictEqual(m.kwhText, '3.1 kWh used');
  assert.strictEqual(m.sentence, '7.3 hours of mining on 3.1 kWh. Power source and price are not measured yet.');
});
door('not measured: chart is the plain 24 hour strip, no note', () => {
  const m = buildModel(F.not_measured.input);
  assert.strictEqual(m.chart.kind, 'strip');
  assert.strictEqual('hint' in m.chart, false);
  assert.strictEqual(m.chart.note, null);
  assert.strictEqual(m.chart.paid, null);
});
door('not measured: week days read as dashed outlines with the hours ring, then dots', () => {
  const m = buildModel(F.not_measured.input);
  assert.deepStrictEqual(m.week.map((d) => d.label), ['M', 'T', 'W', 'T', 'F', 'S', 'S']);
  assert.deepStrictEqual(m.week.map((d) => d.ring && d.ring.kind), ['nm', 'nm', 'nm', null, null, null, null]);
  assert.deepStrictEqual(m.week.map((d) => d.future), [false, false, false, true, true, true, true]);
  assert.deepStrictEqual(m.week.map((d) => d.today), [false, false, true, false, false, false, false]);
});

// ---------- 3. off day and price-only-missing (menu15)
door('off day: dashes not 0%, "0 of 24", "0 kWh used", centre dash, sentence', () => {
  const m = buildModel(F.off_day.input);
  assert.strictEqual(m.state, 'off');
  assert.deepStrictEqual(text(m), [DASH, DASH, DASH, DASH, DASH, '0 of 24']);
  assert.deepStrictEqual(m.rows.slice(0, 5).map((r) => r.kind), ['dash', 'dash', 'dash', 'dash', 'dash']);
  assert.strictEqual(m.kwhText, '0 kWh used');
  assert.strictEqual(m.centre.text, DASH);
  assert.strictEqual(m.sentence, 'The miner did not run today.');
});
door('off day: empty solid track (not dashed), no heat arc, no hours arc; price bars grey, no average level', () => {
  const m = buildModel(F.off_day.input);
  assert.strictEqual(m.ring.kind, 'off');
  assert.deepStrictEqual(m.ring.slices, []);
  assert.strictEqual(m.ring.heat, 0);
  assert.strictEqual(m.ring.hours, 0);
  assert.strictEqual(m.chart.kind, 'bars');
  assert.strictEqual('hint' in m.chart, false);
  assert.strictEqual(m.chart.paid, null);
  assert.strictEqual(m.chart.paidText, null);
  assert.ok(m.chart.bars.every((b) => b.mined === 0));
  assert.strictEqual(m.chart.lowest.text, 'lowest 12c');
  assert.strictEqual(m.chart.highest.text, 'highest 34c');
});
door('off day in the week reads as empty tracks, not as not measured and not as a dot', () => {
  const m = buildModel(F.off_day.input);
  assert.strictEqual(m.week[2].ring.kind, 'off');
  assert.strictEqual(m.week[2].future, false);
});
door('price missing: percentages as normal, centre dash, strip with no note, sentence', () => {
  const m = buildModel(F.price_missing.input);
  assert.deepStrictEqual(text(m), ['45%', '10%', '14%', '31%', '0%', '7.3 of 24']);
  assert.strictEqual(m.ring.kind, 'ok');
  assert.strictEqual(m.centre.text, DASH);
  assert.strictEqual(m.centre.dim, true);
  assert.strictEqual(m.chart.kind, 'strip');
  assert.strictEqual(m.chart.note, null);
  assert.strictEqual(m.sentence, '69% renewable, over 7.3 hours of mining. Price is not measured yet.');
});

// ---------- 4. ruled in words
door('renewables % missing: grid rows not measured, solar/battery keep figures, grid is one dashed arc, sentence leaves out renewable', () => {
  const m = buildModel(F.renewables_missing.input);
  assert.deepStrictEqual(text(m), ['45%', '10%', NM, NM, '0%', '7.3 of 24']);
  assert.deepStrictEqual(m.rows.slice(0, 4).map((r) => r.kind), ['pct', 'pct', 'nm', 'nm']);
  assert.strictEqual(m.ring.kind, 'ren_missing');
  assert.deepStrictEqual(m.ring.slices.map((s) => [s.id, !!s.dashed]), [['solar', false], ['battery', false], ['grid', true]]);
  assert.ok(Math.abs(m.ring.slices[2].to - 1) < 1e-9);
  assert.strictEqual(m.centre.text, '6.4c');                       // price unchanged
  assert.strictEqual(m.sentence, 'Average 6.4c a kWh, over 7.3 hours of mining.');
  assert.ok(!/renewable/.test(m.sentence));
});
door('negative-price day: centre keeps its minus sign, bars below zero, average level below zero', () => {
  const m = buildModel(F.negative_price.input);
  assert.strictEqual(m.centre.text, '-2.1c');
  assert.strictEqual(m.chart.paid, -2.1);
  assert.strictEqual(m.chart.paidText, 'average -2.1c');
  assert.strictEqual(m.chart.lowest.cents, -6);
  assert.strictEqual(m.chart.lowest.text, 'lowest -6c');
  assert.ok(m.chart.bars.some((b) => b.cents < 0));
  assert.ok(m.chart.lo <= -6, 'axis reaches below the lowest bar: ' + m.chart.lo);
  assert.ok(m.chart.ticks.indexOf(0) >= 0);
  assert.strictEqual(m.sentence, '69% renewable, at -2.1c a kWh, over 7.3 hours of mining.');
});
door('render: the average line is white over a navy edge, dashes aligned', () => {
  const dashed = (svg) => (svg.match(/<line [^>]*stroke-dasharray="5 4"[^>]*>/g) || []);
  const g = (tag, a) => new RegExp(' ' + a + '="([^"]+)"').exec(tag)[1];
  const L = dashed(card.render(buildModel(F.cloudy.input)));
  assert.strictEqual(L.length, 2, 'edge line and white line');
  assert.strictEqual(g(L[0], 'stroke'), '#0a1224');
  assert.strictEqual(g(L[0], 'stroke-width'), '3.5');
  assert.strictEqual(g(L[1], 'stroke'), '#ffffff');
  assert.strictEqual(g(L[1], 'stroke-width'), '1.5');
  ['x1', 'y1', 'x2', 'y2', 'stroke-dasharray'].forEach((a) => assert.strictEqual(g(L[0], a), g(L[1], a), a));
  assert.strictEqual(dashed(card.render(buildModel(F.off_day.input))).length, 0, 'off day draws neither line');
});

// ---------- 5. mixed day, 5% as a config value
door('mixed day at exactly 5% unattributed reads as measured', () => {
  const m = buildModel(F.mixed_at_limit.input);
  assert.strictEqual(m.ring.kind, 'ok');
  assert.ok(m.rows.slice(0, 4).every((r) => r.kind === 'pct'));
});
door('mixed day over 5% unattributed reads not measured', () => {
  const m = buildModel(F.mixed_over_limit.input);
  assert.strictEqual(m.ring.kind, 'nm');
  assert.ok(m.rows.slice(0, 4).every((r) => r.kind === 'nm'));
  assert.strictEqual(m.centre.text, DASH);
});
door('the 5% is config: 10% threshold turns the 6% day back to measured; 1% turns the 5% day to not measured', () => {
  assert.strictEqual(buildModel(F.mixed_over_limit.input, { nm_threshold: 0.10 }).ring.kind, 'ok');
  assert.strictEqual(buildModel(F.mixed_at_limit.input, { nm_threshold: 0.01 }).ring.kind, 'nm');
});
door('default threshold is 0.05', () => {
  assert.strictEqual(card.DEFAULTS.nm_threshold, 0.05);
});

// ---------- 6. week with days to come
door('Monday: six dots, today first', () => {
  const m = buildModel(F.week_all_to_come.input);
  assert.deepStrictEqual(m.week.map((d) => d.future), [false, true, true, true, true, true, true]);
  assert.ok(m.week.slice(1).every((d) => d.ring === null));
  assert.strictEqual(m.week[0].today, true);
  assert.strictEqual(m.week[0].ring.kind, 'ok');
});
door('Sunday: no dots; a past day with no figures is an unavailable ring, not a dot', () => {
  const m = buildModel(F.week_complete.input);
  assert.ok(m.week.every((d) => d.future === false));
  assert.strictEqual(m.week[0].ring.kind, 'unavailable');
  assert.strictEqual(m.week[6].today, true);
});
door('winter week: Monday ring carries its heat sliver and hours', () => {
  const m = buildModel(F.winter.input);
  assert.strictEqual(m.week[0].ring.kind, 'ok');
  assert.ok(Math.abs(m.week[0].ring.heat - 0.82) < 1e-9);
  assert.ok(Math.abs(m.week[0].ring.hours - 0.2) < 1e-9);
});

// ---------- 7. read-only, honest about junk
door('no figures at all: unavailable state, no throw, no invented numbers', () => {
  const m = buildModel({ todayIndex: 0, today: null, week: [] });
  assert.strictEqual(m.state, 'unavailable');
  assert.strictEqual(m.centre.text, DASH);
  assert.ok(m.rows.every((r) => r.text === NM || r.text === DASH));
});
door('buildModel is pure: same input twice, deep-equal output, input not mutated', () => {
  const before = JSON.stringify(F.cloudy.input);
  const a = buildModel(F.cloudy.input), b = buildModel(F.cloudy.input);
  assert.deepStrictEqual(a, b);
  assert.strictEqual(JSON.stringify(F.cloudy.input), before);
});
door('every fixture builds a model with a six-row key, a 24-bar or strip chart, and seven week cells', () => {
  Object.keys(F).forEach((k) => {
    const m = buildModel(F[k].input);
    assert.strictEqual(m.rows.length, 6, k);
    assert.ok(m.chart.kind === 'bars' || m.chart.kind === 'strip', k);
    assert.strictEqual(m.chart.bars.length, 24, k);
    assert.strictEqual(m.week.length, 7, k);
  });
});

// ---------- 8. statistics in (adapter + call shape), HA 2026.11.3
const { statsToInput, loadInput, COUNTERS } = card;
const NOW = new Date(2026, 10, 25, 15, 0, 0);      // Wednesday 25/11/2026, local
const H = (day, hour) => new Date(2026, 10, day, hour, 0, 0).getTime();   // epoch ms, as HA sends start
const PFX = 'sensor.avalon_display_';

door('call shape: two recorder/statistics_during_period calls, hour period, change for counters, mean for price', () => {
  const calls = [];
  const hass = { callWS: (m) => { calls.push(m); return Promise.resolve({}); } };
  return loadInput(hass, {}, NOW).then(() => {
    assert.strictEqual(calls.length, 2);
    calls.forEach((c) => { assert.strictEqual(c.type, 'recorder/statistics_during_period'); assert.strictEqual(c.period, 'hour'); });
    assert.deepStrictEqual(calls[0].types, ['change']);
    assert.deepStrictEqual(calls[0].statistic_ids, COUNTERS.map((n) => PFX + n));
    assert.deepStrictEqual(calls[1].types, ['mean']);
    assert.deepStrictEqual(calls[1].statistic_ids, ['sensor.amber_haberfield_general_price']);
    assert.strictEqual(new Date(calls[0].start_time).getTime(), new Date(2026, 10, 23).getTime(), 'starts Monday 00:00');
  });
});
door('Amber $0.20/kWh mean for an hour draws a 20c bar; -$0.02 draws -2c', () => {
  const price = { 'sensor.amber_haberfield_general_price': [{ start: H(25, 10), mean: 0.2 }, { start: H(25, 11), mean: -0.02 }] };
  const counters = {};
  counters[PFX + 'kwh'] = [{ start: H(25, 10), change: 0.8 }];
  counters[PFX + 'hours'] = [{ start: H(25, 10), change: 1 }];
  const input = statsToInput(counters, price, {}, NOW);
  assert.strictEqual(input.todayIndex, 2);
  assert.strictEqual(input.today.hourly[10].price, 0.2);
  assert.strictEqual(input.today.hourly[10].mined, 1);
  const bars = buildModel(input).chart.bars;
  assert.ok(Math.abs(bars[10].cents - 20) < 1e-9, 'bar 10 cents ' + bars[10].cents);
  assert.ok(Math.abs(bars[11].cents + 2) < 1e-9, 'bar 11 cents ' + bars[11].cents);
});
door('hourly rows add up into days; a day with no rows is null, a counter with no rows is null (never a zero)', () => {
  const counters = {};
  counters[PFX + 'kwh'] = [{ start: H(23, 9), change: 0.5 }, { start: H(23, 10), change: 0.7 }, { start: H(25, 9), change: 0.4 }];
  const input = statsToInput(counters, {}, {}, NOW);
  assert.ok(Math.abs(input.week[0].kwh - 1.2) < 1e-9, 'Monday 1.2 kWh');
  assert.strictEqual(input.week[1], null);
  assert.ok(Math.abs(input.today.kwh - 0.4) < 1e-9);
  assert.strictEqual(input.today.solar_kwh, null);
});
door('row starts as ISO strings read the same as epoch ms', () => {
  const counters = {};
  counters[PFX + 'kwh'] = [{ start: new Date(H(25, 9)).toISOString(), change: 0.4 }];
  assert.ok(Math.abs(statsToInput(counters, {}, {}, NOW).today.kwh - 0.4) < 1e-9);
});
door('config overrides the entity prefix and the price entity', () => {
  const counters = { 'sensor.x_kwh': [{ start: H(25, 9), change: 2 }] };
  const price = { 'sensor.p': [{ start: H(25, 9), mean: 0.1 }] };
  const i = statsToInput(counters, price, { entity_prefix: 'sensor.x_', price_entity: 'sensor.p' }, NOW);
  assert.strictEqual(i.today.kwh, 2);
  assert.strictEqual(i.today.hourly[9].price, 0.1);
});
door('a failed statistics call rejects, so the element draws unavailable instead of a guess', () => {
  const hass = { callWS: () => Promise.reject(new Error('no')) };
  return loadInput(hass, {}, NOW).then(() => { throw new Error('should reject'); }, () => {});
});

// ---------- 9. refresh never wedges (Uncle should-fix 1)
door('a throw while drawing clears busy and draws unavailable; the next window loads again', () => {
  const { refresh } = card;
  let loads = 0, draws = [], throwOnce = true;
  const hass = { callWS: () => { loads++; return Promise.resolve({}); } };
  const draw = (model) => { draws.push(model.state); if (throwOnce) { throwOnce = false; throw new Error('render blew up'); } };
  const ctl = { _cfg: {}, _last: 0, _busy: false };
  const t0 = NOW.getTime();
  return refresh(ctl, hass, draw, t0).then(() => {
    assert.strictEqual(ctl._busy, false, 'busy cleared after a throw');
    assert.strictEqual(loads, 2);   // two calls = one load
    assert.strictEqual(refresh(ctl, hass, draw, t0 + 60000), null, 'inside 5 minutes: no reload');
    return refresh(ctl, hass, draw, t0 + 5 * 60000 + 1);
  }).then(() => {
    assert.strictEqual(loads, 4, 'second window loaded again');
    assert.strictEqual(draws.length, 3, 'drew: failed draw, unavailable draw, second window');
    assert.strictEqual(draws[1], 'unavailable');
  });
});
door('unavailable draw marks the real weekday, not Monday', () => {
  const { refresh } = card;
  const hass = { callWS: () => Promise.reject(new Error('no')) };
  const seen = [];
  return refresh({ _cfg: {}, _last: 0, _busy: false }, hass, (m) => seen.push(m), NOW.getTime()).then(() => {
    assert.strictEqual(seen.length, 1);
    assert.strictEqual(seen[0].state, 'unavailable');
    assert.deepStrictEqual(seen[0].week.map((d) => d.today), [false, false, true, false, false, false, false]);
  });
});

// ---------- 10. price section wording and both meters (P17 items 2 and 4)
const render = card.render;
const withPower = (input, power) => Object.assign({}, input, { power: power });
const usedLines = (m) => (render(m).match(/<p class="used">[^<]*<\/p>/g) || []).map((x) => x.replace(/<\/?p[^>]*>/g, ''));

door('price missing: the price section is grey bars and nothing else - no note, no not measured, no error', () => {
  const s = render(buildModel(F.price_missing.input));
  const i = s.indexOf('Price today'), j = s.indexOf('This week', i);
  assert.ok(i > 0 && j > i, 'price section located');
  const block = s.slice(i, j);
  assert.ok(block.indexOf('class="note"') < 0, 'no note element in the price section');
  assert.ok(!/not measured/i.test(block), 'no not measured in the price section');
  assert.ok(!/error/i.test(block), 'no error in the price section');
  assert.ok(block.indexOf('<svg') >= 0, 'the hour bars still draw');
  assert.ok(/Price is not measured yet\./.test(s), 'the Today sentence still carries the off fact, outside this block');
});

door('power: both meters draw on one line, whole watts, miner first', () => {
  assert.deepStrictEqual(usedLines(buildModel(withPower(F.winter.input, { miner: 3250.4, plug: 3179.6 }))),
    ['2.6 kWh used', 'Miner 3250 W · Plug 3180 W']);
});
door('power: plug missing draws the miner figure alone, no descriptor', () => {
  assert.deepStrictEqual(usedLines(buildModel(withPower(F.winter.input, { miner: 3250, plug: null }))),
    ['2.6 kWh used', 'Miner 3250 W']);
});
door('power: miner missing and the plug readable draws the plug alone', () => {
  assert.deepStrictEqual(usedLines(buildModel(withPower(F.winter.input, { miner: null, plug: 3180 }))),
    ['2.6 kWh used', 'Plug 3180 W']);
});
door('power: the two disagreeing are drawn as read, no mismatch word anywhere', () => {
  const m = buildModel(withPower(F.winter.input, { miner: 3250, plug: 2900 }));
  assert.deepStrictEqual(usedLines(m), ['2.6 kWh used', 'Miner 3250 W · Plug 2900 W']);
  assert.ok(!/mismatch|disagree/i.test(render(m)), 'no mismatch or disagree wording on the card');
});
door('power: neither readable draws no power line at all', () => {
  assert.deepStrictEqual(usedLines(buildModel(withPower(F.winter.input, { miner: null, plug: null }))), ['2.6 kWh used']);
  assert.deepStrictEqual(usedLines(buildModel(F.winter.input)), ['2.6 kWh used']);   // no power on the input at all
});
door('power: loadInput reads live states - unavailable/unknown/blank are null, 3250.0 is 3250, entities config-overridable', () => {
  const stub = (states) => ({ states: states, callWS: () => Promise.resolve({}) });
  const A = stub({ 'sensor.avalon_power_draw': { state: '3250.0' }, 'sensor.smart_wi_fi_plug_power': { state: 'unavailable' } });
  const B = stub({ 'sensor.avalon_power_draw': { state: 'unknown' }, 'sensor.smart_wi_fi_plug_power': { state: '' } });
  const C = stub({ 'sensor.x': { state: '12' }, 'sensor.y': { state: 'nope' } });
  return loadInput(A, {}, NOW).then((i) => {
    assert.deepStrictEqual(i.power, { miner: 3250, plug: null });
    assert.strictEqual(buildModel(i).power.miner, 3250, 'copied onto the model');
    return loadInput(B, {}, NOW);
  }).then((i) => {
    assert.deepStrictEqual(i.power, { miner: null, plug: null });
    return loadInput({ callWS: () => Promise.resolve({}) }, {}, NOW);
  }).then((i) => {
    assert.deepStrictEqual(i.power, { miner: null, plug: null }, 'a hass with no .states reads null, not a throw');
    return loadInput(C, { miner_power_entity: 'sensor.x', plug_power_entity: 'sensor.y' }, NOW);
  }).then((i) => {
    assert.deepStrictEqual(i.power, { miner: 12, plug: null }, 'entities are config-overridable');
  });
});

// ---------- 10. silver source bars: each mined hour's bar splits by that hour's own counters
function hourInput(parts, price) {
  const counters = {}, pr = {};
  Object.keys(parts).forEach((k) => { counters[PFX + k] = [{ start: H(25, 10), change: parts[k] }]; });
  pr['sensor.amber_haberfield_general_price'] = [{ start: H(25, 10), mean: price === undefined ? 0.2 : price }, { start: H(25, 11), mean: 0.2 }];
  return statsToInput(counters, pr, {}, NOW);
}
const FULL = { kwh: 1, hours: 1, solar_kwh: 0.4, battery_kwh: 0.2, grid_ren_kwh: 0.1, grid_other_kwh: 0.3, grid_unsplit_kwh: 0, unattributed_kwh: 0, cost_cents: 20, cost_unknown_kwh: 0 };
door('bar split: an hour with all sources gets its slices bottom to top, solar, battery, grid renewable, grid not', () => {
  const b = buildModel(hourInput(FULL)).chart.bars[10];
  assert.deepStrictEqual(b.split.map((s) => s.id), ['solar', 'battery', 'grid_renewable', 'grid_other']);
  assert.deepStrictEqual(b.split.map((s) => Math.round(s.share * 100)), [40, 20, 10, 30]);
  assert.ok(Math.abs(b.split.reduce((t, s) => t + s.share, 0) - 1) < 1e-9);
});
door('bar split: an hour with no row, or no kWh, has no split (plain purple, unmined stays grey)', () => {
  const bars = buildModel(hourInput(FULL)).chart.bars;
  assert.strictEqual(bars[11].split, null, 'hour with a price and no counters');
  assert.strictEqual(bars[3].split, null);
  const z = buildModel(hourInput({ kwh: 0, hours: 1, solar_kwh: 0, battery_kwh: 0, grid_ren_kwh: 0, grid_other_kwh: 0 })).chart.bars[10];
  assert.strictEqual(z.split, null);
});
door('bar split: more than 5% unattributed in the hour = no split; exactly 5% still splits', () => {
  const over = Object.assign({}, FULL, { unattributed_kwh: 0.06, solar_kwh: 0.34 });
  assert.strictEqual(buildModel(hourInput(over)).chart.bars[10].split, null);
  const edge = Object.assign({}, FULL, { unattributed_kwh: 0.05, solar_kwh: 0.35 });
  assert.ok(buildModel(hourInput(edge)).chart.bars[10].split, '5% sits on the line and splits, as the ring does');
});
door('bar split: more than 5% grid unsplit = one dashed grid block after solar and battery', () => {
  const p = Object.assign({}, FULL, { grid_ren_kwh: 0.05, grid_other_kwh: 0.15, grid_unsplit_kwh: 0.2 });
  const s = buildModel(hourInput(p)).chart.bars[10].split;
  assert.deepStrictEqual(s.map((x) => x.id), ['solar', 'battery', 'grid']);
  assert.strictEqual(s[2].dashed, true);
  assert.ok(Math.abs(s[2].share - 0.4) < 1e-9);
});
door('bar split: a source counter the hour has no row for = no split (never a guessed zero)', () => {
  const p = Object.assign({}, FULL); delete p.battery_kwh;
  assert.strictEqual(buildModel(hourInput(p)).chart.bars[10].split, null);
});
const rectsOf = (svg, fill) => (svg.match(new RegExp('<rect [^>]*fill="' + fill + '"[^>]*>', 'g')) || []);
const attr = (tag, a) => parseFloat(new RegExp(' ' + a + '="([-0-9.]+)"').exec(tag)[1]);
door('render: a split hour draws four stacked rects, solar lowest; silver replaces the old grey; no split draws purple', () => {
  const svg = render(buildModel(hourInput(FULL)));
  const solar = rectsOf(svg, '#f0a030').filter((t) => attr(t, 'width') < 20 && attr(t, 'height') > 3);
  const batt = rectsOf(svg, '#30e0e8'), ren = rectsOf(svg, '#50dc8c'), oth = rectsOf(svg, '#b4bfd0');
  const barRect = (list) => list.filter((t) => attr(t, 'x') === attr(solar[0], 'x') && !/rx=/.test(t))[0];
  const [a, b, c, d] = [solar[0], barRect(batt), barRect(ren), barRect(oth)];
  assert.ok(a && b && c && d, 'four slice rects in the hour-10 column');
  assert.ok(attr(a, 'y') > attr(b, 'y') && attr(b, 'y') > attr(c, 'y') && attr(c, 'y') > attr(d, 'y'), 'solar sits lowest');
  assert.ok(Math.abs(attr(a, 'y') + attr(a, 'height') - (attr(d, 'y') + attr(d, 'height') + attr(a, 'height') + attr(b, 'height') + attr(c, 'height'))) < 0.5, 'slices are contiguous');
  assert.ok(svg.indexOf('#7a8699') === -1, 'old not-renewable grey is gone from the drawn card');
  const bad = Object.assign({}, FULL, { unattributed_kwh: 0.5 });
  const cs = {};   // hour 10 is 50% unattributed, but a clean 19 kWh hour keeps the whole day under the 5% line, so the bars still draw
  Object.keys(bad).forEach((k) => { cs[PFX + k] = [{ start: H(25, 10), change: bad[k] }, { start: H(25, 12), change: { kwh: 19, hours: 1, solar_kwh: 19, cost_cents: 0 }[k] || 0 }]; });
  const plain = render(buildModel(statsToInput(cs, { 'sensor.amber_haberfield_general_price': [{ start: H(25, 10), mean: 0.2 }, { start: H(25, 12), mean: 0.2 }] }, {}, NOW)));
  assert.ok(/rx="1.5" fill="#a78bfa"/.test(plain), 'over 5% unattributed draws plain purple');
});
door('render: dashed grid hour draws a dashed stroke; an unmined hour keeps the grey price bar only', () => {
  const p = Object.assign({}, FULL, { grid_ren_kwh: 0.05, grid_other_kwh: 0.15, grid_unsplit_kwh: 0.2 });
  const svg = render(buildModel(hourInput(p)));
  assert.ok(/stroke-dasharray="3 2"/.test(svg));
  const noMine = render(buildModel(hourInput({ kwh: 1, solar_kwh: 1, battery_kwh: 0, grid_ren_kwh: 0, grid_other_kwh: 0 })));
  assert.strictEqual(rectsOf(noMine, '#f0a030').filter((t) => attr(t, 'width') < 20).length, 0, 'hours 0 = not mined = no coloured bar');
});

door('render: a negative-price split hour stacks down from the zero line: solar, battery, grid renewable, grid not, no gaps', () => {
  const m = buildModel(hourInput(FULL, -0.05));
  assert.strictEqual(m.chart.bars[10].cents, -5, 'hour 10 is -5c');
  assert.deepStrictEqual(m.chart.bars[10].split.map((s) => s.id), ['solar', 'battery', 'grid_renewable', 'grid_other']);
  const svg = render(m);
  const solar = rectsOf(svg, '#f0a030').filter((t) => attr(t, 'width') < 20 && attr(t, 'height') > 3);
  const batt = rectsOf(svg, '#30e0e8'), ren = rectsOf(svg, '#50dc8c'), oth = rectsOf(svg, '#b4bfd0');
  const barRect = (list) => list.filter((t) => attr(t, 'x') === attr(solar[0], 'x') && !/rx=/.test(t))[0];
  const [a, b, c, d] = [solar[0], barRect(batt), barRect(ren), barRect(oth)];
  assert.ok(a && b && c && d, 'four slice rects in the hour-10 column');
  const grey = rectsOf(svg, '#566275').filter((t) => Math.abs(attr(t, 'x') - attr(a, 'x')) < 0.01)[0];
  assert.ok(grey, 'grey price rect in the hour-10 column');
  const near = (x, y) => Math.abs(x - y) < 0.5;
  assert.ok(near(attr(a, 'y'), attr(grey, 'y')), 'solar top sits on the zero line (the grey rect top on a negative hour)');
  assert.ok(attr(a, 'y') < attr(b, 'y') && attr(b, 'y') < attr(c, 'y') && attr(c, 'y') < attr(d, 'y'), 'running down: solar, battery, grid renewable, grid not');
  assert.ok(near(attr(a, 'y') + attr(a, 'height'), attr(b, 'y')), 'solar meets battery');
  assert.ok(near(attr(b, 'y') + attr(b, 'height'), attr(c, 'y')), 'battery meets grid renewable');
  assert.ok(near(attr(c, 'y') + attr(c, 'height'), attr(d, 'y')), 'grid renewable meets grid not');
  assert.ok(near(attr(d, 'y') + attr(d, 'height'), attr(grey, 'y') + attr(grey, 'height')), 'the last slice ends on the grey rect bottom');
  assert.ok(Math.abs(attr(a, 'height') / attr(d, 'height') - 4 / 3) < 0.1, 'solar to grid-not height is 4:3');
});

Promise.all(pending).then(() => {
  console.log('\n' + (doors - failed) + '/' + doors + ' doors green' + (failed ? ', ' + failed + ' FAILED' : ''));
  process.exit(failed ? 1 : 0);
});
