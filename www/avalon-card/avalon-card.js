/* Avalon display card for Home Assistant. Plain JavaScript, no framework, no build step.
 *
 * Read-only: it draws figures, it sends nothing anywhere. No token, no login code, no request outside HA.
 *
 * Three separable parts in this one file:
 *   buildModel(input, config)  pure. Counter figures in, everything the card shows out. No DOM, no HA.
 *   render(model)              returns the SVG/HTML string. No sums.
 *   <avalon-card>              fetches statistics through the hass object (callWS), calls the two above.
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

  // One hour's source split, by the ring's rules (analyse), from that hour's own counters.
  // null = plain purple: no kWh, a source unread, or more than the threshold unattributed.
  // Slices are shares of the mined part of the bar, bottom to top. More than the threshold of grid kWh
  // unsplit into renewable and not = one dashed grid block, as the ring draws it.
  function hourSplit(src, thr) {
    if (!src) return null;
    var kwh = num(src.kwh);
    var solar = num(src.solar_kwh), battery = num(src.battery_kwh);
    var gridRen = num(src.grid_ren_kwh), gridOther = num(src.grid_other_kwh);
    var gridUnsplit = orZero(src.grid_unsplit_kwh), unattributed = orZero(src.unattributed_kwh);
    if (kwh === null || kwh <= 0) return null;
    if (solar === null || battery === null || gridRen === null || gridOther === null) return null;
    if (unattributed / kwh > thr) return null;
    var renMissing = gridUnsplit / kwh > thr;
    var denom = kwh - unattributed - (renMissing ? 0 : gridUnsplit);
    if (denom <= 0) return null;
    var slices = [];
    function push(id, share, dashed) {
      if (share > 0) {
        var s = { id: id, share: share };
        if (dashed) s.dashed = true;
        slices.push(s);
      }
    }
    push('solar', solar / denom);
    push('battery', battery / denom);
    if (renMissing) {
      push('grid', (gridRen + gridOther + gridUnsplit) / denom, true);
    } else {
      push('grid_renewable', gridRen / denom);
      push('grid_other', gridOther / denom);
    }
    return slices.length ? slices : null;
  }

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
      bars.push({ hour: h, cents: cents, mined: src && num(src.mined) !== null ? clamp01(src.mined) : 0, split: hourSplit(src, cfg.nm_threshold + EPS) });
    }
    var barsOk = priced > 0 && (an.src === 'ok' ? an.priceOk : an.src === 'dash');

    if (!barsOk) {
      return { kind: 'strip', note: null, bars: bars, paid: null, paidText: null, lowest: null, highest: null, lo: null, hi: null, ticks: [] };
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
      note: null,
      bars: bars,
      paid: paid,
      paidText: paid === null ? null : 'average ' + fmtCents(paid),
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
      if (an.priceOk) return 'Average ' + fmtCents(an.paid) + ' a kWh, over ' + hrs + ' of mining.';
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
        power: input.power || null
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
      power: input.power || null
    };
  }

  // ================================================================ render(model)
  // Returns the card as an HTML string (inline SVG + markup). No sums in here: every figure comes from the model.
  // Geometry, colours and wording are copied from the frozen drawings (menu3/4/6/8/9/11/14/15.py).
  // Fonts: the drawings' font names with a system fallback. Nothing is fetched.

  var C = {
    BG: '#0a1224', TEXT: '#e8eef8', DIMC: '#8a9bb4', MUTED: '#566275', HEAD: '#ffffff',
    GREEN: '#5ee08e', PRICE_OFF: '#566275', TRACK: 'rgba(255,255,255,0.06)',
    SOLAR: '#f0a030', BATT: '#30e0e8', REN: '#50dc8c', NOTREN: '#b4bfd0', HEAT: '#e83e5c', INNER: '#a78bfa'
  };
  var CARD_W = 600;
  var CHART_W = CARD_W - 42;
  var SANS = "font-family:'IBM Plex Sans','Segoe UI',sans-serif";
  var SLICE_COLOUR = { solar: C.SOLAR, battery: C.BATT, grid_renewable: C.REN, grid_other: C.NOTREN, grid: C.NOTREN };
  var KEY_COLOUR = { solar: C.SOLAR, battery: C.BATT, grid_renewable: C.REN, grid_other: C.NOTREN, heat: C.HEAT, hours: C.INNER };

  var CSS = [
    ':host{display:block}',
    '*{margin:0;padding:0;box-sizing:border-box}',
    '.card{width:600px;background:#0a1224;border:1px solid rgba(255,255,255,0.075);border-radius:16px;padding:18px 20px;',
    "box-shadow:0 8px 32px rgba(0,0,0,0.3), inset 0 1px 0 rgba(255,255,255,0.04);font-family:'IBM Plex Sans','Segoe UI',sans-serif;color:#e8eef8}",
    "svg text{font-family:'IBM Plex Mono',Consolas,monospace}",
    '.lbl{font-size:11px;color:#5dd0e8;text-transform:uppercase;letter-spacing:.14em;font-weight:600;opacity:.85}',
    '.hd{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}',
    '.top{display:flex;align-items:center;justify-content:flex-start;gap:70px;padding:4px 0 2px 6px}',
    '.left{flex:0 0 250px;min-width:0}',
    ".lg{display:flex;align-items:center;gap:7px;font-family:'IBM Plex Mono',Consolas,monospace;font-size:12px;color:#8a9bb4;margin-top:6px;white-space:nowrap}",
    '.lg.first{margin-top:0}',
    '.lg.gap{margin-top:12px}',
    '.lg i{width:9px;height:9px;border-radius:2px;flex-shrink:0}',
    '.lg u{text-decoration:none;color:#fff;font-weight:600;margin-left:auto}',
    '.lg u.nm{color:#8a9bb4;font-weight:400;font-size:11px}',
    ".used{font-family:'IBM Plex Mono',Consolas,monospace;font-size:11px;color:#8a9bb4;margin-top:12px}",
    '.sec{margin-top:16px;padding-top:14px;border-top:1px solid rgba(255,255,255,0.075)}',
    '.sec .lbl{margin-bottom:8px;display:flex;justify-content:space-between}',
    ".sec .lbl span{color:#8a9bb4;letter-spacing:.03em;text-transform:none;font-family:'IBM Plex Mono',Consolas,monospace;font-weight:400}",
    ".note{font-family:'IBM Plex Mono',Consolas,monospace;font-size:11px;color:#8a9bb4;line-height:1.45;margin-top:8px}",
    '.vis{margin-bottom:12px}',
    '.strip{display:flex;justify-content:space-between}',
    '.strip div{text-align:center;width:44px}',
    ".strip span{display:block;font-family:'IBM Plex Mono',Consolas,monospace;font-size:11px;color:#8a9bb4;margin:0 auto 5px;width:20px;height:20px;line-height:20px;border-radius:5px}",
    '.strip span.on{background:rgba(93,208,232,0.14);color:#5dd0e8;font-weight:600}',
    '.strip em{display:block;height:40px;line-height:40px;font-style:normal;color:#7a8699}',
    '.one{font-size:15px;color:#e8eef8;line-height:1.4;margin-top:0}'
  ].join('\n');

  function esc(t) {
    return String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function f1(x) { return x.toFixed(1); }
  function f2(x) { return x.toFixed(2); }

  // One slice of a ring from share a to share b, clockwise from 12 o'clock, butt ends (as v32).
  function arc(c, r, sw, a, b, col) {
    if (b - a <= 0) return '';
    var len = 2 * Math.PI * r;
    return '<circle cx="' + f1(c) + '" cy="' + f1(c) + '" r="' + f2(r) + '" fill="none" stroke="' + col + '" stroke-opacity="1.00" stroke-width="' + f2(sw) +
      '" stroke-dasharray="' + f2((b - a) * len) + ' ' + f2(len) + '" stroke-dashoffset="' + f2(-a * len) +
      '" transform="rotate(-90 ' + f1(c) + ' ' + f1(c) + ')"/>';
  }

  // The same slice, dashed along its length: "grid share known, split not known" (plan 7.1 ruling 1).
  function dashedArc(c, r, sw, a, b, col, k) {
    var len = 2 * Math.PI * r;
    var span = (b - a) * len;
    var d = Math.max(3 * k, 1);
    var segs = [], used = 0;
    while (used + d <= span + 1e-6) { segs.push(f2(d), f2(d)); used += 2 * d; }
    if (used < span - 1e-6) segs.push(f2(span - used));
    if (segs.length % 2 === 1) segs.push('0');
    segs.push(f2(len), '0');                      // nothing more after the slice
    return '<circle cx="' + f1(c) + '" cy="' + f1(c) + '" r="' + f2(r) + '" fill="none" stroke="' + col + '" stroke-width="' + f2(sw) +
      '" stroke-dasharray="' + segs.join(' ') + '" stroke-dashoffset="' + f2(-a * len) + '" transform="rotate(-90 ' + f1(c) + ' ' + f1(c) + ')"/>';
  }

  // Twin rings. Main ring = where the power came from. Thin line outside = heat. Inside ring = hours mined of 24.
  function donut(size, ring, centre) {
    var k = size / 108.0;
    var c = size / 2.0, ro = 44 * k, sw = 10 * k;
    var ri = 30.5 * k, swi = 7 * k;
    var rh = 51.6 * k, swh = Math.max(1.6, 2.6 * k);
    var o = ['<svg width="' + size + '" height="' + size + '" viewBox="0 0 ' + size + ' ' + size + '" role="img" style="flex-shrink:0;overflow:visible">'];
    var dashedOutline = ring.kind === 'nm' || ring.kind === 'unavailable';
    if (dashedOutline) {
      // not measured: a dashed outline where the ring would be. No colour, no share, no guess.
      o.push('<circle cx="' + f1(c) + '" cy="' + f1(c) + '" r="' + f2(44 * k) + '" fill="none" stroke="' + C.MUTED + '" stroke-width="' + f2(Math.max(1.2, 1.5 * k)) +
        '" stroke-dasharray="' + f1(4 * k) + ' ' + f1(4 * k) + '"/>');
    } else {
      o.push('<circle cx="' + f1(c) + '" cy="' + f1(c) + '" r="' + f2(ro) + '" fill="none" stroke="' + C.TRACK + '" stroke-width="' + f2(sw) + '"/>');
      ring.slices.forEach(function (s) {
        o.push(s.dashed ? dashedArc(c, ro, sw, s.from, s.to, SLICE_COLOUR[s.id], k) : arc(c, ro, sw, s.from, s.to, SLICE_COLOUR[s.id]));
      });
      if (ring.slices.length > 1) {
        ring.slices.forEach(function (s) {
          var ang = 2 * Math.PI * s.from;
          var r1 = ro - sw / 2.0 - 0.5, r2 = ro + sw / 2.0 + 0.5;
          o.push('<line x1="' + f2(c + r1 * Math.sin(ang)) + '" y1="' + f2(c - r1 * Math.cos(ang)) + '" x2="' + f2(c + r2 * Math.sin(ang)) + '" y2="' + f2(c - r2 * Math.cos(ang)) +
            '" stroke="' + C.BG + '" stroke-width="' + f1(Math.max(1.0, k)) + '"/>');
        });
      }
    }
    if (ring.heat) o.push(arc(c, rh, swh, 0, ring.heat, C.HEAT));
    o.push('<circle cx="' + f1(c) + '" cy="' + f1(c) + '" r="' + f2(ri) + '" fill="none" stroke="' + C.TRACK + '" stroke-width="' + f2(swi) + '"/>');
    o.push(arc(c, ri, swi, 0, ring.hours, C.INNER));
    if (centre) {
      var fs = size * 0.125;
      o.push('<text x="' + f1(c) + '" y="' + f1(c + fs * 0.2) + '" text-anchor="middle" font-size="' + f1(fs) + '" font-weight="700" fill="' + (centre.dim ? C.DIMC : C.HEAD) +
        '" style="' + SANS + '">' + esc(centre.text) + '</text>');
      o.push('<text x="' + f1(c) + '" y="' + f1(c + fs * 0.2 + 15) + '" text-anchor="middle" font-size="11" fill="' + C.DIMC + '">' + esc(centre.sub) + '</text>');
    }
    o.push('</svg>');
    return o.join('');
  }

  // The two meters on one line, whole watts. No figure drawn = no line at all, and no descriptor either way.
  function powerText(power) {
    power = power || {};
    var parts = [];
    [['miner', 'Miner'], ['plug', 'Plug']].forEach(function (p) {
      var w = num(power[p[0]]);
      if (w !== null) parts.push(p[1] + ' ' + Math.round(w) + ' W');
    });
    return parts.length ? parts.join(' \u00b7 ') : null;
  }

  function keyHtml(model) {
    var out = [];
    model.rows.forEach(function (r, i) {
      var cls = i === 0 ? 'first' : r.id === 'heat' ? 'gap' : '';
      var u = r.kind === 'nm' || r.kind === 'dash' ? '<u class="nm">' : '<u>';
      out.push('<div class="lg ' + cls + '"><i style="background:' + KEY_COLOUR[r.id] + '"></i>' + esc(r.label) + u + esc(r.text) + '</u></div>');
    });
    out.push('<p class="used">' + esc(model.kwhText) + '</p>');
    var pw = powerText(model.power);
    if (pw !== null) out.push('<p class="used">' + esc(pw) + '</p>');
    return out.join('');
  }

  // Contiguous mined runs as [from, to] hours. A run's first hour is mined at its end, its last hour at its start:
  // the hourly counter says how much of an hour, not when, and this reads as one run (as drawn).
  function ranges(bars) {
    var runs = [], i = 0;
    while (i < 24) {
      if (bars[i].mined > 0) {
        var j = i;
        while (j + 1 < 24 && bars[j + 1].mined > 0) j++;
        var from = j > i ? i + 1 - bars[i].mined : i;
        var to = j + bars[j].mined;
        runs.push([from, to]);
        i = j + 1;
      } else i++;
    }
    return runs;
  }

  function frame(w, h, lo, hi, ticks, padL, padR, padB, top) {
    var X = function (t) { return padL + t * (w - padL - padR) / 24.0; };
    var Y = function (c) { return top + (hi - c) / (hi - lo) * (h - padB - top); };
    var o = ['<svg width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h + '" role="img">'];
    ticks.forEach(function (t) {
      o.push('<line x1="' + padL + '" y1="' + f1(Y(t)) + '" x2="' + (w - padR) + '" y2="' + f1(Y(t)) + '" stroke="rgba(255,255,255,0.075)"/>');
      o.push('<text x="' + (padL - 6) + '" y="' + f1(Y(t) + 4) + '" text-anchor="end" font-size="11" fill="' + C.DIMC + '">' + t + 'c</text>');
    });
    [[0, '12am', 'start'], [6, '6am', 'middle'], [12, '12pm', 'middle'], [18, '6pm', 'middle'], [24, '12am', 'end']].forEach(function (p) {
      o.push('<text x="' + f1(X(p[0])) + '" y="' + (h - 4) + '" text-anchor="' + p[2] + '" font-size="11" fill="' + C.DIMC + '">' + p[1] + '</text>');
    });
    return { o: o, X: X, Y: Y };
  }

  // One bar per hour, height = price. Grey bar for the hour, purple over the part of the hour it mined.
  function barsChart(chart) {
    var w = CHART_W, h = 170;
    var fr = frame(w, h, chart.lo, chart.hi, chart.ticks, 32, 104, 20, 16);
    var X = fr.X, Y = fr.Y, o = fr.o;
    var gap = 2.0;
    var runs = ranges(chart.bars);
    chart.bars.forEach(function (b, i) {
      if (b.cents === null) return;
      var y0 = Math.min(Y(b.cents), Y(0)), y1 = Math.max(Y(b.cents), Y(0));
      var hh = Math.max(y1 - y0, 2);
      o.push('<rect x="' + f1(X(i) + gap / 2) + '" y="' + f1(y0) + '" width="' + f1(X(i + 1) - X(i) - gap) + '" height="' + f1(hh) + '" rx="1.5" fill="' + C.PRICE_OFF + '" fill-opacity=".45"/>');
      var lo = 0, hi = 0;
      runs.forEach(function (r) {
        var a = Math.max(r[0], i), z = Math.min(r[1], i + 1);
        if (z > a) { lo = a; hi = z; }
      });
      if (hi > lo) {
        var xa = X(lo) + gap / 2, xb = X(hi) - gap / 2;
        var bw = Math.max(xb - xa, 1.5);
        if (!b.split) {
          o.push('<rect x="' + f1(xa) + '" y="' + f1(y0) + '" width="' + f1(bw) + '" height="' + f1(hh) + '" rx="1.5" fill="' + C.INNER + '"/>');
        } else {
          // the first slice sits on the zero line: bottom-up for a priced hour, top-down for a negative one
          var neg = b.cents < 0, yAt = neg ? y0 : y1;
          b.split.forEach(function (s) {
            var sh = s.share * hh;
            if (!neg) yAt -= sh;
            o.push('<rect x="' + f1(xa) + '" y="' + f1(yAt) + '" width="' + f1(bw) + '" height="' + f1(sh) + '" fill="' + SLICE_COLOUR[s.id] + '"' +
              (s.dashed ? ' fill-opacity=".35" stroke="' + SLICE_COLOUR[s.id] + '" stroke-width="1" stroke-dasharray="3 2"' : '') + '/>');
            if (neg) yAt += sh;
          });
        }
      }
    });
    if (chart.paid !== null) {
      var y = Y(chart.paid);
      o.push('<line x1="' + f1(X(0)) + '" y1="' + f1(y) + '" x2="' + f1(X(24) + 6) + '" y2="' + f1(y) + '" stroke="' + C.BG + '" stroke-width="3.5" stroke-dasharray="5 4"/>');
      o.push('<line x1="' + f1(X(0)) + '" y1="' + f1(y) + '" x2="' + f1(X(24) + 6) + '" y2="' + f1(y) + '" stroke="' + C.HEAD + '" stroke-width="1.5" stroke-dasharray="5 4"/>');
      o.push('<text x="' + f1(X(24) + 10) + '" y="' + f1(y + 4.5) + '" font-size="13" font-weight="700" fill="' + C.HEAD + '" style="' + SANS + '">' + esc(chart.paidText) + '</text>');
    }
    [[chart.highest, -7, false], [chart.lowest, 15, true]].forEach(function (p) {
      var m = p[0];
      var x = Math.min(Math.max(X(m.hour + 0.5), X(0) + 34), X(24) - 34);
      var yy = p[2] ? Y(Math.min(0, m.cents)) + 13 : Y(m.cents) + p[1];
      o.push('<text x="' + f1(x) + '" y="' + f1(yy) + '" text-anchor="middle" font-size="11" fill="' + C.TEXT + '">' + esc(m.text) + '</text>');
    });
    o.push('</svg>');
    return o.join('');
  }

  // One 24 hour bar, filled where the miner ran. Needs only the miner's own readings.
  function stripChart(chart) {
    var w = CHART_W, h = 30;
    var X = function (t) { return t * w / 24.0; };
    var o = ['<svg width="' + w + '" height="' + (h + 20) + '" viewBox="0 0 ' + w + ' ' + (h + 20) + '" role="img">'];
    o.push('<rect x="0" y="0" width="' + w + '" height="' + h + '" rx="6" fill="rgba(255,255,255,0.06)"/>');
    ranges(chart.bars).forEach(function (r) {
      o.push('<rect x="' + f1(X(r[0])) + '" y="0" width="' + f1(X(r[1]) - X(r[0])) + '" height="' + h + '" rx="6" fill="' + C.INNER + '"/>');
    });
    [6, 12, 18].forEach(function (t) {
      o.push('<line x1="' + f1(X(t)) + '" y1="0" x2="' + f1(X(t)) + '" y2="' + h + '" stroke="#0a1224" stroke-opacity=".55"/>');
    });
    [[0, '12am', 'start'], [6, '6am', 'middle'], [12, '12pm', 'middle'], [18, '6pm', 'middle'], [24, '12am', 'end']].forEach(function (p) {
      o.push('<text x="' + f1(X(p[0])) + '" y="' + (h + 15) + '" text-anchor="' + p[2] + '" font-size="11" fill="' + C.DIMC + '">' + p[1] + '</text>');
    });
    o.push('</svg>');
    var vis = '<div class="vis">' + o.join('') + '</div>';
    if (chart.note === null || chart.note === undefined || chart.note === '') return vis;   // no note: the bars alone
    var note = chart.note.split('. ');
    return vis + '<p class="note" style="margin-top:0"><b style="color:#e8eef8;font-weight:600">' + esc(note[0]) + '.</b> ' + esc(note.slice(1).join('. ')) + '</p>';
  }

  function weekHtml(model) {
    var cells = model.week.map(function (d) {
      var body = d.ring === null ? '<em>·</em>' : donut(40, d.ring, null);
      return '<div><span' + (d.today ? ' class="on"' : '') + '>' + esc(d.label) + '</span>' + body + '</div>';
    });
    return '<div class="strip">' + cells.join('') + '</div>';
  }

  function sec(title, right, body) {
    return '<div class="sec"><div class="lbl">' + esc(title) + '<span>' + esc(right) + '</span></div>' + body + '</div>';
  }

  function render(model) {
    var chart = model.chart.kind === 'bars' ? barsChart(model.chart) : stripChart(model.chart);
    return '<div class="card">' +
      '<div class="hd"><div class="lbl">Mining today</div></div>' +
      '<div class="top"><div class="left">' + keyHtml(model) + '</div>' + donut(200, model.ring, model.centre) + '</div>' +
      sec('Price today', '', chart) +
      sec('This week', '', weekHtml(model)) +
      sec('Today', '', '<p class="one">' + esc(model.sentence) + '</p>') +
      '</div>';
  }

  // ---------------------------------------------------------------- data in (HA statistics)
  //
  // Call shape, HA 2026.11.3 (recorder/websocket_api.py, ws_handle_get_statistics_during_period):
  //   { type: 'recorder/statistics_during_period', start_time, end_time, statistic_ids: [...], period: 'hour', types: [...] }
  // Reply: { <statistic_id>: [ { start, end, change|mean ... } ] }; start/end are epoch milliseconds (an ISO string is tolerated).
  // Two calls: counters use 'change' (energy added in the hour), the Amber price uses 'mean' (hourly average, $/kWh).

  var COUNTERS = ['kwh', 'hours', 'heat_kwh', 'solar_kwh', 'battery_kwh', 'grid_ren_kwh', 'grid_other_kwh',
                  'grid_unsplit_kwh', 'unattributed_kwh', 'cost_cents', 'cost_unknown_kwh'];

  // The counters an hour's bar splits by source from. Same names the day uses, read per hour.
  var HOUR_SRC = ['kwh', 'solar_kwh', 'battery_kwh', 'grid_ren_kwh', 'grid_other_kwh', 'grid_unsplit_kwh', 'unattributed_kwh'];

  var LOAD_DEFAULTS = {
    entity_prefix: 'sensor.avalon_display_',
    price_entity: 'sensor.amber_haberfield_general_price',
    miner_power_entity: 'sensor.avalon_power_draw',
    // P17 hold 27/11: the Tapo plug is on the desktop PC, not the miner, so it is pointed at a
    // non-existent entity and the Plug figure draws nothing. Display only - no counter, cost,
    // solar/battery/grid split or heat figure reads the plug.
    plug_power_entity: 'sensor.avalon_plug_not_installed'
  };

  function ms(v) {
    if (typeof v === 'number') return v;
    var t = Date.parse(v);
    return isFinite(t) ? t : null;
  }

  function dayKey(d) {
    return d.getFullYear() + '-' + (d.getMonth() + 1) + '-' + d.getDate();
  }

  function sumInto(acc, key, v) {
    var n = num(v);
    if (n === null) return;
    acc[key] = (acc[key] === undefined ? 0 : acc[key]) + n;
  }

  // Pure. Turns the two statistics replies into buildModel's input. A counter with no rows is null, never 0.
  function statsToInput(counterReply, priceReply, cfg, now) {
    cfg = cfg || {};
    var prefix = cfg.entity_prefix || LOAD_DEFAULTS.entity_prefix;
    var priceId = cfg.price_entity || LOAD_DEFAULTS.price_entity;
    var todayIndex = (now.getDay() + 6) % 7;
    var monday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - todayIndex);
    var days = [];                                   // Monday first
    for (var i = 0; i < 7; i++) days.push({});
    var todayHours = [];
    for (var h = 0; h < 24; h++) {
      var hr = { price: null, mined: 0 };
      HOUR_SRC.forEach(function (n) { hr[n] = null; });      // a counter with no row for the hour is null, never 0
      todayHours.push(hr);
    }
    var todayKey = dayKey(now);

    COUNTERS.forEach(function (name) {
      var rows = (counterReply || {})[prefix + name] || [];
      rows.forEach(function (r) {
        var t = ms(r.start);
        if (t === null) return;
        var d = new Date(t);
        var idx = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - monday) / 86400000);
        if (idx < 0 || idx > 6) return;
        sumInto(days[idx], name, r.change);
        if (dayKey(d) === todayKey && name === 'hours' && num(r.change) !== null) todayHours[d.getHours()].mined = clamp01(r.change);
        if (dayKey(d) === todayKey && HOUR_SRC.indexOf(name) >= 0 && num(r.change) !== null) {
          var slot = todayHours[d.getHours()];
          slot[name] = (slot[name] === null ? 0 : slot[name]) + r.change;
        }
      });
    });

    ((priceReply || {})[priceId] || []).forEach(function (r) {
      var t = ms(r.start);
      if (t === null || num(r.mean) === null) return;
      var d = new Date(t);
      if (dayKey(d) === todayKey) todayHours[d.getHours()].price = r.mean;   // $/kWh, as Amber sends it
    });

    function dayOrNull(acc) {
      var any = false, out = {};
      COUNTERS.forEach(function (n) { out[n] = acc[n] === undefined ? null : acc[n]; if (acc[n] !== undefined) any = true; });
      return any ? out : null;
    }

    var week = days.map(dayOrNull);
    var today = week[todayIndex];
    if (today) today.hourly = todayHours;
    return { todayIndex: todayIndex, today: today, week: week };
  }

  // Live power, read from hass.states (not statistics): the miner's own figure and the plug, side by side.
  // A state that cannot be read is null, never 0. Three of the test stubs carry no .states at all.
  function powerNow(hass, cfg) {
    cfg = cfg || {};
    var states = hass && hass.states ? hass.states : {};
    function read(id) {
      var st = states[id];
      var raw = st ? st.state : null;
      if (typeof raw === 'number') return isFinite(raw) ? raw : null;
      if (typeof raw !== 'string' || raw.trim() === '' || raw === 'unavailable' || raw === 'unknown') return null;
      var n = Number(raw);
      return isFinite(n) ? n : null;
    }
    return {
      miner: read(cfg.miner_power_entity || LOAD_DEFAULTS.miner_power_entity),
      plug: read(cfg.plug_power_entity || LOAD_DEFAULTS.plug_power_entity)
    };
  }

  // Reads through the hass object only (callWS = HA's own websocket, the same one the frontend uses). Returns a promise of input.
  function loadInput(hass, cfg, now) {
    cfg = cfg || {};
    var prefix = cfg.entity_prefix || LOAD_DEFAULTS.entity_prefix;
    var priceId = cfg.price_entity || LOAD_DEFAULTS.price_entity;
    var todayIndex = (now.getDay() + 6) % 7;
    var start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - todayIndex).toISOString();
    var end = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1).toISOString();
    var ids = COUNTERS.map(function (n) { return prefix + n; });
    var counters = hass.callWS({ type: 'recorder/statistics_during_period', start_time: start, end_time: end,
                                 statistic_ids: ids, period: 'hour', types: ['change'] });
    var price = hass.callWS({ type: 'recorder/statistics_during_period', start_time: start, end_time: end,
                              statistic_ids: [priceId], period: 'hour', types: ['mean'] });
    return Promise.all([counters, price]).then(function (r) {
      var input = statsToInput(r[0], r[1], cfg, now);
      input.power = powerNow(hass, cfg);
      return input;
    });
  }

  // ---------------------------------------------------------------- the element

  var REFRESH_MS = 5 * 60 * 1000;

  // One refresh. ctl carries _cfg, _last, _busy. Whatever happens (a reject, or a throw while building or drawing),
  // _busy is cleared and the unavailable state is drawn, so the next refresh window always loads again.
  function refresh(ctl, hass, draw, nowMs) {
    if (ctl._busy || nowMs - ctl._last < REFRESH_MS) return null;
    ctl._busy = true;
    ctl._last = nowMs;
    var cfg = ctl._cfg;
    function unavailable() {
      var d = new Date(nowMs);
      draw(buildModel({ todayIndex: (d.getDay() + 6) % 7, today: null, week: [] }, cfg));   // unreadable = "not measured", never a guess
    }
    function done() { ctl._busy = false; }
    return loadInput(hass, cfg, new Date(nowMs)).then(function (input) {
      draw(buildModel(input, cfg));
    }).catch(function () {
      unavailable();
    }).then(done, done);
  }

  if (typeof customElements !== 'undefined' && typeof HTMLElement !== 'undefined' && !customElements.get('avalon-card')) {
    class AvalonCard extends HTMLElement {
      constructor() {
        super();
        this._cfg = {};
        this._last = 0;
        this._busy = false;
        this._root = this.attachShadow({ mode: 'open' });
      }
      setConfig(config) {
        this._cfg = config || {};
        this._last = 0;
      }
      getCardSize() { return 8; }
      set hass(hass) {
        this._hass = hass;
        var self = this;
        refresh(this, hass, function (model) { self._draw(model); }, Date.now());
      }
      _draw(model) {
        this._root.innerHTML = '<style>' + CSS + '</style>' + render(model);
      }
    }
    customElements.define('avalon-card', AvalonCard);
    if (typeof window !== 'undefined') {
      window.customCards = window.customCards || [];
      window.customCards.push({ type: 'avalon-card', name: 'Avalon card', description: 'Mining today: sources, price, week. Read-only.' });
    }
  }

  var api = { buildModel: buildModel, render: render, CSS: CSS, DEFAULTS: DEFAULTS, statsToInput: statsToInput, loadInput: loadInput, refresh: refresh, COUNTERS: COUNTERS, powerNow: powerNow };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.AvalonCard = api;
})(typeof window !== 'undefined' ? window : this);
