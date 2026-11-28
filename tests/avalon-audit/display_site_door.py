#!/usr/bin/env python3
"""Audit round door for packages/avalon_display.yaml (no HA, no network).

  D4a  the package runs no command and probes no miner
  D4b  the held-site input is sensor.avalon_site: it follows that sensor, nothing else
  D4c  the display price map is the site profile's price_entity column, both houses

    python tests/avalon-audit/display_site_door.py
    python tests/avalon-audit/display_site_door.py --display OLD_display.yaml --pkg OLD_solar.yaml   # red run

Exit 0 only when every door passes.
"""

import argparse
import os
import sys

import yaml
from jinja2 import Environment

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def door(did, name, ok, detail=""):
    RESULTS.append(ok)
    print(f"{did} {'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


class Loader(yaml.SafeLoader):
    pass


Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def find(node, key, value):
    if isinstance(node, dict):
        if node.get(key) == value:
            return node
        for v in node.values():
            r = find(v, key, value)
            if r is not None:
                return r
    elif isinstance(node, list):
        for v in node:
            r = find(v, key, value)
            if r is not None:
                return r
    return None


def render(tpl, **ctx):
    return Environment().from_string(tpl).render(**ctx).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--display", default=os.path.join(ROOT, "packages", "avalon_display.yaml"))
    ap.add_argument("--pkg", default=os.path.join(ROOT, "packages", "avalon_solar_mining.yaml"))
    args = ap.parse_args()
    disp = yaml.load(open(args.display, encoding="utf-8"), Loader=Loader)
    pkg = yaml.load(open(args.pkg, encoding="utf-8"), Loader=Loader)
    text = open(args.display, encoding="utf-8").read()
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))

    door("D4a", "no command_line block and no avalon_display_site_raw anywhere in the code",
         "command_line" not in disp and "avalon_display_site_raw" not in code,
         f"top-level keys={sorted(disp)}")

    held = find(disp, "unique_id", "avalon_display_site")
    block = next(b for b in disp["template"] if isinstance(b, dict) and held in b.get("sensor", []))
    raw_in_tpl, raw_site_tpl = block["variables"]["raw_in"], block["variables"]["raw_site"]
    rows = []
    for site_state, want in (("garage", "garage"), ("bedroom", "bedroom"), ("unknown", "unknown"),
                             ("unavailable", "unknown")):
        # every OTHER sensor reads a misleading value, so only sensor.avalon_site can produce the answer
        stub = lambda e, s=site_state: s if e == "sensor.avalon_site" else "bedroom" if s == "garage" else "garage"
        raw_in = render(raw_in_tpl, states=stub)
        got = render(raw_site_tpl, raw_in=raw_in)
        rows.append((site_state, got, want))
    door("D4b", "held-site input follows sensor.avalon_site (garage, bedroom, unknown, unavailable)",
         all(g == w for _, g, w in rows), f"{rows}")

    prof = find(pkg, "unique_id", "avalon_site_profile")["attributes"]["price_entity"]
    counters = next(b for b in disp["template"] if isinstance(b, dict) and "price_entities" in b.get("variables", {}))
    pmap = counters["variables"]["price_entities"]
    pairs = []
    for site in ("garage", "bedroom"):
        stub = lambda e, s=site: s if e == "sensor.avalon_site" else "unknown"
        pairs.append((site, pmap.get(site), render(prof, states=stub)))
    door("D4c", "display price map == site profile price_entity for garage AND bedroom (bedroom is not empty)",
         all(m == p and m for _, m, p in pairs), f"{pairs}")

    failed = RESULTS.count(False)
    print(f"{len(RESULTS)} doors, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
