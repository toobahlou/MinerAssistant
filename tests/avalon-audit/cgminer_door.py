#!/usr/bin/env python3
"""Audit round doors for scripts/avalon_cgminer.py (no HA, no network).

The script's `socket` module is replaced by a shim that records every connection
attempt and answers from canned cgminer replies, so nothing real is ever opened.

    python tests/avalon-audit/cgminer_door.py
    python tests/avalon-audit/cgminer_door.py --script OLD.py --config OLD_configuration.yaml

--script / --config let the same door run against the pre-change bytes (red run).
Exit 0 only when every door passes.
"""

import argparse
import importlib.util
import io
import json
import os
import re
import sys
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOST = "192.0.2.77"          # TEST-NET-1, never a real miner

RESULTS = []


def door(did, name, ok, detail=""):
    RESULTS.append(ok)
    print(f"{did} {'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


SUMMARY = {"SUMMARY": [{"MHS 5m": 90_000_000, "Elapsed": 100, "Accepted": 5, "Rejected": 0}]}
MM = ("Fan1[3000] FanR[40%] TAvg[70] ITemp[30] OTemp[40] HBTemp[50] TMax[80] TarT[75] "
      "GHSmm[90000] PS[0 1213 2112 36 760 2110 817] Freq[500] WORKMODE[1] LcdOnoff[1]")
STATS = {"STATS": [{"MM ID0": MM}]}


class Shim:
    """Stands in for the `socket` module inside the script under test."""

    AF_INET = 2
    SOCK_STREAM = 1
    timeout = TimeoutError

    def __init__(self, replies):
        self.replies = replies      # command -> dict (or None = refuse the connection)
        self.opened = 0
        self.connects = []

    def socket(self, *a, **k):
        shim = self

        class S:
            def __init__(self):
                shim.opened += 1
                self.cmd = None
                self.sent = False

            def settimeout(self, t):
                pass

            def connect(self, addr):
                shim.connects.append(addr)

            def sendall(self, data):
                self.cmd = json.loads(data.decode().strip())["command"]

            def recv(self, n):
                if self.sent:
                    return b""
                self.sent = True
                rep = shim.replies.get(self.cmd)
                if rep is None:
                    raise ConnectionRefusedError("refused")
                return json.dumps(rep).encode()

            def close(self):
                pass

        return S()


def run_script(path, argv, replies):
    spec = importlib.util.spec_from_file_location("avalon_cgminer_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    shim = Shim(replies)
    mod.socket = shim
    old = sys.argv
    sys.argv = ["avalon_cgminer.py"] + argv
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            mod.main()
    finally:
        sys.argv = old
    return json.loads(buf.getvalue().strip().splitlines()[-1]), shim


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", default=os.path.join(ROOT, "scripts", "avalon_cgminer.py"))
    ap.add_argument("--config", default=os.path.join(ROOT, "configuration.yaml"))
    args = ap.parse_args()
    good = {"summary": SUMMARY, "stats": STATS}

    # ---- item 1: the miner host is an argument, empty opens nothing ----------
    for did, label, argv in (("D1a", "no argument", []), ("D1b", "empty argument", [""]),
                             ("D1c", "blank argument", ["   "])):
        res, shim = run_script(args.script, argv, good)
        door(did, f"{label}: no socket opened, error set, not reachable",
             shim.opened == 0 and bool(res["error"]) and res["api_reachable"] is False,
             f"sockets={shim.opened} error={res['error']!r}")

    res, shim = run_script(args.script, [HOST], good)
    door("D1d", "host given: every connection goes to that host:4028 and nowhere else",
         shim.opened == 2 and set(shim.connects) == {(HOST, 4028)} and res["api_reachable"] is True,
         f"connects={shim.connects}")

    cfg = open(args.config, encoding="utf-8").read()
    m = re.search(r"name: \"Avalon Miner Stats\"\s*\n(.*?)value_template", cfg, re.S)
    block = m.group(1) if m else ""
    door("D1e", "configuration.yaml passes the site profile miner_host to the script",
         "avalon_cgminer.py" in block and "sensor.avalon_site_profile" in block and "miner_host" in block,
         "command block found" if m else "Avalon Miner Stats block not found")

    # ---- item 7: a stats failure sets error -----------------------------------
    cases = (
        ("D7a", "stats call refused (summary ok)", {"summary": SUMMARY, "stats": None}),
        ("D7b", "stats reply is an error object", {"summary": SUMMARY, "stats": {"error": "boom"}}),
        ("D7c", "stats reply has no MM ID0", {"summary": SUMMARY, "stats": {"STATS": [{"ID": 1}]}}),
    )
    for did, label, replies in cases:
        res, _ = run_script(args.script, [HOST], replies)
        door(did, f"{label}: error set, summary still reachable",
             bool(res["error"]) and res["api_reachable"] is True,
             f"error={res['error']!r}")
    for label, mm in (("no PS[", MM.replace("PS[0 1213 2112 36 760 2110 817] ", "")),
                      ("empty PS[]", MM.replace("PS[0 1213 2112 36 760 2110 817]", "PS[]")),
                      ("non-numeric PS[x y abc]", MM.replace("PS[0 1213 2112 36 760 2110 817]", "PS[x y abc]"))):
        assert mm != MM
        res, _ = run_script(args.script, [HOST], {"summary": SUMMARY, "stats": {"STATS": [{"MM ID0": mm}]}})
        door("D7e", f"MM ID0 with {label}: error set, summary still reachable",
             bool(res["error"]) and "PS total" in res["error"] and res["api_reachable"] is True,
             f"error={res['error']!r} power_w={res['power_w']}")
    res, _ = run_script(args.script, [HOST], good)
    door("D7d", "healthy poll: error stays None, power read", res["error"] is None and res["power_w"] == 817,
         f"error={res['error']!r} power_w={res['power_w']}")

    failed = RESULTS.count(False)
    print(f"{len(RESULTS)} doors, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
