#!/usr/bin/env python3
"""Audit round doors for the site read (no HA, no network).

Renders the SHIPPED `sensor.avalon_site` state template, and reads the shipped
`Avalon Host Addr` command_line settings, straight out of the package.

    python tests/avalon-audit/site_state_door.py
    python tests/avalon-audit/site_state_door.py --pkg OLD_package.yaml     # red run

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
    """First dict anywhere in the loaded package whose `key` equals `value`."""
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


class This:
    def __init__(self, state):
        self.state = state


def render(tpl, addr, this_state):
    env = Environment()
    return env.from_string(tpl).render(
        states=lambda e: addr if e == "sensor.avalon_host_addr" else "unknown",
        this=This(this_state),
    ).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", default=os.path.join(ROOT, "packages", "avalon_solar_mining.yaml"))
    args = ap.parse_args()
    pkg = yaml.load(open(args.pkg, encoding="utf-8"), Loader=Loader)

    site = find(pkg, "unique_id", "avalon_site")
    tpl = site["state"]

    cases = [
        # id, name, address, previous site state, expected
        ("D3a", "garage address -> garage", "192.168.1.130", "unknown", "garage"),
        ("D3b", "home address -> bedroom", "192.168.22.115", "garage", "bedroom"),
        ("D3c", "readable foreign address (docker 172.30.32.1) -> unknown, not the held garage",
         "172.30.32.1", "garage", "unknown"),
        ("D3d", "readable foreign address (new router 10.0.0.5) -> unknown, not the held bedroom",
         "10.0.0.5", "bedroom", "unknown"),
        ("D3e", "192.168.10.5 is not 192.168.1.x -> unknown", "192.168.10.5", "garage", "unknown"),
        ("D3f", "unreadable ('unknown') holds the last site", "unknown", "bedroom", "bedroom"),
        ("D3g", "unreadable ('unavailable') holds the last site", "unavailable", "garage", "garage"),
        ("D3h", "unreadable (empty) holds the last site", "", "garage", "garage"),
        ("D3i", "unreadable with nothing held -> unknown", "unavailable", "unavailable", "unknown"),
    ]
    for did, name, addr, prev, want in cases:
        got = render(tpl, addr, prev)
        door(did, name, got == want, f"addr={addr!r} held={prev!r} got={got!r} want={want!r}")

    # ---- item 2: the address is re-read every minute ------------------------
    addr = find(pkg, "unique_id", "avalon_host_addr")
    si = addr.get("scan_interval") if addr else None
    door("D2a", "Avalon Host Addr scan_interval is 60 s (a local route lookup, no packet)",
         si == 60, f"scan_interval={si!r}")

    failed = RESULTS.count(False)
    print(f"{len(RESULTS)} doors, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
