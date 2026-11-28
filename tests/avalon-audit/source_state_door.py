#!/usr/bin/env python3
"""Audit round doors for sensor.avalon_display_source_state (no HA, no network).

  D8a  no attribute is an age or a cover figure (they tick every few seconds, so HA rewrote the
       entity's record on every tick: about 150 MB of database a month)

    python tests/avalon-audit/source_state_door.py
    python tests/avalon-audit/source_state_door.py --display OLD_display.yaml            # red run

Exit 0 only when every door passes.
"""

import argparse
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def door(did, name, ok, detail=""):
    RESULTS.append(ok)
    print(f"{did} {'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


def counter_block(disp):
    return next(b for b in disp["template"]
                if isinstance(b, dict) and any(s.get("unique_id") == "avalon_display_source_state" for s in b.get("sensor", [])))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--display", default=os.path.join(ROOT, "packages", "avalon_display.yaml"))
    args = ap.parse_args()
    disp = yaml.safe_load(open(args.display, encoding="utf-8"))
    block = counter_block(disp)
    src = next(s for s in block["sensor"] if s["unique_id"] == "avalon_display_source_state")

    gone = ("powerwall_age_s", "envoy_age_s", "solar_cover", "envoy_cover")
    still = [k for k in gone if k in src["attributes"]]
    unused = [v for v in ("pw_age_s", "env_age_s") if v in block["variables"]]
    door("D8a", "source_state carries no age or cover attribute, and their variables are gone",
         not still and not unused, f"attributes still present={still} variables still present={unused}")

    # ---- D8b: any one quiet Powerwall entity makes the feed stale --------------------------
    import datetime as dt
    from types import SimpleNamespace as NS
    from jinja2 import Environment

    now = dt.datetime(2026, 11, 28, 5, 0, 0, tzinfo=dt.timezone.utc)
    stale_s = float(block["variables"]["stale_s"])
    newest_name = "pw_oldest" if "pw_oldest" in block["variables"] else "pw_newest"
    env = Environment()
    env.filters["as_timestamp"] = lambda d: d.timestamp()

    def stale_with(ages_s):
        names = ("solar_power", "battery_power", "site_power", "load_power")
        ents = {f"powerwall_192_168_1_123_{n}": NS(last_reported=now - dt.timedelta(seconds=a))
                for n, a in zip(names, ages_s)}
        ctx = {"states": NS(sensor=NS(**ents)), "pw_ok": True, "stale_s": stale_s, "now_ts": now.timestamp()}
        ctx[newest_name] = env.from_string(block["variables"][newest_name]).render(**ctx)
        flag = env.from_string(block["variables"]["pw_stale"]).render(**{**ctx, "pw_oldest": ctx[newest_name],
                                                                         "pw_newest": ctx[newest_name]})
        return flag.strip() == "True"

    one_quiet = stale_with([10, 10, 10, 300])
    all_fresh = stale_with([10, 12, 9, 20])
    all_quiet = stale_with([300, 310, 320, 330])
    door("D8b", "stale when any one entity is quiet (300 s vs 120 s), fresh when all four report, stale when all quiet",
         one_quiet and not all_fresh and all_quiet,
         f"one quiet -> {one_quiet}; all fresh -> {all_fresh}; all quiet -> {all_quiet}; variable {newest_name}")

    failed = RESULTS.count(False)
    print(f"{len(RESULTS)} doors, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
