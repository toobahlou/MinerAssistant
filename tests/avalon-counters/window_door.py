"""Window door for sensor.avalon_display_acc_window: the 5-minute mean maths, offline, no HA.

    python -I tests/avalon-counters/window_door.py

Takes the SHIPPED w_* variables and the window sensor's attributes from packages/avalon_display.yaml.
The variables are rendered with `this` UNDEFINED, as HA does in a block's `variables:` (a read of `this`
there raises); only the sensor's attributes see `this`. The entity's previous values are fed back through
states()/state_attr(), as strings, because the new state is written after the render.
"""
import os, sys
from datetime import datetime, timezone

import yaml
from jinja2 import Environment, StrictUndefined

PKG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "packages", "avalon_display.yaml")
EID = "sensor.avalon_display_acc_window"
TICK = 10
results = []


def num(v):
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def f_int(v, d=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return d


def f_float(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def coerce(t):
    t = t.strip()
    if t in ("True", "False"):
        return t == "True"
    try:
        return float(t) if ("." in t or "e" in t) else int(t)
    except ValueError:
        return t


def make_env(ent, this=None, others=None):
    env = Environment(undefined=StrictUndefined)
    env.filters.update({"is_number": num, "int": f_int, "float": f_float, "round": lambda v, p=0: round(f_float(v), p)})
    env.globals["states"] = lambda e: ent["state"] if e == EID and ent else (others or {}).get(e, "unknown")
    env.globals["state_attr"] = lambda e, a: ent["attrs"].get(a) if e == EID and ent else None
    if this is not None:
        env.globals["this"] = this
    return env


def load():
    doc = yaml.safe_load(open(PKG, encoding="utf-8"))
    blk = [b for b in doc["template"] if "pw_solar_entity" in b.get("variables", {})][0]
    wvars = {k: v for k, v in blk["variables"].items() if k.startswith(("w_", "export_"))}
    sens = [s for s in blk["sensor"] if s["unique_id"] == "avalon_display_acc_window"][0]
    return wvars, sens


def tick(wvars, sens, ent, ts, p_raw, price, export=None, site="garage"):
    """One 10 s tick. ent = the entity as left by the previous tick, or None before it exists.
    export = the feed-in entity's state in $/kWh (earning positive, as HA serves it), or None = unavailable.
    The shipped export_* variables resolve it from `site`, so the bedroom has no export entity at all."""
    ctx = {"now_ts": float(ts), "p_raw": str(p_raw), "mining": f_float(p_raw) > 100, "site": site,
           "price_ok": price is not None, "price_c": price if price is not None else 0}
    others = {"sensor.amber_haberfield_feed_in_price": "unavailable" if export is None else str(export)}
    env = make_env(ent, others=others)                      # no `this`: any read of it in the variables raises
    for k, raw in wvars.items():
        ctx[k] = coerce(env.from_string(raw).render(**ctx)) if "{{" in raw else raw
    this = type("This", (), {"state": ent["state"] if ent else "unknown", "attributes": ent["attrs"] if ent else {}})()
    env2 = make_env(ent, this)
    state = env2.from_string(sens["state"]).render(**ctx).strip()
    attrs = {k: env2.from_string(v).render(**ctx).strip() for k, v in sens["attributes"].items()}
    return {"state": state, "attrs": attrs}


def run(wvars, sens, start, ticks, power, price, ent=None, export=lambda i: None, site="garage"):
    log = []
    for i in range(ticks):
        ts = start + i * TICK
        ent = tick(wvars, sens, ent, ts, power(i), price(i), export(i), site)
        log.append(ent)
    return ent, log


def check(label, ok, detail=""):
    results.append((label, ok))
    print("%s  %s %s" % ("PASS" if ok else "FAIL", label, detail))


def main():
    wvars, sens = load()
    check("w_* variables found in the package", len(wvars) >= 10, "(%d)" % len(wvars))
    base = int(datetime(2026, 11, 29, 8, 0, 0, tzinfo=timezone.utc).timestamp())
    base -= base % 300                       # a window boundary
    # D1: first-ever tick opens a window and closes nothing; one whole window closes with n = 30
    # power: 0 W for ticks 0-14 of window 2, 1000 W for ticks 15-29; price 20.5 c throughout
    def pw(i):
        return 1000 if (i % 30) >= 15 and i >= 30 else (1000 if i < 30 else 0)
    # window 1 (ticks 0-29): flat 1000 W. window 2 (30-59): 0 then 1000 W. window 3 first tick (60) closes window 2.
    def power(i):
        if i < 30:
            return 1000
        return 0 if i < 45 else 1000
    ent, log = run(wvars, sens, base, 61, power, lambda i: 20.5)
    a = log[0]["attrs"]
    check("D1 first tick opens a window, closes nothing", a["n"] == "1" and a["closed_win"] == "", str(a["closed_win"]))
    a30 = log[30]["attrs"]
    check("D2 window 1 closes at the first tick of window 2 with n = 30", a30["closed_n"] == "30" and a30["closed_win"] == str(base // 300), a30["closed_n"])
    check("D3 flat 1000 W averages 1000", f_float(a30["closed_p_w"]) == 1000.0, a30["closed_p_w"])
    check("D4 a set price comes out exactly", f_float(a30["closed_price_c"]) == 20.5 and a30["closed_n_price"] == "30", a30["closed_price_c"])
    a60 = log[60]["attrs"]
    check("D5 0 to 1000 W step at mid-window averages 500 (+/- 34)", abs(f_float(a60["closed_p_w"]) - 500) <= 34, a60["closed_p_w"])
    check("D6 window 2 also closes at n = 30", a60["closed_n"] == "30")
    mid = log[45]["attrs"]
    check("D7 mid-window the closed_* still hold the last finished window", mid["closed_n"] == "30" and f_float(mid["closed_p_w"]) == 1000.0 and mid["n"] == "16", "n=" + mid["n"])
    check("D8 the new tick starts the fresh window (n = 1, not carried)", a60["n"] == "1")
    # D9: not mining counts 0 W; no price counts no price
    ent2, log2 = run(wvars, sens, base, 31, lambda i: 50, lambda i: None)
    b = log2[30]["attrs"]
    check("D9 below the mining threshold counts 0 W", f_float(b["closed_p_w"]) == 0.0 and b["closed_n"] == "30", b["closed_p_w"])
    check("D10 a window with no price closes with an empty price and n_price 0", b["closed_price_c"] == "" and b["closed_n_price"] == "0", repr(b["closed_price_c"]))
    # D11: price on half the ticks averages over those ticks only
    ent3, log3 = run(wvars, sens, base, 31, lambda i: 1000, lambda i: 30.0 if i % 2 == 0 else None)
    c = log3[30]["attrs"]
    check("D11 price averages over priced ticks only", f_float(c["closed_price_c"]) == 30.0 and c["closed_n_price"] == "15", "%s over %s" % (c["closed_price_c"], c["closed_n_price"]))
    # X1-X4: the export price (feed-in, c/kWh, earning positive) on the window sensor
    ent4, log4 = run(wvars, sens, base, 31, lambda i: 1000, lambda i: 20.5, export=lambda i: 0.125)
    x = log4[30]["attrs"]
    check("X1 a set export price comes out exact", f_float(x.get("closed_export_c")) == 12.5 and x.get("closed_n_export") == "30",
          "%s over %s" % (x.get("closed_export_c"), x.get("closed_n_export")))
    ent5, log5 = run(wvars, sens, base, 31, lambda i: 1000, lambda i: 20.5, export=lambda i: 0.125, site="bedroom")
    x = log5[30]["attrs"]
    check("X2 bedroom has no export: empty and n_export 0, price still set",
          x.get("closed_export_c") == "" and x.get("closed_n_export") == "0" and f_float(x["closed_price_c"]) == 20.5 and x["closed_n_price"] == "30",
          "export %r n %s, price %s" % (x.get("closed_export_c"), x.get("closed_n_export"), x["closed_price_c"]))
    ent6, log6 = run(wvars, sens, base, 31, lambda i: 1000, lambda i: 20.5, export=lambda i: 0.08 if i % 2 == 0 else None)
    x = log6[30]["attrs"]
    check("X3 export on half the ticks averages over those ticks only", f_float(x.get("closed_export_c")) == 8.0 and x.get("closed_n_export") == "15",
          "%s over %s" % (x.get("closed_export_c"), x.get("closed_n_export")))
    ent7, log7 = run(wvars, sens, base, 31, lambda i: 1000, lambda i: 20.5, export=lambda i: -0.035)
    x = log7[30]["attrs"]
    check("X4 a negative feed-in price keeps its sign", f_float(x.get("closed_export_c")) == -3.5 and x.get("closed_n_export") == "30", x.get("closed_export_c"))
    # D12: the shipped variables really never touch `this` (a read would have raised above); say so explicitly
    check("D12 no w_* variable mentions `this`", all("this" not in v for v in wvars.values()))
    # D13: the sensor is in the recorder lists nowhere
    root = os.path.join(os.path.dirname(PKG), "..")
    hits = 0
    for rel in ("configuration.yaml", os.path.join("docs", "avalon_display_recorder_lines.yaml")):
        hits += open(os.path.join(root, rel), encoding="utf-8").read().count("avalon_display_acc_window")
    check("D13 the window sensor is in no recorder list", hits == 0, "(%d)" % hits)
    bad = [l for l, ok in results if not ok]
    print("\n%d/%d doors passed" % (len(results) - len(bad), len(results)))
    sys.exit(1 if bad else 0)


main()
