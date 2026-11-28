#!/usr/bin/env python3
"""Audit round door for the solar toggle (no HA, no network). The behavioural half (a real HA flipping the toggle as the
address changes) is D5 in tests/avalon-site-profile/site_profile_door.py.

  D5a  the site profile carries `solar`: garage true, bedroom false, unknown none
  D5b  input_boolean.avalon_auto_solar has no `initial:` (nothing resets it to on at every restart)
  D5c  an automation turns the toggle on/off from that attribute, at start-up and on a site change

    python tests/avalon-audit/solar_door.py
    python tests/avalon-audit/solar_door.py --pkg OLD_solar.yaml            # red run

Exit 0 only when every door passes.
"""

import argparse
import json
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", default=os.path.join(ROOT, "packages", "avalon_solar_mining.yaml"))
    args = ap.parse_args()
    pkg = yaml.load(open(args.pkg, encoding="utf-8"), Loader=Loader)

    attrs = find(pkg, "unique_id", "avalon_site_profile")["attributes"]
    tpl = attrs.get("solar")
    got = {}
    for site in ("garage", "bedroom", "unknown"):
        got[site] = (Environment().from_string(tpl).render(states=lambda e, s=site: s).strip()
                     if tpl else "<no solar attribute>")
    door("D5a", "profile solar: garage true, bedroom false, unknown none",
         got == {"garage": "True", "bedroom": "False", "unknown": "None"}, f"{got}")

    ab = pkg["input_boolean"]["avalon_auto_solar"]
    door("D5b", "avalon_auto_solar has no `initial:`", "initial" not in ab, f"keys={sorted(ab)}")

    auto = next((a for a in pkg.get("automation", []) if a.get("id") == "avalon_solar_follows_site"), None)
    ok = False
    detail = "automation avalon_solar_follows_site not found"
    if auto:
        trig = auto["trigger"]
        starts = any(t.get("platform") == "homeassistant" and t.get("event") == "start" for t in trig)
        on_site = any(t.get("platform") == "state" and t.get("entity_id") == "sensor.avalon_site_profile" for t in trig)
        acts = json.dumps(auto["action"])
        wiring = ("input_boolean.turn_on" in acts and "input_boolean.turn_off" in acts
                  and "input_boolean.avalon_auto_solar" in acts and "'solar', true" in acts and "'solar', false" in acts)
        ok = starts and on_site and wiring
        detail = f"start trigger={starts} site trigger={on_site} on/off wiring={wiring}"
    door("D5c", "automation sets the toggle from the profile at start-up and on a site change", ok, detail)

    failed = RESULTS.count(False)
    print(f"{len(RESULTS)} doors, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
