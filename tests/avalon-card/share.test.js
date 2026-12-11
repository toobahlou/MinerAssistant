// Node doors for the share view (SHARE-1, S2-S6 and S12). Run from the repo root:  node tests/avalon-card/share.test.js
// No dependencies, no HA, no network. Exit code 0 = every door green. The browser doors are share_door.py.
'use strict';
const assert = require('assert');
const path = require('path');
const { fixtures: F } = require('./fixtures.js');
const card = require(path.join(__dirname, '..', '..', 'www', 'avalon-card', 'avalon-card.js'));
const { buildModel, render, weekInput, weekModel, shareLabel, shareText, renderSharePicture, renderShareView } = card;

let doors = 0, failed = 0;
function door(name, fn) {
  doors++;
  try { fn(); console.log('ok   ' + name); }
  catch (e) { failed++; console.log('FAIL ' + name + '\n       ' + String(e.message).split('\n').join('\n       ')); }
}

const RUN = 'Today my home bitcoin miner ran 7.3 hours on 3.1 kWh.';
const CLOUDY = ' 69% of that power was renewable: 45% solar, 10% battery, 14% renewable grid.';
const TEXTS = {
  winter: 'Today my home bitcoin miner ran 6 hours on 2.6 kWh. 38% of that power was renewable: 38% renewable grid. Average cost 21.5c a kWh. 100% of it also heated a room.',
  cloudy: RUN + CLOUDY + ' Average cost 6.4c a kWh.',
  sunny: RUN + ' 97% of that power was renewable: 90% solar, 6% battery, 1% renewable grid. Average cost 0.2c a kWh.',
  not_measured: RUN,
  off_day: 'My home bitcoin miner did not run today.',
  price_missing: RUN + CLOUDY,
  renewables_missing: RUN + ' 45% of that power was solar and 10% battery. Average cost 6.4c a kWh.',
  negative_price: RUN + CLOUDY + ' Average cost -2.1c a kWh: it was paid to use power.'
};
// Hand-summed: GARAGE_WEEK Monday and Tuesday plus the cloudy Wednesday. 9.3 kWh, 20.26 h, solar 6.758, battery 0.775,
// renewable grid 0.5115, cost 21.2598 c.
const WEEK_TEXT = 'This week my home bitcoin miner ran 20.3 hours on 9.3 kWh. 87% of that power was renewable: 73% solar, 8% battery, 6% renewable grid. Average cost 2.3c a kWh.';

const LABEL = { today: 'Friday 11 December 2026', week: '7 to 11 December 2026' };
const clone = (v) => JSON.parse(JSON.stringify(v));
// one day, from shares of its kWh
function day(kwh, solar, battery, gridRen, gridOther, extra) {
  return Object.assign({ kwh, hours: 8, heat_kwh: 0, solar_kwh: kwh * solar, battery_kwh: kwh * battery, grid_ren_kwh: kwh * gridRen,
    grid_other_kwh: kwh * gridOther, grid_unsplit_kwh: 0, unattributed_kwh: 0, cost_cents: kwh, cost_unknown_kwh: 0 }, extra || {});
}
const dayModel = (d) => buildModel({ todayIndex: 0, today: d, week: [] });
// every fixture, both periods, plus the longest day the sentences can make
function cases() {
  const out = [];
  Object.keys(F).forEach((n) => {
    out.push([n + ' today', buildModel(F[n].input), 'today']);
    out.push([n + ' week', weekModel(F[n].input), 'week']);
  });
  const worst = day(19.4, 0.4, 0.2, 0.2, 0.2, { hours: 23.9, heat_kwh: 19.4, cost_cents: -99.9 * 19.4 });
  out.push(['worst today', dayModel(worst), 'today']);
  out.push(['worst week', weekModel({ todayIndex: 6, today: worst, week: [worst, worst, worst, worst, worst, worst] }), 'week']);
  return out;
}

door('S2 text per state, exactly', () => {
  Object.keys(TEXTS).forEach((n) => assert.strictEqual(shareText(buildModel(F[n].input), 'today'), TEXTS[n], n));
});
door('S2 week text, hand-summed', () => assert.strictEqual(shareText(weekModel(F.cloudy.input), 'week'), WEEK_TEXT));
door('S2 off week, and no text when unavailable', () => {
  assert.strictEqual(shareText(weekModel(F.off_day.input.week.length ? { todayIndex: 0, today: F.off_day.input.today, week: [] } : {}), 'week'), 'My home bitcoin miner did not run this week.');
  assert.strictEqual(shareText(buildModel({ todayIndex: 2, today: null, week: [] }), 'today'), '');
});
door('S2 share_heat false drops the heat sentence, the Heat row and every heat arc', () => {
  const m = buildModel(F.winter.input), cfg = { share_heat: false };
  assert.strictEqual(shareText(m, 'today', cfg), TEXTS.winter.replace(' 100% of it also heated a room.', ''));
  const on = renderSharePicture(m, 'today', LABEL.today), off = renderSharePicture(m, 'today', LABEL.today, cfg);
  assert.ok(on.includes('>Heat<') && on.includes('#e83e5c'), 'heat is drawn by default');
  assert.ok(!off.includes('>Heat<') && !off.includes('#e83e5c'), 'no heat when off');
  const week = renderSharePicture(weekModel(F.winter.input), 'week', LABEL.week, cfg);
  assert.ok(!week.includes('>Heat<') && !week.includes('#e83e5c'), 'no heat on the week picture');
});
door('S3 every text is at most 280 letters and plain ASCII', () => {
  cases().forEach(([n, m, p]) => {
    const t = shareText(m, p);
    assert.ok(t.length <= 280, n + ' ' + t.length);
    assert.ok(/^[\x20-\x7E]*$/.test(t), n + ' not ASCII: ' + t);
  });
});
// " W" in the spec means a live watts figure ("813 W"); a bare " w" would match "was".
const NEVER = [/garage/i, /bedroom/i, /ocean/i, /bc1/i, /worker/i, /powerwall/i, /tesla/i, /amber/i, /192\.168/, /\d\s?W\b/, /\b\d{1,2}(:\d\d)?\s?(am|pm)\b/i];
door('S4 picture and text never show a name, address, clock time or live watts', () => {
  cases().forEach(([n, m, p]) => {
    const all = renderSharePicture(m, p, LABEL[p]) + '\n' + shareText(m, p);
    NEVER.forEach((re) => assert.ok(!re.test(all), n + ' shows ' + re));
  });
  const live = buildModel(Object.assign({}, F.cloudy.input, { power: { miner: 813, plug: 12 } }));
  assert.ok(!/813|Miner \d|Plug/.test(renderSharePicture(live, 'today', LABEL.today)), 'live line on the picture');
});
door('S5 picture is 1200 x 675 pure SVG', () => {
  cases().forEach(([n, m, p]) => {
    const svg = renderSharePicture(m, p, LABEL[p]);
    assert.ok(/^<svg xmlns="[^"]+" width="1200" height="675" /.test(svg), n + ' root');
    ['foreignObject', 'href', '<img', 'undefined', 'NaN'].forEach((s) => assert.ok(!svg.includes(s), n + ' contains ' + s));
    assert.ok(/<style>text\{font-family:[^}]+\}<\/style>/.test(svg), n + ' has no font style');
  });
});
door('S5 every key label clears its figure at 0.6 em a letter, the widest of the mono fonts', () => {
  cases().forEach(([n, m, p]) => {
    const svg = renderSharePicture(m, p, LABEL[p]);
    const texts = [...svg.matchAll(/<text x="([\d.]+)" y="([\d.]+)" font-size="([\d.]+)"[^>]*?>([^<]*)<\/text>/g)]
      .map((x) => ({ x: +x[1], y: +x[2], size: +x[3], end: /text-anchor="end"/.test(x[0]), text: x[4] }));
    texts.filter((v) => v.end && v.x > 1000 && v.y > 100).forEach((v) => {
      const label = texts.find((l) => l !== v && l.y === v.y && !l.end);
      assert.ok(label.x + label.text.length * label.size * 0.6 + 8 <= v.x - v.text.length * v.size * 0.6, n + ': ' + label.text + ' / ' + v.text);
    });
  });
});
door('S6 week sum: hand-summed rows over Monday to today', () => {
  const sum = weekInput(F.cloudy.input);
  assert.ok(Math.abs(sum.kwh - 9.3) < 1e-9 && Math.abs(sum.hours - 20.26) < 1e-9 && Math.abs(sum.solar_kwh - 6.758) < 1e-9);
  const m = weekModel(F.cloudy.input);
  assert.deepStrictEqual(m.rows.map((r) => r.text), ['73%', '8%', '6%', '13%', '0%', '20.3 of 72']);
  assert.strictEqual(m.kwhText, '9.3 kWh used');
  assert.ok(Math.abs(m.ring.hours - 20.26 / 72) < 1e-9);
});
door('S6 a counter not read on a day that mined reads not measured for the week, never 0', () => {
  const input = clone(F.cloudy.input);
  input.week[0].solar_kwh = null;
  assert.strictEqual(weekInput(input).solar_kwh, null);
  const m = weekModel(input);
  assert.deepStrictEqual(m.rows.slice(0, 4).map((r) => r.text), ['not measured', 'not measured', 'not measured', 'not measured']);
});
door('S6 a day with no figures is skipped and changes nothing else; days after today are not summed', () => {
  const base = clone(F.cloudy.input);
  const gap = { todayIndex: 3, today: base.today, week: [base.week[0], null, base.week[1], null, base.week[0]] };
  assert.deepStrictEqual(weekInput(gap), weekInput(base));
  const off = clone(base);
  off.week[0] = Object.assign({}, off.week[0], { kwh: 0, hours: 0, solar_kwh: null });
  assert.notStrictEqual(weekInput(off).solar_kwh, null, 'an idle day with an unread counter');
});
// grid_unsplit, unattributed and cost_unknown read as 0 on a single day (readDay), so today unread must not drop Monday's.
function mondayThenUnread(counter, monday) {
  const today = day(10, 0.5, 0, 0.5, 0);
  today[counter] = null;
  return weekModel({ todayIndex: 1, today, week: [monday] });
}
door('S6 unattributed not read today keeps Monday\'s: the week is not measured', () => {
  const m = mondayThenUnread('unattributed_kwh', day(10, 0.4, 0, 0.3, 0, { unattributed_kwh: 3 }));
  assert.strictEqual(m.ring.kind, 'nm');
  assert.strictEqual(shareText(m, 'week'), 'This week my home bitcoin miner ran 16 hours on 20 kWh.');
});
door('S6 cost_unknown not read today keeps Monday\'s: the week has no price', () => {
  const m = mondayThenUnread('cost_unknown_kwh', day(10, 0.5, 0, 0.5, 0, { cost_unknown_kwh: 8 }));
  assert.strictEqual(m.centre.dim, true);
  assert.ok(!shareText(m, 'week').includes('Average cost'));
});
door('S6 grid_unsplit not read today keeps Monday\'s: the week split is not known', () => {
  const m = mondayThenUnread('grid_unsplit_kwh', day(10, 0.4, 0, 0, 0, { grid_unsplit_kwh: 6 }));
  assert.strictEqual(m.ring.kind, 'ren_missing');
  assert.ok(!shareText(m, 'week').includes('renewable'));
});
door('S12 the text never says 100% or 0% unless it is exact', () => {
  const t = (d) => shareText(dayModel(d), 'today');
  assert.ok(t(day(46.2, 0.92, 0.07, 0.002, 0.008)).includes('99% of that power was renewable: 92% solar, 7% battery, 1% renewable grid.'));
  assert.ok(t(day(46.2, 0.922, 0.07, 0, 0.008)).includes('99% of that power was renewable: 92% solar, 7% battery.'));
  const small = t(day(10, 0.997, 0, 0.003, 0));
  assert.ok(small.includes('100% of that power was renewable: 99% solar, 1% renewable grid.'), small);
  assert.ok(t(day(10, 1, 0, 0, 0)).includes('100% of that power was renewable: 100% solar.'));
  assert.ok(t(day(10, 0, 0, 0, 1)).includes('0% of that power was renewable.'));
  assert.ok(t(day(10, 1, 0, 0, 0, { heat_kwh: 0.03 })).includes(' 1% of it also heated a room.'));
  assert.ok(t(day(10, 1, 0, 0, 0, { heat_kwh: 9.97 })).includes(' 99% of it also heated a room.'));
});
door('labels: today, the week, and a week across a month or a year', () => {
  assert.strictEqual(shareLabel('today', new Date(2026, 11, 11, 23, 59)), 'Friday 11 December 2026');
  assert.strictEqual(shareLabel('week', new Date(2026, 11, 11)), '7 to 11 December 2026');
  assert.strictEqual(shareLabel('week', new Date(2026, 11, 7)), '7 December 2026');
  assert.strictEqual(shareLabel('week', new Date(2026, 11, 2)), '30 November to 2 December 2026');
  assert.strictEqual(shareLabel('week', new Date(2027, 0, 1)), '28 December 2026 to 1 January 2027');
});
door('view: Share button on the card, disabled with no figures; X link carries the text', () => {
  assert.ok(render(buildModel(F.cloudy.input)).includes('data-act="share">Share</button>'));
  assert.ok(render(buildModel({ todayIndex: 2, today: null, week: [] })).includes('data-act="share" disabled>Share</button>'));
  const v = renderShareView({ period: 'today', text: TEXTS.cloudy, src: 'data:image/png;base64,AA' });
  assert.ok(v.includes('href="https://x.com/intent/post?text=' + encodeURIComponent(TEXTS.cloudy) + '" target="_blank" rel="noopener noreferrer"'));
  assert.ok(v.includes(TEXTS.cloudy.length + '/280'));
  const none = renderShareView({ period: 'week', text: '', src: '' });
  assert.ok(!none.includes('href=') && none.includes('data-act="copy" disabled') && !none.includes('<img'));
});

console.log('\n' + (doors - failed) + '/' + doors + ' doors green');
process.exit(failed ? 1 : 0);
