"""Known-answer ticks for the P16 garage sources. NO Home Assistant, no Docker, no network.

    python -I tests/avalon-counters/source_sums.py

What it does: it reads packages/avalon_display.yaml, takes the ONE trigger block's own `variables`
and the eleven counters' own `state` templates, and renders them with Jinja against a stand-in state
machine built from each case in expected.json's `source_check.cases`. So the arithmetic under test is
the shipped YAML, not a second copy of it, and the expected values in expected.json were written
before this ran.

Per case it checks:
  * every counter's growth per hour at that tick against expected.json (the same tolerance the HA
    harness uses: abs 4e-6 + 0.2 % relative);
  * the sum check to 6 places: solar + battery + grid-ren + grid-other + grid-unsplit +
    not-attributed == kWh for the tick;
  * sensor.avalon_display_source_state's state, `envoy_check` and `guard`, and the source shares.

HA filters the package uses are stubbed here (is_number, float(default), as_timestamp, state_attr,
is_state, states()); the values they return are the same shapes the box's templates see. This is a
sums check, not the HA door: the window tests + the source door on the throwaway HA are what prove
the package loads and ticks in HA.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import yaml
from jinja2 import Environment, StrictUndefined

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
PKG = os.path.join(REPO, "packages", "avalon_display.yaml")
EXP = json.load(open(os.path.join(HERE, "expected.json"), encoding="utf-8"))
SC = EXP["source_check"]
TICK = SC["tick_s"]
COUNTERS = ["kwh", "hours", "heat_kwh", "solar_kwh", "battery_kwh", "grid_ren_kwh", "grid_other_kwh",
            "grid_unsplit_kwh", "unattributed_kwh", "cost_cents", "cost_unknown_kwh"]
SIX = ["solar_kwh", "battery_kwh", "grid_ren_kwh", "grid_other_kwh", "grid_unsplit_kwh", "unattributed_kwh"]
PW = ["solar", "battery", "site", "load"]


# ----------------------------------------------------------------- stand-in state machine
class St:
    def __init__(self, entity_id, state, attributes, last_reported):
        self.entity_id, self.state, self.attributes, self.last_reported = entity_id, state, attributes, last_reported


class _Dom:
    def __init__(self, smap, domain):
        self._smap, self._domain = smap, domain

    def __getattr__(self, obj):
        eid = self._domain + "." + obj
        if eid not in self._smap:
            raise AttributeError(eid)
        return self._smap[eid]


class AllStates:
    def __init__(self, smap):
        self._smap = smap

    def __call__(self, eid):
        s = self._smap.get(eid)
        return s.state if s else "unknown"

    def __getattr__(self, domain):
        return _Dom(self._smap, domain)


def _is_number(v):
    if isinstance(v, bool):
        return False
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def _float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _as_timestamp(v, default=None):
    if isinstance(v, datetime):
        return v.timestamp()
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v).timestamp()
        except ValueError:
            return default
    return default


def make_env(smap, now, this_state, this_attrs):
    env = Environment(undefined=StrictUndefined)
    env.filters["is_number"] = _is_number
    env.filters["float"] = _float
    env.filters["round"] = lambda v, p=0: round(_float(v), p)
    env.filters["as_timestamp"] = _as_timestamp
    env.filters["abs"] = abs
    env.globals.update(
        states=AllStates(smap),
        state_attr=lambda eid, name: (smap[eid].attributes or {}).get(name) if eid in smap else None,
        is_state=lambda eid, want: (smap[eid].state if eid in smap else None) == want,
        as_timestamp=_as_timestamp,
    )
    env.globals["this"] = type("This", (), {"state": this_state, "attributes": this_attrs})()
    env.globals["trigger"] = type("Trig", (), {"now": now})()
    return env


def coerce(text):
    t = text.strip()
    if t in ("True", "False"):
        return t == "True"
    try:
        return float(t)
    except ValueError:
        return t


def render(env, text, ctx):
    if not isinstance(text, str) or ("{{" not in text and "{%" not in text):
        return text
    return coerce(env.from_string(text).render(**ctx))


# ----------------------------------------------------------------- package pieces under test
def load_package():
    doc = yaml.safe_load(open(PKG, encoding="utf-8"))
    # The counter block is the one that defines the source entities (P15 puts the held-site block
    # first). Selected by content, never by position.
    block = [b for b in doc["template"] if "pw_solar_entity" in b.get("variables", {})]
    assert len(block) == 1, "expected exactly one source-tick block, found %d" % len(block)
    block = block[0]
    states = {s["unique_id"]: s["state"] for s in block["sensor"]}
    attrs = {s["unique_id"]: s.get("attributes", {}) for s in block["sensor"]}
    return block["variables"], states, attrs


def tick(variables, states, attrs, case, now):
    """One counter tick: render the variable block, then each counter's state, with a 10 s gap."""
    env = make_env(case, now, "0", {"last_ts": now.timestamp() - TICK})
    ctx = {}
    for name, raw in variables.items():
        ctx[name] = render(env, raw, ctx)
    out = {}
    for uid in COUNTERS:
        out[uid] = _float(env.from_string(states["avalon_display_acc_" + uid]).render(**ctx))
    env2 = make_env(case, now, "ok", {})
    src_state = env2.from_string(states["avalon_display_source_state"]).render(**ctx).strip()
    src_attrs = {}
    for k, raw in attrs["avalon_display_source_state"].items():
        v = env2.from_string(raw).render(**ctx).strip() if isinstance(raw, str) else raw
        src_attrs[k] = v
    return ctx, out, src_state, src_attrs


def case_entities(c):
    d = dict(SC["defaults"])
    d.update(c["in"])
    now = datetime.now(timezone.utc)
    smap = {}

    def put(eid, state, age_s=0, attributes=None):
        smap[eid] = St(eid, str(state), attributes or {}, now - timedelta(seconds=age_s))

    put("sensor.powerwall_192_168_1_123_solar_power", d["s"], d["pw_age_s"])
    put("sensor.powerwall_192_168_1_123_battery_power", d["b"], d["pw_age_s"])
    put("sensor.powerwall_192_168_1_123_site_power", d["g"], d["pw_age_s"])
    put("sensor.powerwall_192_168_1_123_load_power", d["l"], d["pw_age_s"])
    put("sensor.envoy_122427013356_current_power_production", d["e"], d["env_age_s"])
    put("sensor.avalon_power_draw", d["power_w"])
    put("sensor.amber_haberfield_general_price", d["price"] if d["price_ok"] else "unavailable")
    put("sensor.amber_haberfield_renewables", d["renewables"] if d["renew_ok"] else "unavailable")
    put("binary_sensor.heating_conditions_met", "on" if d["heat"] else "off")
    put("sensor.avalon_display_site", d["site"])
    put("sensor.avalon_pw_solar_10m_mean", d["s_mean"], attributes={"age_coverage_ratio": d["cov_s"]})
    put("sensor.avalon_envoy_solar_10m_mean", d["e_mean"], attributes={"age_coverage_ratio": d["cov_e"]})
    return smap, now


def main():
    variables, states, attrs = load_package()
    cases = SC["cases"]
    print("package: %s" % PKG)
    print("cases read from expected.json source_check.cases: %d" % len(cases))
    for c in cases:
        print("   %2d  %s" % (c["id"], c["name"]))
    print()
    tolerance = EXP["tolerance"]
    bad = []
    worst_sum = 0.0
    for c in cases:
        smap, now = case_entities(c)
        ctx, got, src_state, src_attrs = tick(variables, states, attrs, smap, now)
        exp = c["expect"]
        problems = []
        print("CASE %d: %s" % (c["id"], c["name"]))
        per_hour = {k: v * 3600.0 / TICK for k, v in got.items()}
        for name in COUNTERS:
            want = exp["per_hour"].get(name, 0.0)
            have = per_hour[name]
            ok = abs(have - want) <= tolerance["abs"] + tolerance["rel"] * abs(want)
            if not ok:
                problems.append("%s %.6f != %.6f" % (name, have, want))
            print("   %-18s expected %+.6f  actual %+.6f  %s" % (name, want, have, "ok" if ok else "FAIL"))
        s6 = sum(got[x] for x in SIX)
        kwh = got["kwh"]
        residual = abs(s6 - kwh)
        worst_sum = max(worst_sum, residual)
        sum_ok = residual <= 3.1e-6            # six roundings at 5e-7 each, worst case
        print("   sum check          solar+battery+ren+other+unsplit+unattributed %.9f  kwh %.9f  residual %.2e  %s"
              % (s6, kwh, residual, "ok" if sum_ok else "FAIL"))
        if not sum_ok:
            problems.append("sum check residual %.2e" % residual)
        for key, want in (("state", exp["state"]), ("envoy_check", exp["envoy_check"]), ("guard", exp["guard"])):
            have = src_state if key == "state" else src_attrs.get(key)
            ok = have == want
            if not ok:
                problems.append("%s %r != %r" % (key, have, want))
            print("   %-18s expected %-16s actual %-16s %s" % (key, want, have, "ok" if ok else "FAIL"))
        if exp["shares"] is None:
            print("   shares             expected none (not attributed)")
        else:
            have = {"solar": ctx["sh_s"], "battery": ctx["sh_b"], "grid": ctx["sh_g"]}
            tot = 0.0
            for k, want in exp["shares"].items():
                ok = abs(have[k] - want) <= 1e-5
                tot += have[k]
                if not ok:
                    problems.append("share_%s %.6f != %.6f" % (k, have[k], want))
                print("   share %-12s expected %+.6f  actual %+.6f  %s" % (k, want, have[k], "ok" if ok else "FAIL"))
            if abs(tot - 1.0) > 1e-12:
                problems.append("shares sum to %.12f" % tot)
        print("   -> %s\n" % ("PASS" if not problems else "FAIL: " + "; ".join(problems)))
        if problems:
            bad.append(c["id"])
    print("SUMMARY")
    print("  cases                 %d" % len(cases))
    print("  worst sum-check residual %.2e kWh" % worst_sum)
    print("%d/%d PASS%s" % (len(cases) - len(bad), len(cases), "" if not bad else ", FAILED: " + ", ".join(map(str, bad))))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
