"""Compile every template string in the package (branch not taken included) and check the shape.

    python tests/avalon-counters/package_shape.py

Catches a Jinja syntax error in a branch no case exercises, and prints the counts a packet quotes.
Exit 0 = clean.
"""
import os
import subprocess
import sys

import yaml

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
PKG = os.path.join(REPO, "packages", "avalon_display.yaml")
# Files frozen until the 13/12 revision (export-price row change): zero diff against the base the change was cut from.
BASE_SHA = "6616411"
FROZEN = ["packages/avalon_solar_mining.yaml", "packages/avalon_logging.yaml", "configuration.yaml"]
HA_FILTERS = {"is_number", "float", "round", "as_timestamp", "abs", "max", "default", "int", "lower",
              "replace", "trim", "min", "length", "select", "map", "list", "first", "last", "string"}


def main():
    try:
        from jinja2 import Environment
    except ImportError:
        print("jinja2 is not installed; skipping (source_sums.py needs it too)")
        return 2
    doc = yaml.safe_load(open(PKG, encoding="utf-8"))
    env = Environment(undefined=__import__("jinja2").StrictUndefined)
    bad = []

    def walk(node, path=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + "/" + str(k))
            return
        if isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, path + "[%d]" % i)
            return
        if isinstance(node, str) and ("{{" in node or "{%" in node):
            try:
                env.parse(node)
            except Exception as e:                       # noqa: BLE001 - report, do not raise
                bad.append((path, str(e).splitlines()[0]))

    walk(doc)
    blocks = [b for b in doc["template"] if "triggers" in b]
    # Two trigger blocks after P15+P16: the held site first, the counters second. Pick the counter
    # block by its own content, never by position, so adding a block cannot silently point the
    # counts at the wrong one.
    counters = [b for b in blocks if any(x["unique_id"] == "avalon_display_acc_kwh" for x in b["sensor"])]
    assert len(counters) == 1, "expected one counter block, found %d" % len(counters)
    counter_block = counters[0]
    print("top-level keys:  %s" % ", ".join(doc))
    print("template blocks: %d (trigger blocks: %d)" % (len(doc["template"]), len(blocks)))
    print("statistics sensors: %s" % ", ".join(s["unique_id"] for s in doc.get("sensor", [])))
    for n, b in enumerate(blocks, 1):
        print("trigger block %d: %d variables, %d sensors (%s)"
              % (n, len(b.get("variables", {})), len(b["sensor"]), ", ".join(x["unique_id"] for x in b["sensor"])))
    print("counter block variables: %d" % len(counter_block.get("variables", {})))
    print("template strings compiled: %s" % ("all ok" if not bad else "FAILURES"))
    for path, err in bad:
        print("   FAIL %s: %s" % (path, err))
    r = subprocess.run(["git", "-C", REPO, "diff", "--name-only", BASE_SHA, "--"] + FROZEN, capture_output=True, text=True)
    if r.returncode != 0:
        print("frozen files: FAIL, could not diff against %s: %s" % (BASE_SHA, r.stderr.strip()))
        return 1
    changed = r.stdout.split()
    print("frozen files vs %s (%s): %s" % (BASE_SHA, ", ".join(FROZEN), "zero diff" if not changed else "CHANGED " + ", ".join(changed)))
    return 1 if (bad or changed) else 0


if __name__ == "__main__":
    sys.exit(main())
