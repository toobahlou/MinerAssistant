// Fixtures for the Avalon card. Plain data, no HA. Used by buildmodel.test.js (Node) and harness.html (browser).
//
// Every number is an EXAMPLE taken from the frozen drawings (AVALON-MENU-14 / -15, menu14.py, menu15.py), not a live reading.
// Shape of one day (the figures the P2 counters will give, in kWh, hours and cents):
//   kwh, hours, heat_kwh, solar_kwh, battery_kwh, grid_ren_kwh, grid_other_kwh, grid_unsplit_kwh, unattributed_kwh,
//   cost_cents, cost_unknown_kwh
// Today also carries hourly[24] = { price: $/kWh or null, mined: hours mined in that hour, 0..1 }.
// Amber's price arrives in $/kWh, so the hourly prices below are dollars (the drawings' cents / 100).
(function (root) {
  'use strict';

  // c/kWh per hour of the day, from menu3.py / menu9.py
  var G_PRICE = [24, 22, 21, 21, 22, 26, 33, 38, 28, 14, 6, 2, -1, -2, 1, 5, 12, 27, 41, 46, 39, 31, 27, 25]; // sunny summer day
  var B_PRICE = [21, 21, 19, 18, 18, 20, 27, 31, 26, 19, 15, 13, 12, 12, 14, 18, 24, 31, 34, 29, 24, 22, 21, 20]; // winter day
  var C_PRICE = [24, 22, 21, 21, 22, 26, 33, 38, 30, 19, 16, 14, 12, 11, 12, 14, 19, 29, 41, 46, 39, 31, 27, 25]; // cloudy summer day
  var N_PRICE = [8, 6, 5, 4, 4, 5, 9, 12, 6, 1, -3, -5, -6, -4, -2, 2, 7, 15, 18, 14, 10, 9, 8, 7]; // a negative-price day (lowest -6c)

  var G_RAN = [[9.0, 16.3]];            // 7.3 hours
  var B_RAN = [[0, 2], [20, 24]];       // 6.0 hours

  function mined(ran) {
    var out = [];
    for (var h = 0; h < 24; h++) {
      var f = 0;
      ran.forEach(function (r) {
        var lo = Math.max(r[0], h), hi = Math.min(r[1], h + 1);
        if (hi > lo) f += hi - lo;
      });
      out.push(Math.round(f * 1e6) / 1e6);
    }
    return out;
  }

  function hourly(cents, ran) {
    var m = mined(ran);
    return cents.map(function (c, i) {
      return { price: c === null ? null : c / 100, mined: m[i] };
    });
  }

  // A day from drawing-style shares: (solar, battery, grid, gridRenewableShareOfGrid), heat share.
  // gridCents = mean grid price over the mining hours in c/kWh (solar and battery count 0c in the paid average).
  function day(kwh, hours, src, heat, gridCents, extra) {
    var gridKwh = kwh * src[2];
    var d = {
      kwh: kwh,
      hours: hours,
      heat_kwh: kwh * heat,
      solar_kwh: kwh * src[0],
      battery_kwh: kwh * src[1],
      grid_ren_kwh: gridKwh * src[3],
      grid_other_kwh: gridKwh * (1 - src[3]),
      grid_unsplit_kwh: 0,
      unattributed_kwh: 0,
      cost_cents: gridKwh * gridCents,
      cost_unknown_kwh: 0
    };
    for (var k in (extra || {})) d[k] = extra[k];
    return d;
  }

  // Each hour also carries the day's counters pro rata to the part of it mined, so the hours add up to the day.
  // A day counter that is missing stays missing (null) in every hour.
  var HOUR_COUNTERS = ['kwh', 'solar_kwh', 'battery_kwh', 'grid_ren_kwh', 'grid_other_kwh', 'grid_unsplit_kwh', 'unattributed_kwh'];
  function withHourly(d, cents, ran) {
    d.hourly = hourly(cents, ran);
    d.hourly.forEach(function (hr) {
      HOUR_COUNTERS.forEach(function (n) {
        var v = d[n];
        hr[n] = typeof v === 'number' ? (d.hours > 0 ? v * hr.mined / d.hours : 0) : null;
      });
    });
    return d;
  }

  var B_SRC = [0, 0, 1.0, 0.38];
  var G_SRC = [0.90, 0.06, 0.04, 0.25];
  var CLOUDY_SRC = [0.45, 0.10, 0.45, 0.30];

  // Week for the garage drawings: M and T measured, W is today, rest still to come.
  var GARAGE_WEEK = [
    day(3.1, 0.28 * 24, [0.88, 0.07, 0.05, 0.25], 0, 3.9),
    day(3.1, 0.26 * 24, [0.85, 0.08, 0.07, 0.25], 0, 3.9),
    null, null, null, null, null
  ];

  var F = {};

  // ---- the three menu14 cards
  F.winter = {
    note: 'Winter day, miner in the bedroom (menu14_card.png, left). All grid, heat 100%, paid 21.5c.',
    input: {
      todayIndex: 1,
      today: withHourly(day(2.6, 6, B_SRC, 1.0, 21.5), B_PRICE, B_RAN),
      week: [day(2.6, 0.2 * 24, [0, 0, 1.0, 0.31], 0.82, 21.5), null, null, null, null, null, null]
    }
  };
  F.cloudy = {
    note: 'Cloudy summer day (menu14_card.png, middle). Paid 6.4c, 69% renewable.',
    input: {
      todayIndex: 2,
      today: withHourly(day(3.1, 7.3, CLOUDY_SRC, 0, 14.2), C_PRICE, G_RAN),
      week: GARAGE_WEEK
    }
  };
  F.sunny = {
    note: 'Sunny summer day (menu14_card.png, right). Paid 0.2c, 97% renewable.',
    input: {
      todayIndex: 2,
      today: withHourly(day(3.1, 7.3, G_SRC, 0, 3.9), G_PRICE, G_RAN),
      week: GARAGE_WEEK
    }
  };

  // ---- not measured (menu14_not_measured.png): source counters unreadable all day
  F.not_measured = {
    note: 'Not measured (menu14_not_measured.png). Powerwall and garage price unreadable: every kWh unattributed.',
    input: {
      todayIndex: 2,
      today: withHourly({
        kwh: 3.1, hours: 7.3, heat_kwh: 0,
        solar_kwh: 0, battery_kwh: 0, grid_ren_kwh: 0, grid_other_kwh: 0, grid_unsplit_kwh: 0,
        unattributed_kwh: 3.1, cost_cents: 0, cost_unknown_kwh: 3.1
      }, G_PRICE.map(function () { return null; }), G_RAN),
      week: [
        { kwh: 3.1, hours: 0.28 * 24, heat_kwh: 0, solar_kwh: 0, battery_kwh: 0, grid_ren_kwh: 0, grid_other_kwh: 0, unattributed_kwh: 3.1, cost_cents: 0, cost_unknown_kwh: 3.1 },
        { kwh: 3.1, hours: 0.26 * 24, heat_kwh: 0, solar_kwh: 0, battery_kwh: 0, grid_ren_kwh: 0, grid_other_kwh: 0, unattributed_kwh: 3.1, cost_cents: 0, cost_unknown_kwh: 3.1 },
        null, null, null, null, null
      ]
    }
  };

  // ---- menu15 states
  F.off_day = {
    note: 'Off day (menu15_states.png, left). Wednesday: the miner did not run. Price bars present, all grey.',
    input: {
      todayIndex: 2,
      today: withHourly({
        kwh: 0, hours: 0, heat_kwh: 0, solar_kwh: 0, battery_kwh: 0, grid_ren_kwh: 0, grid_other_kwh: 0, grid_unsplit_kwh: 0,
        unattributed_kwh: 0, cost_cents: 0, cost_unknown_kwh: 0
      }, B_PRICE, []),
      week: [
        day(2.6, 0.2 * 24, [0, 0, 1.0, 0.31], 0.82, 21.5),
        day(2.6, 0.25 * 24, B_SRC, 1.0, 21.5),
        null, null, null, null, null
      ]
    }
  };
  F.price_missing = {
    note: 'Price only missing (menu15_states.png, right). Sources measured, no price where the miner is plugged in.',
    input: {
      todayIndex: 2,
      today: withHourly(day(3.1, 7.3, CLOUDY_SRC, 0, 14.2, { cost_cents: 0, cost_unknown_kwh: 3.1 }),
        G_PRICE.map(function () { return null; }), G_RAN),
      week: GARAGE_WEEK
    }
  };

  // ---- ruled in words (plan 7.1), no drawing
  F.renewables_missing = {
    note: 'Renewables % missing (plan 7.1 ruling 1). Solar and battery measured; grid kWh could not be split.',
    input: {
      todayIndex: 2,
      today: withHourly(day(3.1, 7.3, CLOUDY_SRC, 0, 14.2, { grid_ren_kwh: 0, grid_other_kwh: 0, grid_unsplit_kwh: 3.1 * 0.45 }), C_PRICE, G_RAN),
      week: GARAGE_WEEK
    }
  };
  F.negative_price = {
    note: 'Negative-price day (plan 7.1 ruling 2). Grid kWh cost -2.1c on average over all kWh; bars hang below zero.',
    input: {
      todayIndex: 2,
      today: withHourly(day(3.1, 7.3, CLOUDY_SRC, 0, 14.2, { cost_cents: -2.1 * 3.1 }), N_PRICE, G_RAN),
      week: GARAGE_WEEK
    }
  };

  // ---- mixed day: threshold edge. 4.0 kWh, source for part of the day unreadable.
  function mixed(unattributed) {
    var kwh = 4.0, rest = kwh - unattributed;
    return withHourly({
      kwh: kwh, hours: 8, heat_kwh: 0,
      solar_kwh: rest * 0.5, battery_kwh: rest * 0.1, grid_ren_kwh: rest * 0.1, grid_other_kwh: rest * 0.3, grid_unsplit_kwh: 0,
      unattributed_kwh: unattributed, cost_cents: rest * 0.4 * 10, cost_unknown_kwh: 0
    }, G_PRICE, G_RAN);
  }
  F.mixed_at_limit = {
    note: 'Mixed day, exactly 5% of kWh unattributed: reads as measured (5% or less).',
    input: { todayIndex: 2, today: mixed(0.2), week: GARAGE_WEEK }
  };
  F.mixed_over_limit = {
    note: 'Mixed day, 6% of kWh unattributed (0.24 of 4.0): reads not measured (more than 5%).',
    input: { todayIndex: 2, today: mixed(0.24), week: GARAGE_WEEK }
  };

  // ---- week shapes
  F.week_all_to_come = {
    note: 'Monday: six days still to come, drawn as dots, not empty rings.',
    input: { todayIndex: 0, today: withHourly(day(2.6, 6, B_SRC, 1.0, 21.5), B_PRICE, B_RAN), week: [] }
  };
  F.week_complete = {
    note: 'Sunday: all seven days elapsed, no dots. Monday has no figures at all (unavailable ring, not a dot).',
    input: {
      todayIndex: 6,
      today: withHourly(day(2.6, 6, B_SRC, 1.0, 21.5), B_PRICE, B_RAN),
      week: [null, day(2.6, 6, B_SRC, 1.0, 21.5), day(2.6, 6, B_SRC, 1.0, 21.5), day(2.6, 6, B_SRC, 1.0, 21.5),
        day(2.6, 6, B_SRC, 1.0, 21.5), day(2.6, 6, B_SRC, 1.0, 21.5)]
    }
  };

  // ---- Power today, awkward hours (AVALON-MENU-17 menu17_gaps.png). kWh per hour = average kW.
  // hour: [kwh, solar, battery, grid_ren, grid_other, grid_unsplit, unattributed, mined]
  var GAPS = {
    3: [0, 0, 0, 0, 0, 0, 0, 0],                       // a 0 W hour: a row, no power
    9: [0.8, 0.5, 0.1, 0.1, 0.1, 0, 0, 1],             // full 800 W
    10: [0.61, 0.3, 0.1, 0.06, 0.15, 0, 0, 1],         // dropped from 800 to 400 partway: 610 W
    11: [0.412, 0.2, 0.05, 0.05, 0.112, 0, 0, 1],      // the 412 W hour from the box, 30/11 18:00
    12: [0.8, 0.3, 0.1, 0.1, 0.1, 0.2, 0, 1],          // grid mix not known
    13: [0.12, 0.12, 0, 0, 0, 0, 0, 0.3],              // stopped after 18 minutes: 120 W
    14: [0.8, 0.3, 0.1, 0.05, 0.05, 0, 0.3, 1]         // source not known
  };
  function gapsDay() {
    var d = { kwh: 0, hours: 0, heat_kwh: 0, solar_kwh: 0, battery_kwh: 0, grid_ren_kwh: 0, grid_other_kwh: 0,
      grid_unsplit_kwh: 0, unattributed_kwh: 0, cost_cents: 0, cost_unknown_kwh: 0, hourly: [] };
    for (var h = 0; h < 24; h++) {
      var r = GAPS[h], hr = { price: null, mined: 0 };
      HOUR_COUNTERS.forEach(function (n, i) { hr[n] = r ? r[i] : null; });
      if (r) {
        hr.mined = r[7];
        d.hours += r[7];
        HOUR_COUNTERS.forEach(function (n, i) { d[n] += r[i]; });
      }
      d.hourly.push(hr);
    }
    return d;
  }
  F.power_gaps = {
    note: 'Power today, awkward hours (menu17_gaps.png): 0 W, 610 W, 412 W, 120 W, grid mix not known, source not known.',
    input: { todayIndex: 2, today: gapsDay(), week: GARAGE_WEEK }
  };

  var out = { fixtures: F, G_PRICE: G_PRICE, B_PRICE: B_PRICE, C_PRICE: C_PRICE, N_PRICE: N_PRICE };
  if (typeof module !== 'undefined' && module.exports) module.exports = out;
  else root.AVALON_FIXTURES = out;
})(typeof window !== 'undefined' ? window : this);
