#!/usr/bin/env python3
"""Avalon mining-chain door — C1..C15.

Renders the REAL `eval:` template extracted from
`packages/avalon_solar_mining.yaml` (never a copy) with stubbed
`states` / `state_attr` / `is_state` / `now` / `this`, so no HA box is
needed. Runs at both ends: `--rev ad1befc` is the pre-edit leg, no `--rev`
is the working tree.

    python tests/avalon-chain/render_chain.py --rev ad1befc   # pre
    python tests/avalon-chain/render_chain.py                 # post

Exit 0 only when every row in that leg passes. The pre leg is EXPECTED to
exit non-zero: C1, C3, C6, C7, C10 and C11 are the defects themselves, and
a pre leg that passed would mean the door is not reading the template.

Spec: PLANS/AVALON_B1B2_TEMP_SPEC.md (E1-E6), Lizy's 27/11 19:48 amendment.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import textwrap
from datetime import datetime

from jinja2 import Environment

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACKAGE = "packages/avalon_solar_mining.yaml"
CONFIG = "configuration.yaml"

BASE_REV = "ad1befc"

E6_IDS = [
    "sensor.avalon_display_source_state",
    "sensor.avalon_pw_solar_10m_mean",
    "sensor.avalon_envoy_solar_10m_mean",
    "sensor.shellyhtg3_80b54e335638_temperature",
    "sensor.shellyhtg3_80b54e335638_battery",
    "binary_sensor.shellyhtg3_80b54e335638_external_power",
]


# --------------------------------------------------------------------------
# source access
# --------------------------------------------------------------------------
def read_source(relpath, rev):
    """Text of a repo file at `rev`, or the working tree when rev is None."""
    if rev:
        out = subprocess.run(
            ["git", "-C", ROOT, "show", "{}:{}".format(rev, relpath)],
            capture_output=True,
            check=False,
        )
        if out.returncode != 0:
            sys.exit("cannot read {} at {}: {}".format(relpath, rev,
                                                        out.stderr.decode()[:200]))
        text = out.stdout.decode("utf-8")
    else:
        with open(os.path.join(ROOT, relpath), "rb") as fh:
            text = fh.read().decode("utf-8")
    return text.replace("\r\n", "\n")


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def extract_block(text, key_line, occurrence=0):
    """Extract the first (or nth) YAML block scalar that starts at `key_line`.

    Block content = following lines indented deeper than the key line.
    Returned text is dedented; relative indentation is preserved.
    """
    lines = text.split("\n")
    hits = [i for i, line in enumerate(lines) if line.strip() == key_line]
    if len(hits) <= occurrence:
        raise LookupError("{} not found (occurrence {})".format(key_line, occurrence))
    start = hits[occurrence]
    key_indent = _indent(lines[start])
    body = []
    for line in lines[start + 1:]:
        if line.strip() and _indent(line) <= key_indent:
            break
        body.append(line)
    while body and not body[-1].strip():
        body.pop()
    return textwrap.dedent("\n".join(body)).rstrip() + "\n"


def automation_block(text, automation_id):
    """The lines of one automation, from `- id: <id>` to the next `- id:`."""
    lines = text.split("\n")
    start = None
    for i, line in enumerate(lines):
        if line.strip() == "- id: {}".format(automation_id):
            start = i
            break
    if start is None:
        raise LookupError("automation {} not found".format(automation_id))
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if re.match(r"^  - id: ", lines[j]):
            end = j
            break
    return "\n".join(lines[start:end])


# --------------------------------------------------------------------------
# jinja harness
# --------------------------------------------------------------------------
def make_env(states_map, attrs_map, clock):
    env = Environment(keep_trailing_newline=True)
    env.filters["combine"] = lambda d, other: dict(d, **other)
    env.filters["from_json"] = json.loads
    # HA filters the chain reads through the site profile (27/11).
    env.filters["bool"] = lambda v, default=False: (
        v if isinstance(v, bool) else
        (str(v).strip().lower() in ("1", "true", "yes", "on", "enable") if isinstance(v, str) else bool(v)))

    class This:
        state = "standby_night"
        attributes = {}

    env.globals.update(
        states=lambda e, default="unknown": states_map.get(e, default),
        state_attr=lambda e, a, default=None: attrs_map.get(e, {}).get(a, default),
        is_state=lambda e, v: states_map.get(e) == v,
        now=lambda: clock,
        this=This(),
        as_timestamp=lambda v: v,
    )
    return env


def scenario(
    *,
    temp="24.0",
    heat_sub="off",
    price="0.19",
    solar="0.5",
    prev="solar_mining",
    draw=250,
    auto_mining=True,
    auto_heating=True,
    auto_solar=True,
    boost_now=False,
    spike=False,
    spike_forecast=False,
    stale=False,
    mbe="12.0",
    nbe="9.81",
    elevation=-10,
    clock_hour=20,
    api_reachable=True,
    api_error=None,
    work_mode=1,
):
    on_off = lambda b: "on" if b else "off"
    states_map = {
        "input_boolean.avalon_auto_mining": on_off(auto_mining),
        "input_boolean.avalon_auto_heating": on_off(auto_heating),
        "input_boolean.avalon_auto_solar": on_off(auto_solar),
        "input_boolean.avalon_boost_now": on_off(boost_now),
        "sensor.amber_price_effective": price,
        "sensor.solar_power_3min_average": solar,
        "sensor.mining_breakeven": mbe,
        "sensor.mining_breakeven_night": nbe,
        "sensor.bedroom_temp_effective": temp,
        "binary_sensor.amber_haberfield_price_spike": on_off(spike),
        "binary_sensor.amber_spike_forecast_12hr": on_off(spike_forecast),
        "binary_sensor.heating_conditions_met": on_off(heat_sub in ("boost", "hold", "hot")),
        "sensor.mining_state": prev,
        "sensor.avalon_miner_stats": "online" if draw is not None else "unavailable",
        "sun.sun": "above_horizon" if elevation > 0 else "below_horizon",
    }
    attrs_map = {
        # 27/11: the chain reads the site profile. This door pins the CHAIN, so the
        # profile here is main's own wiring (garage host/tariff, temperature read,
        # heating allowed) and every C-scenario keeps its pre-edit meaning. The site
        # table itself is door tests/avalon-site-profile/site_profile_door.py.
        "sensor.avalon_site_profile": {
            "miner_host": "192.168.1.130",
            "stop_targets": "192.168.1.130",
            "price_entity": "sensor.amber_haberfield_general_price",
            "spike_entity": "binary_sensor.amber_haberfield_price_spike",
            "read_temperature": True,
            "allow_heating": True,
        },
        "sensor.amber_price_effective": {"is_stale": stale},
        "binary_sensor.heating_conditions_met": {"heating_mode": heat_sub},
        "sensor.avalon_miner_stats": {
            "power_w": draw,
            "api_reachable": api_reachable,
            "error": api_error,
            "work_mode": work_mode,
        },
        "sun.sun": {"elevation": elevation},
        "sensor.bedroom_temp_effective": {"is_stale": False},
    }
    return states_map, attrs_map, datetime(2026, 11, 27, clock_hour, 0, 0)


def render(env_src, states_map, attrs_map, clock):
    env = make_env(states_map, attrs_map, clock)
    out = env.from_string(env_src).render()
    try:
        return json.loads(out.strip())
    except json.JSONDecodeError as exc:
        raise SystemExit("template did not return JSON: {}\n{}".format(exc, out[:400]))


def fire(evaluated):
    return int(evaluated["firing_id"]), evaluated["active_state"], evaluated["rows"]


def row(evaluated, row_id):
    for r in evaluated["rows"]:
        if int(r["id"]) == row_id:
            return r
    raise KeyError(row_id)


def print_chain(title, evaluated):
    fid, state, rows = fire(evaluated)
    print("    {}".format(title))
    print("    {:<3} {:<38} {:<18} {:<8} {:<8} {}".format(
        "id", "label", "state", "cond", "fired", "label text"))
    for r in rows:
        print("    {:<3} {:<38} {:<18} {:<8} {:<8} {}".format(
            r["id"],
            str(r["label"])[:38],
            str(r["result_state"])[:18],
            str(bool(r["condition"]))[:5],
            "YES" if r["fired"] else "",
            str(r["cond"])[:70],
        ))
    print("    -> firing_id {} ({}), disabled rows: {}".format(
        fid, state, [r["id"] for r in rows if r["disabled"]] or "none"))


# --------------------------------------------------------------------------
# static readers
# --------------------------------------------------------------------------
def chain_twilight_stop(chain_src):
    match = re.search(r"\{%\s*set\s+twilight_stop\s*=\s*([0-9.]+)\s*%\}", chain_src)
    if not match:
        raise LookupError("twilight_stop literal not found in chain template")
    return float(match.group(1))


def lp_solar_threshold(lp_src):
    match = re.search(r"\|\s*float\(0\)\)\s*<\s*([0-9.]+)", lp_src)
    if not match:
        raise LookupError("loss-prevention solar literal not found")
    return float(match.group(1))


# --------------------------------------------------------------------------
# the rows
# --------------------------------------------------------------------------
class Door:
    def __init__(self):
        self.results = []

    def add(self, cid, name, ok, detail):
        self.results.append((cid, name, bool(ok), detail))
        return ok

    def summary(self):
        fails = [r for r in self.results if not r[2]]
        print()
        print("  {:<4} {:<62} {}".format("id", "scenario", "result"))
        for cid, name, ok, detail in self.results:
            print("  {:<4} {:<62} {}".format(cid, name, "PASS" if ok else "FAIL"))
            print("       {}".format(detail))
        print()
        print("  {}/{} PASS".format(len(self.results) - len(fails), len(self.results)))
        if fails:
            print("  FAILED: {}".format(", ".join(r[0] for r in fails)))
        return 1 if fails else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rev", default=None,
                        help="git rev to read the package from (pre leg); default = working tree")
    parser.add_argument("--base", default=BASE_REV,
                        help="pre-edit rev for the recorder cross-check (C11)")
    args = parser.parse_args()

    pkg_text = read_source(PACKAGE, args.rev)
    chain_src = extract_block(pkg_text, "eval: >-")
    lp_block = automation_block(pkg_text, "avalon_loss_prevention")
    lp_solar_src = extract_block(lp_block, "value_template: >-", 0)
    lp_price_src = extract_block(lp_block, "value_template: >-", 1)

    leg = "PRE  ({})".format(args.rev) if args.rev else "POST (working tree)"
    print("Avalon chain door — leg {}".format(leg))
    print("  package      : {}".format(PACKAGE))
    print("  chain sha256 : {}".format(hashlib.sha256(chain_src.encode()).hexdigest()))
    print("  lp solar sha : {}".format(hashlib.sha256(lp_solar_src.encode()).hexdigest()))
    print()

    d = Door()

    # ---- renders ---------------------------------------------------------
    def run(**kw):
        states_map, attrs_map, clock = scenario(**kw)
        return render(chain_src, states_map, attrs_map, clock)

    c1 = run(temp="24.0", heat_sub="hot", price="0.19", solar="0.5")
    print_chain("C1 scenario rendering — 24.0 C, auto_heat on, thermostat hot, "
                "price 19c, solar 0.5 kW:", c1)
    print()

    fid, state, _ = fire(c1)
    hot_cond = str(row(c1, 4)["cond"])
    hot_label = str(row(c1, 4)["label"])
    d.add("C1", "24.0C + thermostat hot -> row 4 emergency_hot",
          fid == 4 and state == "emergency_hot" and "thermostat hot" in hot_cond
          and hot_label.startswith("Room hot (thermostat hot or"),
          "expect row 4 emergency_hot: firing_id {} {}; label = {!r}; cond = {!r}".format(
              fid, state, hot_label, hot_cond))

    c2 = run(temp="23.4", heat_sub="off")
    fid2, state2, _ = fire(c2)
    d.add("C2", "23.4C, no hot sub-state -> row 10 solar_mining (no over-refusal)",
          fid2 == 10 and state2 == "solar_mining",
          "firing_id {} {}".format(fid2, state2))

    c3 = run(temp="unavailable", heat_sub="off")
    fid3, state3, _ = fire(c3)
    d.add("C3", "temp unavailable + auto_heat on -> row 2 standby_night",
          fid3 == 2 and state3 == "standby_night"
          and "bedroom temp unavailable" in str(row(c3, 2)["cond"]),
          "expect row 2 standby_night: firing_id {} {}; row 2 cond = {!r}".format(
              fid3, state3, str(row(c3, 2)["cond"])))

    c4 = run(temp="unavailable", heat_sub="off", auto_heating=False)
    fid4, state4, _ = fire(c4)
    d.add("C4", "temp unavailable + auto_heat OFF -> row 10 (guard scoped)",
          fid4 == 10 and state4 == "solar_mining",
          "firing_id {} {}".format(fid4, state4))

    # C5: spec asked for "row 4 forced false with a numeric temp" — not
    # constructible: temp_ok is derived inside the template from temp_raw, and
    # a dark temp with auto_heat on routes to row 2 via E5. The same claim is
    # read off the real render: rows 9-13's own condition booleans in C1.
    rows_9_13 = {int(r["id"]): bool(r["condition"]) for r in c1["rows"] if 9 <= int(r["id"]) <= 13}
    d.add("C5", "rows 9-13 conditions with thermostat hot (guard/brace)",
          not any(rows_9_13.values()),
          "rows 9-13 conditions {} — expect every one false".format(rows_9_13))

    # ---- C6: the two literals are one decision ---------------------------
    chain_lit = chain_twilight_stop(chain_src)
    lp_lit = lp_solar_threshold(lp_solar_src)
    d.add("C6", "chain twilight_stop literal == loss-prevention literal",
          chain_lit == lp_lit,
          "chain twilight_stop {} vs loss prevention {} -> {}".format(
              chain_lit, lp_lit, "one owner" if chain_lit == lp_lit else "TWO owners"))

    # ---- C7..C9: the loss-prevention body itself -------------------------
    def lp_fires(solar, price, draw=250, auto_heating=False, auto_solar=True, stale=False):
        states_map, attrs_map, clock = scenario(
            solar=solar, price=price, draw=draw, auto_heating=auto_heating,
            auto_solar=auto_solar, stale=stale)
        env = make_env(states_map, attrs_map, clock)
        gate_heating = states_map["input_boolean.avalon_auto_heating"] == "off"
        gate_draw = float(draw) > 100
        solar_clause = env.from_string(lp_solar_src).render().strip() == "True"
        price_clause = env.from_string(lp_price_src).render().strip() == "True"
        return gate_heating and gate_draw and solar_clause and price_clause, solar_clause, price_clause

    fires7, s7, p7 = lp_fires("0.3", "0.19")
    d.add("C7", "loss prevention at solar 0.3 / 19c / 250 W / heat off",
          fires7 is False,
          "fires={} (solar clause {} at 0.3 kW, price clause {})".format(fires7, s7, p7))

    fires8, s8, p8 = lp_fires("0.15", "0.19")
    d.add("C8", "loss prevention at solar 0.15 / 19c -> still stops the miner",
          fires8 is True,
          "fires={} (solar clause {} at 0.15 kW)".format(fires8, s8))

    fires9, s9, p9 = lp_fires("0.15", "0.08")
    d.add("C9", "loss prevention at price 8c (< 9.81c night BE) -> does not fire",
          fires9 is False,
          "fires={} (price clause {} at 8c vs 9.81c BE)".format(fires9, p9))

    # ---- C10: was_active is measured -------------------------------------
    c10 = run(temp="23.4", heat_sub="off", solar="0.25", draw=0, prev="solar_night",
              auto_heating=False, work_mode=2)
    fid10, state10, _ = fire(c10)
    d.add("C10", "draw 0 W, prev solar_night, solar 0.25 -> refuses (needs 0.3)",
          fid10 != 11,
          "expect row 11 refused: firing_id {} {}; row 11 needs 0.3 kW from rest, "
          "solar is 0.25".format(fid10, state10))

    # ---- C11: recorder gate ----------------------------------------------
    cfg_text = read_source(CONFIG, args.rev)
    include = [line for line in cfg_text.splitlines() if line.startswith("      - ")]
    ids_here = sorted(line.split("- ", 1)[1].split("#")[0].strip() for line in include)
    counts = {i: ids_here.count(i) for i in E6_IDS}
    site_raw = cfg_text.count("sensor.avalon_display_site_raw")
    plug = cfg_text.count("smart_wi_fi_plug")
    ok11 = (len(include) == 76 and "sensor.avalon_site" in ids_here
            and all(v == 1 for v in counts.values())
            and site_raw == 0 and plug == 0)
    detail11 = ("expect 76 include lines (75 + sensor.avalon_site, eb75757), each E6 id once, site_raw/plug 0: got {} lines; "
                "id counts {}; site_raw {}; plug {}").format(
                    len(include), {k.split(".")[-1]: v for k, v in counts.items()},
                    site_raw, plug)
    d.add("C11", "recorder include: E6 six ids present once, site_raw/plug out",
          ok11, detail11)

    # ---- C12..C15: the E2 gate, amended 27/11 (Lizy) ----------------------
    # A 0 W reading is believed only from a healthy poll in a mode that is not
    # mining. avalon_cgminer.py prints power_w 0 on every failure, so the
    # previous-state fallback must not depend on the attribute going missing.
    c12 = run(temp="23.4", heat_sub="off", solar="0.5", draw=0, prev="solar_mining",
              auto_heating=False, api_reachable=False, api_error="No route to host",
              work_mode=1)
    fid12, state12, _ = fire(c12)
    d.add("C12", "0 W, api unreachable, error set, mode mining -> row 10",
          fid12 == 10,
          "expect row 10 on a failed poll: firing_id {} {} (pre leg also reads 10)".format(
              fid12, state12))

    c13 = run(temp="23.4", heat_sub="off", solar="0.5", draw=0, prev="solar_mining",
              auto_heating=False, api_reachable=True, api_error=None, work_mode=1)
    fid13, state13, _ = fire(c13)
    d.add("C13", "0 W, healthy poll, mode mining -> believed idle, row 11",
          fid13 == 11,
          "expect row 11: the work-mode exception is gone (audit 7, 28/11); a healthy "
          "poll is api_reachable with no error, and the script now sets error on every "
          "failure; firing_id {} {}".format(fid13, state13))

    c14 = run(temp="23.4", heat_sub="off", solar="0.5", draw=0, prev="solar_mining",
              auto_heating=False, api_reachable=True, api_error=None, work_mode=2)
    fid14, state14, _ = fire(c14)
    d.add("C14", "0 W, healthy poll, mode night -> believed idle, row 11",
          fid14 == 11,
          "expect row 11: mode 2 with 0 W is real idleness, so row 10 needs 0.60 "
          "from rest; firing_id {} {}".format(fid14, state14))

    c15 = run(temp="23.4", heat_sub="off", solar="0.5", draw=0, prev="solar_mining",
              auto_heating=False, api_reachable=True, api_error=None, work_mode=0)
    fid15, state15, _ = fire(c15)
    d.add("C15", "0 W, healthy poll, mode 0 (heating) -> believed idle, row 11",
          fid15 == 11,
          "expect row 11; the stats-only blind spot is closed by C16; firing_id {}".format(
              fid15))

    # C16 (audit 7): the stats call failed while the summary call worked. The script
    # now sets error, so the poll is not healthy and the previous state is kept.
    c16 = run(temp="23.4", heat_sub="off", solar="0.5", draw=0, prev="solar_mining",
              auto_heating=False, api_reachable=True,
              api_error="Stats parse error: no MM ID0 in stats reply", work_mode=0)
    fid16, state16, _ = fire(c16)
    d.add("C16", "0 W, summary ok, stats failed (error set, mode 0) -> row 10",
          fid16 == 10,
          "expect row 10: not a healthy poll, so 0 W is not believed; firing_id {} {}".format(
              fid16, state16))

    code = d.summary()
    print("  DOOR_EXIT={}".format(code))
    return code


if __name__ == "__main__":
    sys.exit(main())
