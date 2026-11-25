/* Avalon display card for Home Assistant. Plain JavaScript, no framework, no build step.
 *
 * Read-only: it draws figures, it sends nothing anywhere. No token, no login code, no request outside HA.
 *
 * Three separable parts in this one file:
 *   buildModel(input, config)  pure. Counter figures in, everything the card shows out. No DOM, no HA.
 *   render(model)              (added in C2) returns the SVG/HTML string. No sums.
 *   <avalon-card>              (added in C3) fetches statistics through the hass object, calls the two above.
 *
 * Design source: PLANS/AVALON_DECISION_SPEC_V1.md 14.20 and 14.21 (frozen), build plan 7.1 (ruled in words).
 * The three kinds of "nothing" (14.21):  0% = measured and it was none.  A dash = nothing to take a share of.
 * "not measured" = it could not be read.  Never a guess, never a default site.
 */
(function (root) {
  'use strict';

  var DEFAULTS = {
    nm_threshold: 0.05   // more than this share of a day's kWh unattributed (or price unknown) reads "not measured"
  };

  var DASH = '–';
  var NM = 'not measured';
  var FOOTER = "kWh is the miner's own power figure, not a metered plug.";
  var PRICE_NOTE = 'Price: not measured. The bars need the price where the miner is plugged in.';
  var DAY_LABELS = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];
  var EPS = 1e-9;

  // ---------------------------------------------------------------- small helpers

  function num(v) {
    return typeof v === 'number' && isFinite(v) ? v : null;
  }

  function orZero(v) {
    var n = num(v);
    return n === null ? 0 : n;
  }

  // Round half away from zero, with a nudge so 13.5 stored as 13.499999999999998 still rounds to 14.
  function round(x) {
    return x < 0 ? -Math.round(-x + EPS) : Math.round(x + EPS);
  }

  function pctText(n) {
    return n + '%';
  }

  function trim1(v) {
    return (Math.round(v * 10 + EPS) / 10).toFixed(1).replace(/\.0$/, '');
  }

  function fmtCents(c) {
    var r = (c < 0 ? -Math.round(-c * 10 + EPS) : Math.round(c * 10 + EPS)) / 10;
    if (r === 0) r = 0;                  // no "-0.0c"
    return r.toFixed(1) + 'c';
  }

  function hoursPhrase(h) {
    var t = trim1(h);
    return t + (t === '1' ? ' hour' : ' hours');
  }

  function clamp01(x) {
    return x < 0 ? 0 : x > 1 ? 1 : x;
  }

  function cfgOf(config) {
    var c = {};
    for (var k in DEFAULTS) c[k] = DEFAULTS[k];
    if (config) for (var j in config) if (config[j] !== undefined) c[j] = config[j];
    return c;
  }

  // ---------------------------------------------------------------- one day

  // Reads the counters of a day. Returns null when the miner's own figures (kWh, hours) are missing.
  function readDay(d) {
    if (!d) return null;
    var kwh = num(d.kwh), hours = num(d.hours);
    if (kwh === null || hours === null || kwh < 0 || hours < 0) return null;
    var f = {
      kwh: kwh,
      hours: hours,
      heat: num(d.heat_kwh),
      solar: num(d.solar_kwh),
      battery: num(d.battery_kwh),
      gridRen: num(d.grid_ren_kwh),
      gridOther: num(d.grid_other_kwh),
      gridUnsplit: orZero(d.grid_unsplit_kwh),
      unattributed: orZero(d.unattributed_kwh),
      cost: num(d.cost_cents),
      costUnknown: orZero(d.cost_unknown_kwh)
    };
    f.sourcesReadable = f.solar !== null && f.battery !== null && f.gridRen !== null && f.gridOther !== null;
    return f;
  }

  function emptyRing(kind) {
    return { kind: kind, slices: [], heat: 0, hours: 0 };
  }

  // Everything one day shows. Used for today and for each cell of the week strip.
  function analyse(d, cfg) {
    var f = readDay(d);
    if (!f) return { state: 'unavailable', ring: emptyRing('unavailable') };

    var thr = cfg.nm_threshold + EPS;
    var out = { state: 'ok', f: f };
    var hoursShare = clamp01(f.hours / 24);

    // ---- off day: nothing to take a share of
    if (f.kwh <= 0) {
      out.state = 'off';
      out.src = 'dash';
      out.ring = emptyRing('off');
      out.priceOk = false;
      out.ren = null;
      return out;
    }

    // ---- sources: all four together or not at all (one Powerwall read)
    var srcOk = f.sourcesReadable && (f.unattributed / f.kwh) <= thr;
    out.src = srcOk ? 'ok' : 'nm';

    // ---- price
    var priceOk = srcOk && f.cost !== null && (f.costUnknown / f.kwh) <= thr && f.kwh - f.costUnknown > 0;
    out.priceOk = priceOk;
    if (priceOk) out.paid = f.cost / (f.kwh - f.costUnknown);

    var heatShare = f.heat === null ? null : clamp01(f.heat / f.kwh);
    out.heatShare = heatShare;

    if (!srcOk) {
      out.ring = { kind: 'nm', slices: [], heat: heatShare === null ? 0 : heatShare, hours: hoursShare };
      out.ren = null;
      return out;
    }

    // ---- renewables split: grid kWh that could not be split into renewable and not
    var renMissing = (f.gridUnsplit / f.kwh) > thr;
    out.ren = renMissing ? 'missing' : 'ok';

    var denom = f.kwh - f.unattributed - (renMissing ? 0 : f.gridUnsplit);
    if (denom <= 0) {
      out.src = 'nm';
      out.priceOk = false;
      delete out.paid;
      out.ring = { kind: 'nm', slices: [], heat: heatShare === null ? 0 : heatShare, hours: hoursShare };
      out.ren = null;
      return out;
    }

    var solarShare = f.solar / denom;
    var battShare = f.battery / denom;
    var rows;
    var slices = [];
    var a = 0;
    function push(id, share, dashed) {
      if (share > 0) {
        var s = { id: id, from: a, to: a + share };
        if (dashed) s.dashed = true;
        slices.push(s);
        a += share;
      }
    }

    if (renMissing) {
      var gridShare = (f.gridRen + f.gridOther + f.gridUnsplit) / denom;
      push('solar', solarShare);
      push('battery', battShare);
      push('grid', gridShare, true);
      rows = { solar: pctText(round(solarShare * 100)), battery: pctText(round(battShare * 100)), gridRen: null, gridOther: null };
      out.renewablePct = null;
    } else {
      var gRen = f.gridRen / denom, gOther = f.gridOther / denom;
      push('solar', solarShare);
      push('battery', battShare);
      push('grid_renewable', gRen);
      push('grid_other', gOther);
      // as drawn: renewable grid rounds on its own, the rest is grid less that, so the rows add up
      var gridPct = round((gRen + gOther) * 100);
      var renPct = round(gRen * 100);
      var solarPct = round(solarShare * 100), battPct = round(battShare * 100);
      rows = { solar: pctText(solarPct), battery: pctText(battPct), gridRen: pctText(renPct), gridOther: pctText(gridPct - renPct) };
      out.renewablePct = solarPct + battPct + renPct;
    }
    out.rows = rows;
    out.ring = { kind: renMissing ? 'ren_missing' : 'ok', slices: slices, heat: heatShare === null ? 0 : heatShare, hours: hoursShare };
    return out;
  }

  // ---------------------------------------------------------------- the key rows

  function keyRows(an) {
    var ids = [['solar', 'Solar'], ['battery', 'Battery'], ['grid_renewable', 'Grid (renewable)'], ['grid_other', 'Grid (not renewable)']];
    var rows = [];
    var f = an.f;
    var rowText = an.rows ? [an.rows.solar, an.rows.battery, an.rows.gridRen, an.rows.gridOther] : null;
    ids.forEach(function (p, i) {
      var r = { id: p[0], label: p[1] };
      if (an.src === 'dash') { r.text = DASH; r.kind = 'dash'; }
      else if (an.src === 'nm' || rowText === null || rowText[i] === null) { r.text = NM; r.kind = 'nm'; }
      else { r.text = rowText[i]; r.kind = 'pct'; }
      rows.push(r);
    });
    var heat = { id: 'heat', label: 'Heat' };
    if (an.src === 'dash') { heat.text = DASH; heat.kind = 'dash'; }
    else if (an.heatShare === null) { heat.text = NM; heat.kind = 'nm'; }
    else { heat.text = pctText(round(an.heatShare * 100)); heat.kind = 'pct'; }
    rows.push(heat);
    rows.push({ id: 'hours', label: 'Hours mined', text: trim1(f.hours) + ' of 24', kind: 'value' });
    return rows;
  }

  // ---------------------------------------------------------------- chart

  function niceRange(cents) {
    var min = Math.min.apply(null, cents), max = Math.max.apply(null, cents);
    var lo = Math.min(-8, Math.floor(min) - 2);
    var hi = Math.max(52, Math.ceil(max) + 6);
    var ticks = [];
    for (var t = Math.ceil((lo + 2) / 20) * 20; t <= hi - 2; t += 20) ticks.push(t);
    return { lo: lo, hi: hi, ticks: ticks };
  }

  function buildChart(today, an, cfg) {
    var hourly = today && today.hourly && today.hourly.length === 24 ? today.hourly : null;
    var bars = [];
    var priced = 0;
    for (var h = 0; h < 24; h++) {
      var src = hourly ? hourly[h] : null;
      var p = src ? num(src.price) : null;
      var cents = p === null ? null : Math.round(p * 100 * 1e4) / 1e4;   // Amber is $/kWh, the model works in cents
      if (cents !== null) priced++;
      bars.push({ hour: h, cents: cents, mined: src && num(src.mined) !== null ? clamp01(src.mined) : 0 });
    }
    var barsOk = priced > 0 && (an.src === 'ok' ? an.priceOk : an.src === 'dash');
    var hint = an.state === 'off' ? 'no green bars = it did not mine' : 'green = mining';

    if (!barsOk) {
      return { kind: 'strip', hint: 'green = mining', note: PRICE_NOTE, bars: bars, paid: null, paidText: null, lowest: null, highest: null, lo: null, hi: null, ticks: [] };
    }

    var cs = [];
    bars.forEach(function (b) { if (b.cents !== null) cs.push(b.cents); });
    var range = niceRange(cs);
    var lowC = Math.min.apply(null, cs), highC = Math.max.apply(null, cs);
    var lowH = bars.filter(function (b) { return b.cents === lowC; })[0].hour;
    var highH = bars.filter(function (b) { return b.cents === highC; })[0].hour;
    var paid = an.state === 'off' ? null : Math.round(an.paid * 1e4) / 1e4;
    return {
      kind: 'bars',
      hint: hint,
      note: null,
      bars: bars,
      paid: paid,
      paidText: paid === null ? null : 'paid ' + fmtCents(paid),
      lowest: { hour: lowH, cents: lowC, text: 'lowest ' + round(lowC) + 'c' },
      highest: { hour: highH, cents: highC, text: 'highest ' + round(highC) + 'c' },
      lo: range.lo,
      hi: range.hi,
      ticks: range.ticks
    };
  }

  // ---------------------------------------------------------------- sentence

  function sentenceFor(an) {
    var f = an.f;
    if (an.state === 'off') return 'The miner did not run today.';
    var hrs = hoursPhrase(f.hours);
    var kwh = trim1(f.kwh) + ' kWh';
    if (an.src === 'nm') return hrs + ' of mining on ' + kwh + '. Power source and price are not measured yet.';
    if (an.ren === 'missing') {
      if (an.priceOk) return 'Paid ' + fmtCents(an.paid) + ' a kWh, over ' + hrs + ' of mining.';
      return hrs + ' of mining on ' + kwh + '. Renewable share and price are not measured yet.';
    }
    if (an.priceOk) return an.renewablePct + '% renewable, at ' + fmtCents(an.paid) + ' a kWh, over ' + hrs + ' of mining.';
    return an.renewablePct + '% renewable, over ' + hrs + ' of mining. Price is not measured yet.';
  }

  // ---------------------------------------------------------------- the whole model

  function buildModel(input, config) {
    var cfg = cfgOf(config);
    input = input || {};
    var todayIndex = typeof input.todayIndex === 'number' ? input.todayIndex : 0;
    var today = input.today || null;
    var an = analyse(today, cfg);

    // week: Monday first. After today = still to come (dot). Today = the day above. Before today = its own figures.
    var week = [];
    for (var i = 0; i < 7; i++) {
      var cell = { label: DAY_LABELS[i], today: i === todayIndex, future: i > todayIndex, ring: null };
      if (i === todayIndex) cell.ring = an.ring;
      else if (i < todayIndex) cell.ring = analyse((input.week || [])[i] || null, cfg).ring;
      week.push(cell);
    }

    if (an.state === 'unavailable') {
      var blank = [];
      ['solar', 'battery', 'grid_renewable', 'grid_other'].forEach(function (id, k) {
        blank.push({ id: id, label: ['Solar', 'Battery', 'Grid (renewable)', 'Grid (not renewable)'][k], text: NM, kind: 'nm' });
      });
      blank.push({ id: 'heat', label: 'Heat', text: NM, kind: 'nm' });
      blank.push({ id: 'hours', label: 'Hours mined', text: NM, kind: 'nm' });
      return {
        state: 'unavailable',
        rows: blank,
        kwhText: NM,
        ring: an.ring,
        centre: { text: DASH, sub: 'avg c/kWh', dim: true },
        chart: buildChart(null, { src: 'nm' }, cfg),
        week: week,
        sentence: 'Home Assistant has no figures for today yet.',
        footer: FOOTER
      };
    }

    return {
      state: an.state,
      rows: keyRows(an),
      kwhText: trim1(an.f.kwh) + ' kWh used',
      ring: an.ring,
      centre: an.priceOk
        ? { text: fmtCents(an.paid), sub: 'avg c/kWh', dim: false }
        : { text: DASH, sub: 'avg c/kWh', dim: true },
      chart: buildChart(today, an, cfg),
      week: week,
      sentence: sentenceFor(an),
      footer: FOOTER
    };
  }

  var api = { buildModel: buildModel, DEFAULTS: DEFAULTS };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.AvalonCard = api;
})(typeof window !== 'undefined' ? window : this);
