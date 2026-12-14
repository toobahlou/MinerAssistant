/* Avalon display card for Home Assistant. Plain JavaScript, no framework, no build step.
 *
 * Read-only: it draws figures, it sends nothing anywhere. No token, no login code, no request outside HA.
 * The share view builds the picture and text locally. With clipboard support, Post to X copies the PNG
 * before opening the text link. The card itself makes no request.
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
    nm_threshold: 0.05,  // more than this share of a day's kWh unattributed (or price unknown) reads "not measured"
    share_heat: true     // false keeps heating off the share picture and its text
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
  function analyse(d, cfg, spanHours) {
    var f = readDay(d);
    if (!f) return { state: 'unavailable', ring: emptyRing('unavailable') };

    var thr = cfg.nm_threshold + EPS;
    var out = { state: 'ok', f: f };
    out.span = spanHours || 24;
    var hoursShare = clamp01(f.hours / out.span);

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
    rows.push({ id: 'hours', label: 'Hours mined', text: trim1(f.hours) + ' of ' + an.span, kind: 'value' });
    return rows;
  }

  // ---------------------------------------------------------------- chart
  // Power today (AVALON-MENU-17, Todd 30/11): one bar per hour = the miner's average watts that hour,
  // filled by where the power came from. No price on the chart.

  var PIECE_IDS = ['solar', 'battery', 'grid_renewable', 'grid_other', 'grid_unsplit', 'unattributed'];
  var PIECE_SRC = ['solar_kwh', 'battery_kwh', 'grid_ren_kwh', 'grid_other_kwh', 'grid_unsplit_kwh', 'unattributed_kwh'];
  var NOT_KNOWN = ['grid_unsplit', 'unattributed'];
  var NOT_KNOWN_MIN_W = 1;         // a leftover under this is not drawn; the key names a not-known piece only from this.
                                   // A logged unattributed piece is still drawn as logged, however small.

  // One hour's bar: kWh in the hour x 1000 = average watts. The hour still running has no row yet, so no bar.
  // Pieces are as logged, bottom to top, no threshold, no rescaling, except at the two edges:
  //   - counters that add up to more than the kWh are cut off at the bar's top (the stack never outgrows its bar);
  //   - kWh the six counters miss by 1 W or more is "source not known" on top, the key's own 1 W floor.
  function hourSplit(src) {
    var kwh = src ? num(src.kwh) : null;
    if (kwh === null || kwh <= 0) return { watts: kwh === null ? null : 0, pieces: [] };
    var k = 1000;
    var watts = kwh * k;
    for (var i = 0; i < 4; i++) {
      if (num(src[PIECE_SRC[i]]) === null) return { watts: watts, pieces: [{ id: 'unattributed', watts: watts }] };
    }
    var pieces = [], sum = 0;
    PIECE_IDS.forEach(function (id, j) {
      var v = orZero(src[PIECE_SRC[j]]) * k;
      if (j === 5 && watts - sum - v >= NOT_KNOWN_MIN_W) v = watts - sum;
      v = Math.min(v, watts - sum);
      if (v > 0) { pieces.push({ id: id, watts: v }); sum += v; }
    });
    return { watts: watts, pieces: pieces };
  }

  function buildChart(today) {
    var hourly = today && today.hourly && today.hourly.length === 24 ? today.hourly : null;
    var bars = [], seen = {};
    for (var h = 0; h < 24; h++) {
      var src = hourly ? hourly[h] : null;
      var hs = hourSplit(src);
      hs.pieces.forEach(function (p) { if (NOT_KNOWN.indexOf(p.id) >= 0 && p.watts >= NOT_KNOWN_MIN_W) seen[p.id] = true; });
      bars.push({ hour: h, watts: hs.watts, pieces: hs.pieces, mined: src && num(src.mined) !== null ? clamp01(src.mined) : 0 });
    }
    return {
      kind: hourly ? 'bars' : 'strip',
      note: null,
      bars: bars,
      notKnown: NOT_KNOWN.filter(function (id) { return seen[id]; }),
      top: 880,
      ticks: [0, 400, 800]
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
        chart: buildChart(null),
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
      chart: buildChart(today),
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
    TRACK: 'rgba(255,255,255,0.06)',
    SOLAR: '#f0a030', BATT: '#30e0e8', REN: '#50dc8c', NOTREN: '#b4bfd0', HEAT: '#e83e5c', INNER: '#a78bfa',
    UNSPLIT: '#5f6c84'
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
    '.one{font-size:15px;color:#e8eef8;line-height:1.4;margin-top:0}',
    // share: the header button takes no extra height; the rest is the share view
    ".sbtn{font-family:'IBM Plex Mono',Consolas,monospace;font-size:12px;color:#5dd0e8;background:transparent;border:1px solid rgba(93,208,232,0.35);border-radius:6px;padding:0 9px;line-height:18px;margin:-3px 0;cursor:pointer}",
    '.sbtn:disabled,.second:disabled,.primary.off{opacity:.4;cursor:default}',
    '.seg{display:inline-flex;border:1px solid rgba(255,255,255,0.12);border-radius:8px;overflow:hidden;margin:2px 0 12px}',
    ".seg button{font-family:'IBM Plex Mono',Consolas,monospace;font-size:12px;color:#8a9bb4;background:transparent;border:0;padding:6px 14px;cursor:pointer}",
    '.seg button.on{background:rgba(93,208,232,0.14);color:#5dd0e8;font-weight:600}',
    '.pic{display:block;width:558px;height:314px;border-radius:8px;border:1px solid rgba(255,255,255,0.075)}',
    ".hint{font-family:'IBM Plex Mono',Consolas,monospace;font-size:11px;color:#8a9bb4;line-height:1.45;margin-top:8px}",
    '.txt{display:block;width:558px;margin-top:14px;background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.10);border-radius:8px;padding:10px 12px;',
    "font-family:'IBM Plex Sans','Segoe UI',sans-serif;font-size:14px;line-height:1.45;color:#e8eef8;resize:none}",
    ".cnt{font-family:'IBM Plex Mono',Consolas,monospace;font-size:11px;color:#8a9bb4;text-align:right;margin-top:5px}",
    '.acts{display:flex;gap:10px;margin-top:10px}',
    ".primary,.second{font-family:'IBM Plex Sans','Segoe UI',sans-serif;font-size:14px;border-radius:8px;height:34px;padding:0 16px;cursor:pointer}",
    '.primary{font-weight:600;background:#5dd0e8;color:#0a1224;text-decoration:none;display:inline-flex;align-items:center}',
    '.second{background:transparent;color:#e8eef8;border:1px solid rgba(255,255,255,0.18)}'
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

  var PIECE_COLOUR = { solar: C.SOLAR, battery: C.BATT, grid_renewable: C.REN, grid_other: C.NOTREN, grid_unsplit: C.UNSPLIT };
  var NOT_KNOWN_LABEL = { grid_unsplit: 'Grid, mix not known', unattributed: 'Source not known' };

  // One bar per hour, height = the hour's average watts on a fixed 0-880 W axis, filled by source, solar lowest.
  // "Source not known" is a dashed outline with no fill, the card's mark for not measured (menu17.py).
  function barsChart(chart) {
    var w = CHART_W, h = 170, padL = 46, padR = 16, padB = 20, top = 26;
    var base = h - padB;
    var X = function (t) { return padL + t * (w - padL - padR) / 24.0; };
    var Y = function (v) { return base - Math.min(Math.max(v, 0), chart.top) / chart.top * (base - top); };
    var o = ['<svg width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h + '" role="img">'];
    chart.ticks.forEach(function (t) {
      o.push('<line x1="' + padL + '" y1="' + f1(Y(t)) + '" x2="' + (w - padR) + '" y2="' + f1(Y(t)) + '" stroke="rgba(255,255,255,' + (t === 0 ? '0.16' : '0.075') + ')" data-tick="' + t + '"/>');
      o.push('<text x="' + (padL - 6) + '" y="' + f1(Y(t) + 4) + '" text-anchor="end" font-size="11" fill="' + C.DIMC + '">' + t + ' W</text>');
    });
    [[0, '12am', 'start'], [6, '6am', 'middle'], [12, '12pm', 'middle'], [18, '6pm', 'middle'], [24, '12am', 'end']].forEach(function (p) {
      o.push('<text x="' + f1(X(p[0])) + '" y="' + (h - 4) + '" text-anchor="' + p[2] + '" font-size="11" fill="' + C.DIMC + '">' + p[1] + '</text>');
    });
    var gap = 2.0;
    chart.bars.forEach(function (b, i) {
      if (!b.pieces.length) return;
      var xa = X(i) + gap / 2, bw = X(i + 1) - X(i) - gap;
      var hh = base - Y(b.watts), k = hh / b.watts, yb = base;
      b.pieces.forEach(function (p) {
        var sh = p.watts * k;
        var at = ' x="' + f1(xa) + '" y="' + f2(yb - sh) + '" width="' + f1(bw) + '" height="' + f2(sh) + '" data-hour="' + i + '" data-piece="' + p.id + '"';
        o.push(p.id === 'unattributed'
          ? '<rect' + at + ' fill="none" stroke="' + C.DIMC + '" stroke-width="1" stroke-dasharray="3 2.5"/>'
          : '<rect' + at + ' fill="' + PIECE_COLOUR[p.id] + '"/>');
        yb -= sh;
      });
    });
    o.push('</svg>');
    var vis = o.join('');
    if (!chart.notKnown.length) return vis;
    var key = chart.notKnown.map(function (id, n) {
      var gapL = 'margin:0 6px 0 ' + (n ? 18 : 0) + 'px';
      var sw = id === 'unattributed'
        ? '<b style="display:inline-block;width:9px;height:9px;border:1px dashed ' + C.DIMC + ';vertical-align:-1px;' + gapL + '"></b>'
        : '<b style="display:inline-block;width:10px;height:10px;background:' + C.UNSPLIT + ';vertical-align:-1px;' + gapL + '"></b>';
      return sw + esc(NOT_KNOWN_LABEL[id]);
    }).join('');
    return vis + '<p class="note pkey">' + key + '</p>';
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
      '<div class="hd"><div class="lbl">Mining today</div><button type="button" class="sbtn" data-act="share"' +
      (model.state === 'unavailable' ? ' disabled' : '') + '>Share</button></div>' +
      '<div class="top"><div class="left">' + keyHtml(model) + '</div>' + donut(200, model.ring, model.centre) + '</div>' +
      sec('Power today', '', chart) +
      sec('This week', '', weekHtml(model)) +
      sec('Today', '', '<p class="one">' + esc(model.sentence) + '</p>') +
      '</div>';
  }

  // ================================================================ share (SHARE-1)
  // The card's figures as a 1200 x 675 picture and a text for X. Today is the card's own model. This week is the
  // card's own week (Monday to today), its counters summed and run through the same analyse().

  // The week's counters. A day with no figures is skipped. A counter not read on a day that mined stays not read,
  // except the three a single day reads as 0 (readDay): there the other days' figures must not be lost.
  var UNREAD_IS_ZERO = ['grid_unsplit_kwh', 'unattributed_kwh', 'cost_unknown_kwh'];

  function weekInput(input) {
    input = input || {};
    var todayIndex = typeof input.todayIndex === 'number' ? input.todayIndex : 0;
    var sum = {}, any = false;
    COUNTERS.forEach(function (n) { sum[n] = 0; });
    for (var i = 0; i <= todayIndex; i++) {
      var d = (i === todayIndex && input.today) || (input.week || [])[i];
      if (!d) continue;
      any = true;
      var idle = num(d.kwh) !== null && d.kwh <= 0;
      COUNTERS.forEach(function (n) {
        if (sum[n] === null) return;
        if (num(d[n]) !== null) sum[n] += d[n];
        else if (!idle && UNREAD_IS_ZERO.indexOf(n) < 0) sum[n] = null;
      });
    }
    return any ? sum : null;
  }

  // buildModel's shape for the week. No hourly chart and no live figures; the day strip is the card's own.
  function weekModel(input, config) {
    var cfg = cfgOf(config);
    var day = buildModel(input, config);
    var todayIndex = input && typeof input.todayIndex === 'number' ? input.todayIndex : 0;
    var an = analyse(weekInput(input), cfg, 24 * (todayIndex + 1));
    if (an.state === 'unavailable') return { state: 'unavailable', rows: [], kwhText: NM, ring: an.ring, centre: { text: DASH, sub: 'avg c/kWh', dim: true }, week: day.week };
    return {
      state: an.state,
      rows: keyRows(an),
      kwhText: trim1(an.f.kwh) + ' kWh used',
      ring: an.ring,
      centre: an.priceOk ? { text: fmtCents(an.paid), sub: 'avg c/kWh', dim: false } : { text: DASH, sub: 'avg c/kWh', dim: true },
      week: day.week
    };
  }

  var MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  var WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];

  // "Friday 11 December 2026", or the week "7 to 11 December 2026". Dates only, no clock times.
  function shareLabel(period, now) {
    var full = function (d) { return d.getDate() + ' ' + MONTHS[d.getMonth()] + ' ' + d.getFullYear(); };
    if (period !== 'week') return WEEKDAYS[now.getDay()] + ' ' + full(now);
    var mon = new Date(now.getFullYear(), now.getMonth(), now.getDate() - (now.getDay() + 6) % 7);
    if (mon.getDate() === now.getDate() && mon.getMonth() === now.getMonth()) return full(now);
    if (mon.getFullYear() !== now.getFullYear()) return full(mon) + ' to ' + full(now);
    if (mon.getMonth() !== now.getMonth()) return mon.getDate() + ' ' + MONTHS[mon.getMonth()] + ' to ' + full(now);
    return mon.getDate() + ' to ' + full(now);
  }

  // A share for the text: the card's rounding, except that it never says 0% or 100% unless that is exact.
  function textPct(share, rounded) {
    var n = rounded === undefined ? round(share * 100) : rounded;
    if (share > 1e-6 && n < 1) n = 1;
    if (share < 1 - 1e-6 && n > 99) n = 99;
    if (share >= 1 - 1e-6) n = 100;
    return n;
  }

  // Plain ASCII sentences from the model's own figures. A figure that is missing drops its sentence.
  function shareText(model, period, config) {
    var cfg = cfgOf(config);
    var week = period === 'week';
    if (!model || model.state === 'unavailable') return '';
    if (model.state === 'off') return 'My home bitcoin miner did not run ' + (week ? 'this week.' : 'today.');
    var rows = {};
    model.rows.forEach(function (r) { rows[r.id] = r; });
    var hours = rows.hours.text.split(' of ')[0];
    var out = [(week ? 'This week' : 'Today') + ' my home bitcoin miner ran ' + hours + (hours === '1' ? ' hour' : ' hours') +
      ' on ' + model.kwhText.replace(' used', '') + '.'];

    var share = {};
    model.ring.slices.forEach(function (s) { share[s.id] = s.to - s.from; });
    var pct = function (id) { return textPct(share[id], parseInt(rows[id].text, 10)); };

    if (model.ring.kind === 'ok') {
      var parts = [], rounded = 0, total = 0;
      [['solar', 'solar'], ['battery', 'battery'], ['grid_renewable', 'renewable grid']].forEach(function (p) {
        rounded += parseInt(rows[p[0]].text, 10);
        if (share[p[0]] > 1e-6) { total += share[p[0]]; parts.push(pct(p[0]) + '% ' + p[1]); }
      });
      out.push(textPct(total, rounded) + '% of that power was renewable' + (parts.length ? ': ' + parts.join(', ') : '') + '.');
    } else if (model.ring.kind === 'ren_missing') {
      var some = ['solar', 'battery'].filter(function (id) { return share[id] > 1e-6; });
      if (some.length) {
        out.push(pct(some[0]) + '% of that power was ' + some[0] + (some[1] ? ' and ' + pct(some[1]) + '% ' + some[1] : '') + '.');
      }
    }
    if (!model.centre.dim) {
      out.push('Average cost ' + model.centre.text + ' a kWh' + (model.centre.text.charAt(0) === '-' ? ': it was paid to use power.' : '.'));
    }
    if (cfg.share_heat !== false && model.ring.heat > 1e-6) out.push(textPct(model.ring.heat) + '% of it also heated a room.');
    return out.join(' ');
  }

  // ---- the picture: pure SVG, the card's own rings. No foreignObject and nothing fetched, so a canvas can read it.

  var MONO = "font-family:'IBM Plex Mono',Consolas,monospace";

  function placed(svg, x, y, size) {   // a donut() svg (it has a viewBox) at x, y, scaled to size
    return svg.replace(/^<svg width="\d+" height="\d+"/, '<svg x="' + f1(x) + '" y="' + f1(y) + '" width="' + size + '" height="' + size + '"');
  }

  function svgText(x, y, size, fill, text, extra) {
    return '<text x="' + f1(x) + '" y="' + f1(y) + '" font-size="' + size + '" fill="' + fill + '"' + (extra || '') + '>' + esc(text) + '</text>';
  }

  function pictureKey(model, rows, y, pitch, size) {
    // "not measured" is long: the key widens so it clears the longest label in the widest font (0.6 em a letter)
    var wide = rows.some(function (r) { return r.kind === 'nm'; });
    var o = [], x0 = wide ? 570 : 590, x1 = wide ? 1130 : 1100;
    var hasHeat = rows.some(function (r) { return r.id === 'heat'; });
    rows.forEach(function (r) {
      if (r.id === (hasHeat ? 'heat' : 'hours')) y += 16;      // the gap under the four sources
      var nm = r.kind === 'nm' || r.kind === 'dash';
      o.push('<rect x="' + x0 + '" y="' + f1(y - size * 0.62) + '" width="16" height="16" rx="3" fill="' + KEY_COLOUR[r.id] + '"/>');
      o.push(svgText(x0 + 30, y, size, C.DIMC, r.label));
      o.push(svgText(x1, y, nm ? size - 6 : size, nm ? C.DIMC : C.HEAD, r.text, ' text-anchor="end" font-weight="' + (nm ? 400 : 600) + '"'));
      y += pitch;
    });
    o.push(svgText(x0, y + 8, size - 6, C.DIMC, model.kwhText));
    return o.join('');
  }

  // One line where it fits, else two, broken after a sentence or the word nearest the middle.
  function pictureSentence(text) {
    var style = ' style="' + SANS + '"';
    if (text.length <= 64) return svgText(64, 608, 32, C.TEXT, text, style);
    var cut = text.indexOf('. ') + 1;
    if (cut <= 0 || cut > 64 || text.length - cut > 65) cut = text.lastIndexOf(' ', Math.ceil(text.length / 2) + 6);
    return svgText(64, 592, 30, C.TEXT, text.slice(0, cut), style) + svgText(64, 636, 30, C.TEXT, text.slice(cut + 1), style);
  }

  function pictureWeek(model, noHeat) {
    var o = [], w = 1072 / 7;
    model.week.forEach(function (d, i) {
      var cx = 64 + w * i + w / 2;
      if (d.today) o.push('<rect x="' + f1(cx - 18) + '" y="497" width="36" height="32" rx="7" fill="rgba(93,208,232,0.14)"/>');
      o.push(svgText(cx, 520, 20, d.today ? '#5dd0e8' : C.DIMC, d.label, ' text-anchor="middle" font-weight="' + (d.today ? 600 : 400) + '"'));
      if (d.ring === null) o.push(svgText(cx, 600, 30, '#7a8699', '·', ' text-anchor="middle"'));
      else o.push(placed(donut(40, noHeat(d.ring), null), cx - 46, 542, 92));
    });
    return o.join('');
  }

  function renderSharePicture(model, period, label, config) {
    var cfg = cfgOf(config);
    var week = period === 'week';
    var heatOn = cfg.share_heat !== false;
    var noHeat = function (ring) {
      if (heatOn) return ring;
      var r = {};
      for (var k in ring) r[k] = ring[k];
      r.heat = 0;
      return r;
    };
    var rows = model.rows.filter(function (r) { return heatOn || r.id !== 'heat'; });
    var o = ['<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="675" viewBox="0 0 1200 675">',
      // page CSS does not reach an SVG used as an image, so it carries its own font
      '<style>text{' + MONO + '}</style><rect width="1200" height="675" fill="' + C.BG + '"/>',
      svgText(64, 80, 22, '#5dd0e8', week ? 'MINING THIS WEEK' : 'MINING TODAY', ' font-weight="600" fill-opacity=".85" letter-spacing="3" style="' + SANS + '"'),
      svgText(1136, 80, 22, C.DIMC, label, ' text-anchor="end"')];
    var size = week ? 320 : 350;
    o.push(placed(donut(200, noHeat(model.ring), model.centre), week ? 128 : 118, week ? 118 : 128, size));
    o.push(pictureKey(model, rows, week ? 162 : 176, week ? 46 : 52, week ? 27 : 28));
    var rule = week ? 484 : 544;
    o.push('<line x1="64" y1="' + rule + '" x2="1136" y2="' + rule + '" stroke="rgba(255,255,255,0.075)" stroke-width="2"/>');
    o.push(week ? pictureWeek(model, noHeat) : pictureSentence(model.sentence));
    o.push('</svg>');
    return o.join('');
  }

  var SHARE_IMAGE_FALLBACK = 'To add the picture: right-click it, choose Copy image, then paste it into your post.';
  var SHARE_IMAGE_COPY = 'Post to X copies the picture and opens X with the text in. Press Ctrl+V in the post to add the picture.';
  var SHARE_COPY_TIMEOUT_MS = 2000;

  // The share view's markup. The element wires the buttons.
  function shareImageHint(canCopyPicture) {
    return canCopyPicture ? SHARE_IMAGE_COPY : SHARE_IMAGE_FALLBACK;
  }
  function renderShareView(view) {
    var week = view.period === 'week';
    var text = view.text;
    var tab = function (id, name, on) { return '<button type="button" data-act="' + id + '"' + (on ? ' class="on"' : '') + '>' + name + '</button>'; };
    return '<div class="card">' +
      '<div class="hd"><div class="lbl">Share</div><button type="button" class="sbtn" data-act="back">Back</button></div>' +
      '<div class="seg">' + tab('today', 'Today', !week) + tab('week', 'This week', week) + '</div>' +
      (text ? '<img class="pic" alt="' + esc(text) + '" src="' + esc(view.src) + '">' +
        '<p class="hint">' + shareImageHint(view.canCopyPicture) + '</p>' : '<p class="hint">' + NM + '</p>') +
      '<textarea class="txt" rows="4" readonly>' + esc(text) + '</textarea>' +
      '<p class="cnt">' + text.length + '/280</p>' +
      '<div class="acts">' +
      (text ? '<a class="primary"' + (view.canCopyPicture ? ' data-act="post"' : '') + ' href="https://x.com/intent/post?text=' + encodeURIComponent(text) + '" target="_blank" rel="noopener noreferrer">Post to X</a>'
            : '<a class="primary off" aria-disabled="true">Post to X</a>') +
      '<button type="button" class="second" data-act="copy"' + (text ? '' : ' disabled') + '>Copy text</button></div>' +
      '<p class="hint msg"></p></div>';
  }

  // ---------------------------------------------------------------- data in (HA statistics)
  //
  // Call shape, HA 2026.11.3 (recorder/websocket_api.py, ws_handle_get_statistics_during_period):
  //   { type: 'recorder/statistics_during_period', start_time, end_time, statistic_ids: [...], period: 'hour', types: [...] }
  // Reply: { <statistic_id>: [ { start, end, change|mean ... } ] }; start/end are epoch milliseconds (an ISO string is tolerated).
  // One call: the counters, 'change' (energy added in the hour). The price is not read (Power today, 30/11).

  var COUNTERS = ['kwh', 'hours', 'heat_kwh', 'solar_kwh', 'battery_kwh', 'grid_ren_kwh', 'grid_other_kwh',
                  'grid_unsplit_kwh', 'unattributed_kwh', 'cost_cents', 'cost_unknown_kwh'];

  // The counters an hour's bar splits by source from. Same names the day uses, read per hour.
  var HOUR_SRC = ['kwh', 'solar_kwh', 'battery_kwh', 'grid_ren_kwh', 'grid_other_kwh', 'grid_unsplit_kwh', 'unattributed_kwh'];

  var LOAD_DEFAULTS = {
    entity_prefix: 'sensor.avalon_display_',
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

  // Pure. Turns the statistics reply into buildModel's input. A counter with no rows is null, never 0.
  function statsToInput(counterReply, cfg, now) {
    cfg = cfg || {};
    var prefix = cfg.entity_prefix || LOAD_DEFAULTS.entity_prefix;
    var todayIndex = (now.getDay() + 6) % 7;
    var monday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - todayIndex);
    var days = [];                                   // Monday first
    for (var i = 0; i < 7; i++) days.push({});
    var todayHours = [];
    for (var h = 0; h < 24; h++) {
      var hr = { mined: 0 };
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
    var todayIndex = (now.getDay() + 6) % 7;
    var start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - todayIndex).toISOString();
    var end = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1).toISOString();
    var ids = COUNTERS.map(function (n) { return prefix + n; });
    var counters = hass.callWS({ type: 'recorder/statistics_during_period', start_time: start, end_time: end,
                                 statistic_ids: ids, period: 'hour', types: ['change'] });
    return counters.then(function (r) {
      var input = statsToInput(r, cfg, now);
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
      draw(buildModel(input, cfg), input);
    }).catch(function () {
      unavailable();
    }).then(done, done);
  }

  // The SVG as a PNG data URL, which right-click Copy image takes cleanly. If the canvas refuses, the SVG stays.
  function toPng(svgUrl, cb) {
    var img = new Image();
    img.onload = function () {
      try {
        var cv = document.createElement('canvas');
        cv.width = 1200;
        cv.height = 675;
        cv.getContext('2d').drawImage(img, 0, 0, 1200, 675);
        cb(cv.toDataURL('image/png'));
      } catch (e) { cb(svgUrl); }
    };
    img.onerror = function () { cb(svgUrl); };
    img.src = svgUrl;
  }

  function copyablePng(src) {
    var prefix = 'data:image/png;base64,';
    if (!window.isSecureContext || !navigator.clipboard ||
        typeof navigator.clipboard.write !== 'function' || typeof ClipboardItem !== 'function' ||
        src.indexOf(prefix) !== 0) return null;
    var binary = atob(src.slice(prefix.length));
    var bytes = Uint8Array.from(binary, function (char) { return char.charCodeAt(0); });
    return new Blob([bytes], { type: 'image/png' });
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
        this._share = null;
      }
      getCardSize() { return 8; }
      set hass(hass) {
        this._hass = hass;
        var self = this;
        refresh(this, hass, function (model, input) { self._draw(model, input); }, Date.now());
      }
      // While the share view is open a refresh only stores the new figures: the picture and text stay as opened.
      _draw(model, input) {
        this._model = model;
        this._input = input || null;
        this._at = new Date(this._last || Date.now());
        if (!this._share) this._paintCard();
      }
      _on(act, fn) {
        var el = this._root.querySelector('[data-act="' + act + '"]');
        if (el) el.addEventListener('click', fn);
      }
      _paintCard() {
        var self = this;
        this._root.innerHTML = '<style>' + CSS + '</style>' + render(this._model);
        this._on('share', function () {
          self._share = { period: 'today', day: self._model, week: weekModel(self._input, self._cfg), at: self._at, png: {} };
          self._paintShare();
        });
      }
      _paintShare() {
        var self = this, s = this._share, period = s.period;
        var model = period === 'week' ? s.week : s.day;
        var text = shareText(model, period, this._cfg);
        var svg = text ? renderSharePicture(model, period, shareLabel(period, s.at), this._cfg) : '';
        var svgUrl = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
        var picture = s.png[period];
        this._root.innerHTML = '<style>' + CSS + '</style>' + renderShareView({
          period: period, text: text, src: picture ? picture.src : svgUrl,
          canCopyPicture: !!(text && picture && picture.blob)
        });
        this._on('back', function () { self._share = null; self._paintCard(); });
        this._on('today', function () { s.period = 'today'; self._paintShare(); });
        this._on('week', function () { s.period = 'week'; self._paintShare(); });
        this._on('copy', function () { self._copy(text); });
        if (s.postFailure) this._showPostFailure(s);
        if (!text) return;
        if (picture) {
          if (picture.blob) this._on('post', function (event) { self._postPicture(event, picture.blob); });
          return;
        }
        toPng(svgUrl, function (png) {
          if (s.png[period]) return;
          var blob = copyablePng(png);
          s.png[period] = { src: png, blob: blob };
          if (self._share !== s || s.period !== period) return;
          self._root.querySelector('.pic').src = png;
          if (!blob) return;
          self._root.querySelector('.hint').textContent = shareImageHint(true);
          self._root.querySelector('.primary').setAttribute('data-act', 'post');
          self._on('post', function (event) { self._postPicture(event, blob); });
        });
      }
      async _postPicture(event, blob) {
        event.preventDefault();
        if (this._postingPicture || event.detail > 1) return;
        this._postingPicture = true;
        var s = this._share;
        var post = { href: event.currentTarget.href, period: s.period };
        var timer;
        s.postFailure = null;
        this._root.querySelector('.msg').textContent = '';
        try {
          var deadline = new Promise(function (resolve, reject) {
            timer = setTimeout(reject, SHARE_COPY_TIMEOUT_MS);
          });
          await Promise.race([deadline, navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])]);
        } catch (e) {
          s.postFailure = post;
          if (this._share === s) this._showPostFailure(s);
        } finally {
          clearTimeout(timer);
          this._postingPicture = false;
          window.open(post.href, '_blank', 'noopener,noreferrer');
        }
      }
      _showPostFailure(s) {
        var post = s.postFailure;
        var label = post.period === 'week' ? 'This week' : 'Today';
        var msg = this._root.querySelector('.msg');
        var link = document.createElement('a');
        link.href = post.href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.style.color = 'inherit';
        link.textContent = 'Open ' + label + ' post on X';
        msg.textContent = 'Could not copy the ' + label + ' picture. ' +
          (s.period === post.period ? '' : 'Select ' + label + ' first. ') + SHARE_IMAGE_FALLBACK + ' ';
        msg.appendChild(link);
      }
      _copy(text) {
        var root = this._root;
        var button = root.querySelector('[data-act="copy"]');
        var box = root.querySelector('.txt');
        var msg = root.querySelector('.msg');
        function done() {
          button.textContent = 'Copied';
          setTimeout(function () { button.textContent = 'Copy text'; }, 2000);
        }
        function old() {                // plain http has no navigator.clipboard, so this is the usual route
          box.removeAttribute('readonly');
          box.select();
          box.setSelectionRange(0, text.length);
          var ok = false;
          try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
          box.setAttribute('readonly', '');
          if (ok) done();
          else msg.textContent = 'Select the text and press Ctrl+C.';
        }
        if (window.isSecureContext && navigator.clipboard) navigator.clipboard.writeText(text).then(done, old);
        else old();
      }
    }
    customElements.define('avalon-card', AvalonCard);
    if (typeof window !== 'undefined') {
      window.customCards = window.customCards || [];
      window.customCards.push({ type: 'avalon-card', name: 'Avalon card', description: 'Mining today: sources, power, week. Read-only.' });
    }
  }

  var api = { buildModel: buildModel, render: render, CSS: CSS, DEFAULTS: DEFAULTS, statsToInput: statsToInput, loadInput: loadInput, refresh: refresh, COUNTERS: COUNTERS, powerNow: powerNow,
              weekInput: weekInput, weekModel: weekModel, shareLabel: shareLabel, shareText: shareText, renderSharePicture: renderSharePicture, renderShareView: renderShareView };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.AvalonCard = api;
})(typeof window !== 'undefined' ? window : this);
