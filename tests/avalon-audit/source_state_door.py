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

    failed = RESULTS.count(False)
    print(f"{len(RESULTS)} doors, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
