#!/usr/bin/env python3
"""Audit round door: every `| bool` on a site-profile attribute carries a default (no HA, no network).

HA's `bool` filter with no default RAISES on a value it cannot read as a boolean (None, '', 'unavailable'): the whole
mining_state template then errors while the profile is missing, instead of reading "off". The filter is modelled here
the way homeassistant/helpers/template forgiving_boolean behaves.

    python tests/avalon-audit/bool_door.py
    python tests/avalon-audit/bool_door.py --pkg OLD_solar.yaml            # red run

Exit 0 only when every door passes.
"""

import argparse
import os
import re
import sys

from jinja2 import Environment

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_NO_DEFAULT = object()
TRUE = ("1", "true", "yes", "on", "enable")
FALSE = ("0", "false", "no", "off", "disable")


def forgiving_boolean(value, default=_NO_DEFAULT):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in TRUE + FALSE:
        return value.strip().lower() in TRUE
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return bool(value)
    if default is _NO_DEFAULT:
        raise ValueError(f"Template error: bool got invalid input '{value}' when rendering a template and no default was specified")
    return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", default=os.path.join(ROOT, "packages", "avalon_solar_mining.yaml"))
    args = ap.parse_args()
    text = open(args.pkg, encoding="utf-8").read()
    uses = re.findall(r"(state_attr\('sensor\.avalon_site_profile', '\w+'\) \| bool(?:\(\w+\))?)", text)

    env = Environment()
    env.filters["bool"] = forgiving_boolean
    bad = []
    for expr in uses:
        for value in (None, "", "unavailable"):
            try:
                out = env.from_string("{{ v | " + expr.split(" | ", 1)[1] + " }}").render(v=value).strip()
            except Exception as exc:        # noqa: BLE001 - this IS the failure the door looks for
                bad.append((expr, repr(value), str(exc)[:60]))
                continue
            if out != "False":
                bad.append((expr, repr(value), f"rendered {out!r}"))
    ok = bool(uses) and not bad
    print(f"D9 {'PASS' if ok else 'FAIL'}  every `| bool` on a site-profile attribute reads off (False) when the "
          f"attribute is None / empty / unavailable  [uses found={len(uses)} failures={bad[:3]}]")
    print(f"1 doors, {0 if ok else 1} failed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
