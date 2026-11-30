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
door('bars: each mined hour is its average watts, filled by source, pieces add up; no price on the chart', () => {
  const m = buildModel(F.cloudy.input);
  assert.strictEqual(m.chart.kind, 'bars');
  assert.strictEqual(m.chart.bars.length, 24);
  const b = m.chart.bars[12];                                       // a whole mined hour: 3.1 kWh over 7.3 h
  assert.ok(Math.abs(b.watts - 3100 / 7.3) < 1e-6, 'watts ' + b.watts);
  assert.deepStrictEqual(b.pieces.map((p) => p.id), ['solar', 'battery', 'grid_renewable', 'grid_other']);
  assert.ok(Math.abs(b.pieces[0].watts - 0.45 * b.watts) < 1e-6);
  assert.deepStrictEqual(m.chart.bars[3].pieces, [], 'unmined hour: no pieces');
  const mined = m.chart.bars.reduce((t, x) => t + x.mined, 0);
  assert.ok(Math.abs(mined - 7.3) < 1e-9, 'mined ' + mined);
  ['cents', 'paid', 'paidText', 'lowest', 'highest', 'lo', 'hi'].forEach((k) => assert.strictEqual(k in m.chart, false, k));
  assert.ok(m.chart.bars.every((x) => !('cents' in x)), 'no per-hour cents');
  assert.deepStrictEqual(m.chart.ticks, [0, 400, 800]);
  assert.strictEqual(m.chart.top, 880);
  assert.deepStrictEqual(m.chart.notKnown, []);
});
door('cost counter is cents: the centre reads it as is', () => {
  const m = buildModel(F.winter.input);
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
door('not measured: bars still draw; every mined hour is one full-height source-not-known piece', () => {
  const m = buildModel(F.not_measured.input);
  assert.strictEqual(m.chart.kind, 'bars');
  assert.strictEqual(m.chart.note, null);
  const mined = m.chart.bars.filter((b) => b.pieces.length);
  assert.ok(mined.length > 0);
  mined.forEach((b) => {
    assert.deepStrictEqual(b.pieces.map((p) => p.id), ['unattributed']);
    assert.ok(Math.abs(b.pieces[0].watts - b.watts) < 1e-6);
  });
  assert.deepStrictEqual(m.chart.notKnown, ['unattributed']);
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
door('off day: empty solid track (not dashed), no heat arc, no hours arc; an empty axis, no bars', () => {
  const m = buildModel(F.off_day.input);
  assert.strictEqual(m.ring.kind, 'off');
  assert.deepStrictEqual(m.ring.slices, []);
  assert.strictEqual(m.ring.heat, 0);
  assert.strictEqual(m.ring.hours, 0);
  assert.strictEqual(m.chart.kind, 'bars');
  assert.ok(m.chart.bars.every((b) => b.mined === 0 && b.pieces.length === 0));
  assert.deepStrictEqual(m.chart.notKnown, []);
  const svg = card.render(m);
  assert.strictEqual((svg.match(/data-piece=/g) || []).length, 0, 'no bar rects');
  assert.ok(/>800 W</.test(svg), 'the axis still draws');
});
door('off day in the week reads as empty tracks, not as not measured and not as a dot', () => {
  const m = buildModel(F.off_day.input);
  assert.strictEqual(m.week[2].ring.kind, 'off');
  assert.strictEqual(m.week[2].future, false);
});
door('price missing: percentages as normal, centre dash, sentence; the power bars do not need a price', () => {
  const m = buildModel(F.price_missing.input);
  assert.deepStrictEqual(text(m), ['45%', '10%', '14%', '31%', '0%', '7.3 of 24']);
  assert.strictEqual(m.ring.kind, 'ok');
  assert.strictEqual(m.centre.text, DASH);
  assert.strictEqual(m.centre.dim, true);
  assert.strictEqual(m.chart.kind, 'bars');
  assert.ok(m.chart.bars.some((b) => b.pieces.length === 4));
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
door('negative-price day: centre keeps its minus sign; the bars are watts, never below zero', () => {
  const m = buildModel(F.negative_price.input);
  assert.strictEqual(m.centre.text, '-2.1c');
  assert.ok(m.chart.bars.every((b) => b.watts === null || b.watts >= 0));
  assert.strictEqual(m.sentence, '69% renewable, at -2.1c a kWh, over 7.3 hours of mining.');
});
door('D7: no card names "Price today", "average", "highest", "lowest" or "green = mining"; the section is "Power today"', () => {
  Object.keys(F).forEach((k) => {
    const svg = card.render(buildModel(F[k].input));
    ['Price today', 'average', 'highest', 'lowest', 'green = mining'].forEach((w) => assert.ok(svg.indexOf(w) < 0, k + ': ' + w));
    assert.ok(svg.indexOf('>Power today<') > 0, k + ': Power today title');
    assert.ok(!/stroke-dasharray="5 4"/.test(svg), k + ': no paid line');
  });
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

door('call shape: one recorder/statistics_during_period call, hour period, change for the counters; no price call', () => {
  const calls = [];
  const hass = { callWS: (m) => { calls.push(m); return Promise.resolve({}); } };
  return loadInput(hass, {}, NOW).then(() => {
    assert.strictEqual(calls.length, 1);
    assert.strictEqual(calls[0].type, 'recorder/statistics_during_period');
    assert.strictEqual(calls[0].period, 'hour');
    assert.deepStrictEqual(calls[0].types, ['change']);
    assert.deepStrictEqual(calls[0].statistic_ids, COUNTERS.map((n) => PFX + n));
    assert.ok(JSON.stringify(calls).indexOf('amber') < 0, 'no price entity asked for');
    assert.strictEqual(new Date(calls[0].start_time).getTime(), new Date(2026, 10, 23).getTime(), 'starts Monday 00:00');
  });
});
door('hour rows: 0.8 kWh in an hour draws 800 W; an hour with no kWh row has no bar; no price on the input', () => {
  const counters = {};
  counters[PFX + 'kwh'] = [{ start: H(25, 10), change: 0.8 }];
  counters[PFX + 'hours'] = [{ start: H(25, 10), change: 1 }];
  const input = statsToInput(counters, {}, NOW);
  assert.strictEqual(input.todayIndex, 2);
  assert.strictEqual(input.today.hourly[10].mined, 1);
  assert.strictEqual('price' in input.today.hourly[10], false);
  const m = buildModel(input);
  assert.ok(Math.abs(m.chart.bars[10].watts - 800) < 1e-9, 'watts ' + m.chart.bars[10].watts);
  assert.strictEqual(m.chart.bars[11].watts, null, 'no kWh row: no bar');
});
door('hourly rows add up into days; a day with no rows is null, a counter with no rows is null (never a zero)', () => {
  const counters = {};
  counters[PFX + 'kwh'] = [{ start: H(23, 9), change: 0.5 }, { start: H(23, 10), change: 0.7 }, { start: H(25, 9), change: 0.4 }];
  const input = statsToInput(counters, {}, NOW);
  assert.ok(Math.abs(input.week[0].kwh - 1.2) < 1e-9, 'Monday 1.2 kWh');
  assert.strictEqual(input.week[1], null);
  assert.ok(Math.abs(input.today.kwh - 0.4) < 1e-9);
  assert.strictEqual(input.today.solar_kwh, null);
});
door('row starts as ISO strings read the same as epoch ms', () => {
  const counters = {};
  counters[PFX + 'kwh'] = [{ start: new Date(H(25, 9)).toISOString(), change: 0.4 }];
  assert.ok(Math.abs(statsToInput(counters, {}, NOW).today.kwh - 0.4) < 1e-9);
});
door('config overrides the entity prefix; a leftover price_entity key is ignored', () => {
  const counters = { 'sensor.x_kwh': [{ start: H(25, 9), change: 2 }] };
  const i = statsToInput(counters, { entity_prefix: 'sensor.x_', price_entity: 'sensor.p' }, NOW);
  assert.strictEqual(i.today.kwh, 2);
  const calls = [];
  return loadInput({ callWS: (m) => { calls.push(m); return Promise.resolve({}); } }, { entity_prefix: 'sensor.x_', price_entity: 'sensor.p' }, NOW).then(() => {
    assert.strictEqual(calls.length, 1);
    assert.strictEqual(calls[0].statistic_ids[0], 'sensor.x_kwh');
  });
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
    assert.strictEqual(loads, 1);   // one call = one load
    assert.strictEqual(refresh(ctl, hass, draw, t0 + 60000), null, 'inside 5 minutes: no reload');
    return refresh(ctl, hass, draw, t0 + 5 * 60000 + 1);
  }).then(() => {
    assert.strictEqual(loads, 2, 'second window loaded again');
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

door('price missing: the Power today section is bars and nothing else - no note, no not measured, no error', () => {
  const s = render(buildModel(F.price_missing.input));
  const i = s.indexOf('Power today'), j = s.indexOf('This week', i);
  assert.ok(i > 0 && j > i, 'power section located');
  const block = s.slice(i, j);
  assert.ok(block.indexOf('class="note') < 0, 'no note element in the power section');
  assert.ok(!/not measured/i.test(block), 'no not measured in the power section');
  assert.ok(!/error/i.test(block), 'no error in the power section');
  assert.ok(block.indexOf('data-piece="solar"') >= 0, 'the hour bars draw');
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

// ---------- 11. Power today (AVALON-MENU-17): bars = the hour's average watts, filled by source
function hourInput(parts) {
  const counters = {};
  Object.keys(parts).forEach((k) => { counters[PFX + k] = [{ start: H(25, 10), change: parts[k] }]; });
  return statsToInput(counters, {}, NOW);
}
const FULL = { kwh: 1, hours: 1, solar_kwh: 0.4, battery_kwh: 0.2, grid_ren_kwh: 0.1, grid_other_kwh: 0.3, grid_unsplit_kwh: 0, unattributed_kwh: 0, cost_cents: 20, cost_unknown_kwh: 0 };
const pieceRects = (svg, hour) => (svg.match(new RegExp('<rect [^>]*data-hour="' + hour + '"[^>]*>', 'g')) || []);
const attr = (tag, a) => parseFloat(new RegExp(' ' + a + '="([-0-9.]+)"').exec(tag)[1]);
const sattr = (tag, a) => new RegExp(' ' + a + '="([^"]*)"').exec(tag)[1];
const tickY = (svg, t) => attr(new RegExp('<line [^>]*data-tick="' + t + '"[^>]*>').exec(svg)[0], 'y1');
const pkey = (svg) => { const m = /<p class="note pkey">(.*?)<\/p>/.exec(svg); return m ? m[1].replace(/<[^>]+>/g, '|').split('|').filter(Boolean) : null; };
const near = (x, y, e) => Math.abs(x - y) < e;

door('D1: a 0 W hour has no bar and no rect', () => {
  const m = buildModel(F.power_gaps.input);
  assert.strictEqual(m.chart.bars[3].watts, 0, 'the row says 0 kWh');
  assert.deepStrictEqual(m.chart.bars[3].pieces, []);
  assert.strictEqual(pieceRects(render(m), 3).length, 0);
  const z = buildModel(hourInput({ kwh: 0, hours: 0, solar_kwh: 0, battery_kwh: 0, grid_ren_kwh: 0, grid_other_kwh: 0 }));
  assert.deepStrictEqual(z.chart.bars[10].pieces, []);
  assert.strictEqual(pieceRects(render(z), 10).length, 0);
});
door('D2: 0.412 kWh draws a 412 W bar whose top sits between the 400 and 800 gridlines', () => {
  const m = buildModel(F.power_gaps.input);
  assert.ok(near(m.chart.bars[11].watts, 412, 1e-6), 'watts ' + m.chart.bars[11].watts);
  const svg = render(m);
  const top = Math.min.apply(null, pieceRects(svg, 11).map((t) => attr(t, 'y')));
  assert.ok(top < tickY(svg, 400) && top > tickY(svg, 800), 'top ' + top + ' between ' + tickY(svg, 800) + ' and ' + tickY(svg, 400));
  assert.ok(near(m.chart.bars[10].watts, 610, 1e-6) && near(m.chart.bars[13].watts, 120, 1e-6), '610 W and 120 W hours');
});
door('D3: a grid-unsplit hour draws a solid #5f6c84 rect; the key names "Grid, mix not known" only', () => {
  const m = buildModel(hourInput(Object.assign({}, FULL, { grid_ren_kwh: 0.05, grid_other_kwh: 0.15, grid_unsplit_kwh: 0.2 })));
  assert.deepStrictEqual(m.chart.bars[10].pieces.map((p) => p.id), ['solar', 'battery', 'grid_renewable', 'grid_other', 'grid_unsplit']);
  assert.deepStrictEqual(m.chart.notKnown, ['grid_unsplit']);
  const svg = render(m);
  const r = pieceRects(svg, 10).filter((t) => /data-piece="grid_unsplit"/.test(t));
  assert.strictEqual(r.length, 1);
  assert.strictEqual(sattr(r[0], 'fill'), '#5f6c84');
  assert.ok(!/stroke-dasharray/.test(r[0]), 'solid, not dashed');
  assert.deepStrictEqual(pkey(svg), ['Grid, mix not known']);
});
door('D4: an unattributed hour draws a dashed rect with no fill; the key names "Source not known" only; a null source counter = one full-height piece', () => {
  const m = buildModel(hourInput(Object.assign({}, FULL, { solar_kwh: 0.3, unattributed_kwh: 0.1 })));
  assert.deepStrictEqual(m.chart.bars[10].pieces.map((p) => p.id), ['solar', 'battery', 'grid_renewable', 'grid_other', 'unattributed']);
  assert.deepStrictEqual(m.chart.notKnown, ['unattributed']);
  const svg = render(m);
  const r = pieceRects(svg, 10).filter((t) => /data-piece="unattributed"/.test(t));
  assert.strictEqual(r.length, 1);
  assert.strictEqual(sattr(r[0], 'fill'), 'none');
  assert.ok(/stroke-dasharray="3 2.5"/.test(r[0]), 'dashed outline');
  assert.deepStrictEqual(pkey(svg), ['Source not known']);
  const p = Object.assign({}, FULL); delete p.battery_kwh;
  const n = buildModel(hourInput(p)).chart.bars[10];
  assert.deepStrictEqual(n.pieces.map((x) => x.id), ['unattributed']);
  assert.ok(near(n.pieces[0].watts, n.watts, 1e-9) && near(n.watts, 1000, 1e-9), 'full height, 1000 W');
});
door('D5: for every bar the pieces add up to the watts, and in the SVG the rect heights add up to the bar height', () => {
  let checked = 0;
  Object.keys(F).forEach((k) => {
    const m = buildModel(F[k].input), svg = render(m);
    m.chart.bars.forEach((b, i) => {
      if (!b.pieces.length) return;
      checked++;
      assert.ok(near(b.pieces.reduce((t, p) => t + p.watts, 0), b.watts, 1e-6), k + ' hour ' + i + ' model sum');
      const rs = pieceRects(svg, i);
      assert.strictEqual(rs.length, b.pieces.length, k + ' hour ' + i + ' rect count');
      const sum = rs.reduce((t, r) => t + attr(r, 'height'), 0);
      const yTop = Math.min.apply(null, rs.map((r) => attr(r, 'y')));
      const yBot = Math.max.apply(null, rs.map((r) => attr(r, 'y') + attr(r, 'height')));
      assert.ok(near(sum, yBot - yTop, 0.2), k + ' hour ' + i + ': heights ' + sum + ' vs bar ' + (yBot - yTop));
      assert.ok(near(yBot, tickY(svg, 0), 0.2), k + ' hour ' + i + ': bar sits on 0 W');
    });
  });
  assert.ok(checked >= 20, 'bars checked: ' + checked);
});
door('D5b: kWh the six counters do not account for is drawn as source not known, so the pieces reach the top', () => {
  const b = buildModel(hourInput(Object.assign({}, FULL, { grid_other_kwh: 0.2 }))).chart.bars[10];
  assert.deepStrictEqual(b.pieces.map((p) => p.id), ['solar', 'battery', 'grid_renewable', 'grid_other', 'unattributed']);
  assert.ok(near(b.pieces[4].watts, 100, 1e-6), 'the missing 0.1 kWh: ' + b.pieces[4].watts);
});
door('D5c: counters adding up to more than the kWh are cut at the bar top; the stack never leaves the axis', () => {
  const over = { kwh: 0.6, hours: 1, solar_kwh: 0.5, battery_kwh: 0.2, grid_ren_kwh: 0.111, grid_other_kwh: 0.2, grid_unsplit_kwh: 0, unattributed_kwh: 0 };
  const m = buildModel(hourInput(over)), b = m.chart.bars[10];
  assert.ok(near(b.pieces.reduce((t, p) => t + p.watts, 0), 600, 1e-6), 'pieces sum to the bar');
  assert.deepStrictEqual(b.pieces.map((p) => p.id), ['solar', 'battery'], 'cut at the top: solar 500, battery 100');
  assert.ok(near(b.pieces[1].watts, 100, 1e-6));
  const svg = render(m), rs = pieceRects(svg, 10);
  const yTop = Math.min.apply(null, rs.map((r) => attr(r, 'y')));
  assert.ok(near(yTop, tickY(svg, 0) - (tickY(svg, 0) - tickY(svg, 800)) * 600 / 800, 0.2), 'top at 600 W: ' + yTop);
  const big = buildModel(hourInput({ kwh: 0.9, hours: 1, solar_kwh: 0.9, battery_kwh: 0.2, grid_ren_kwh: 0.1, grid_other_kwh: 0.3 }));
  const top2 = Math.min.apply(null, pieceRects(render(big), 10).map((r) => attr(r, 'y')));
  assert.ok(top2 >= 26 - 0.2, 'clamped 900 W bar stays inside the axis top: ' + top2);
});
door('D5d: a fully sourced hour has no source-not-known rect; a leftover under 1 W is not drawn', () => {
  Object.keys(F).forEach((k) => {
    const t = F[k].input.today;
    if (!t || t.unattributed_kwh > 0) return;                 // only days that log no unattributed kWh at all
    const svg = render(buildModel(F[k].input));
    assert.ok(svg.indexOf('data-piece="unattributed"') < 0, k + ': no unattributed rect');
  });
  const b = buildModel(hourInput(Object.assign({}, FULL, { grid_other_kwh: 0.2995 }))).chart.bars[10];
  assert.ok(b.pieces.every((p) => p.id !== 'unattributed'), '0.5 W leftover is not a piece');
  assert.deepStrictEqual(buildModel(hourInput(Object.assign({}, FULL, { grid_other_kwh: 0.2995 }))).chart.notKnown, []);
});
door('D6: a day with neither not-known piece draws no key line', () => {
  ['cloudy', 'sunny', 'winter'].forEach((k) => {
    const m = buildModel(F[k].input);
    assert.deepStrictEqual(m.chart.notKnown, [], k);
    assert.strictEqual(pkey(render(m)), null, k);
  });
  const g = render(buildModel(F.power_gaps.input));
  assert.deepStrictEqual(pkey(g), ['Grid, mix not known', 'Source not known'], 'gaps day names both');
});
door('D9: 0.95 kWh (950 W) is clamped to the axis top, the model keeps 950', () => {
  const m = buildModel(hourInput(Object.assign({}, FULL, { kwh: 0.95, solar_kwh: 0.35 })));
  assert.ok(near(m.chart.bars[10].watts, 950, 1e-6));
  const svg = render(m), rs = pieceRects(svg, 10);
  const yTop = Math.min.apply(null, rs.map((r) => attr(r, 'y')));
  const top880 = tickY(svg, 0) - (tickY(svg, 0) - tickY(svg, 800)) * 880 / 800;
  assert.ok(near(yTop, top880, 0.2), 'top ' + yTop + ' vs axis top ' + top880);
  assert.ok(yTop >= 0, 'inside the SVG');
});

Promise.all(pending).then(() => {
  console.log('\n' + (doors - failed) + '/' + doors + ' doors green' + (failed ? ', ' + failed + ' FAILED' : ''));
  process.exit(failed ? 1 : 0);
});
