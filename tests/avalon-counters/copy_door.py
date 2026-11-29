"""Copy door for packages/avalon_display.yaml: the card's counters are 5-minute copies of the 10 s accumulators.

    python -I tests/avalon-counters/copy_door.py        up, run about 32 minutes on the REAL clock, then remove everything

Runs the SHIPPED package byte for byte in a throwaway HA with a steady 1000 W feed. Nothing is probed.
What it proves, in order:
  C1  at every 5-minute copy (read 3 s after it) each of the 11 counters equals its accumulator, exactly
  C2  between copies a counter does not move, and a counter carries no last_ts attribute
  C3  kWh over three whole copy periods = feed x time (the maths is the 10 s tick's, untouched)
  C4  a restart drops no counter and no accumulator (no reset in the statistics)
  C5  the recorder wrote a handful of counter rows and NO accumulator rows
  C6  an accumulator with no number starts from its counter's value
Standard library only. The container and volume are removed at the end, pass or fail.
"""
import json, os, sys, tempfile, time, urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I implies -P: the script's folder is not on sys.path
import run_tests as rt

HA, VOL, PORT = "avalon-cc-ha", "avalon-cc-config", 18125
rt.NAME, rt.VOL, rt.PORT = HA, VOL, PORT
rt.BASE = "http://127.0.0.1:%d" % PORT
rt.CLIENT_ID = rt.BASE + "/"
rt.WORK = os.path.join(tempfile.gettempdir(), "avalon_cc_work")
rt.TOKFILE = os.path.join(rt.WORK, "tokens.json")

FEED_W = 1000
COPY_S = 300
results = []


def say(msg):
    print("%s  %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def record(label, ok, detail=""):
    results.append((label, ok))
    say("%s  %s %s" % ("PASS" if ok else "FAIL", label, detail))


def up():
    down(quiet=True)
    d = rt.build_config()
    rt.guard_port()
    rt.sh(["docker", "volume", "create", VOL])
    rt.sh(["docker", "create", "--name", HA, "--memory", "1g", "-v", VOL + ":/config", "-p", "%d:8123" % PORT,
           "-e", "TZ=Australia/Sydney", rt.IMAGE])
    rt.sh(["docker", "cp", d + os.sep + ".", HA + ":/config"])
    rt.sh(["docker", "start", HA])
    rt.onboard()
    rt.wait_ready()
    rt.set_inputs({"power_w": FEED_W, "price": 0.2, "renewables": 40, "heat": True, "price_ok": True, "renew_ok": True, "site": "bedroom"})
    say("up: HA created, feed %d W" % FEED_W)


def down(quiet=False):
    rt.sh(["docker", "rm", "-f", HA], check=False)
    rt.sh(["docker", "volume", "rm", "-f", VOL], check=False)
    if not quiet:
        say("removed container %s and volume %s" % (HA, VOL))


def sleep_until(ts):
    time.sleep(max(0.0, ts - time.time()))


def next_copy(after=None):
    """Wall-clock time of the next copy (minute % 5 == 0, second 5) strictly after `after`."""
    now = after if after is not None else time.time()
    return ((now - 5) // COPY_S + 1) * COPY_S + 5


def both():
    """(counters, accumulators) as the raw state strings."""
    c = {k: (rt.state(rt.PFX + k) or {}).get("state") for k in rt.COUNTERS}
    a = {k: (rt.state(rt.ACC + k) or {}).get("state") for k in rt.COUNTERS}
    return c, a


def num(d):
    return {k: float(v) for k, v in d.items()}


def main():
    up()
    try:
        # first copy after the stand-ins settled, then six reads one period apart
        t = next_copy(time.time() + 20)
        reads = []
        for i in range(6):
            sleep_until(t + 3)
            c, a = both()
            attrs_ok = all("last_ts" not in (rt.state(rt.PFX + k) or {}).get("attributes", {}) for k in rt.COUNTERS)
            reads.append((t, c, a, attrs_ok))
            same = [k for k in rt.COUNTERS if c[k] != a[k]]
            record("C1 copy %d (%s): counters equal accumulators" % (i + 1, time.strftime("%H:%M:%S", time.localtime(t))), not same,
                   "differing: %s" % same if same else "(11 of 11, kwh %s)" % c["kwh"])
            # mid-period: nothing moves
            sleep_until(t + 150)
            c2, _ = both()
            moved = [k for k in rt.COUNTERS if c2[k] != c[k]]
            record("C2 copy %d: counters did not move 150 s later, no last_ts attribute" % (i + 1), (not moved) and attrs_ok,
                   "moved: %s" % moved if moved else "")
            if i == 3:
                # C4: restart after the fourth copy, read before and after
                sleep_until(t + 200)
                before_c, before_a = both()
                rt.restart()
                after_c, after_a = both()
                drop = [k for k in rt.COUNTERS if float(after_c[k]) < float(before_c[k]) - 1e-9 or float(after_a[k]) < float(before_a[k]) - 1e-9]
                record("C4 restart: no counter and no accumulator dropped", not drop, "dropped: %s" % drop if drop else "(kwh %s -> %s, acc %s -> %s)" % (before_c["kwh"], after_c["kwh"], before_a["kwh"], after_a["kwh"]))
            t = next_copy(max(t, time.time()))
        # C3: copies 1 and 4 are three periods apart, before the restart
        k1, k4 = float(reads[0][1]["kwh"]), float(reads[3][1]["kwh"])
        want = FEED_W / 1000.0 * (reads[3][0] - reads[0][0]) / 3600.0
        record("C3 kWh over three periods = feed x time", abs((k4 - k1) - want) <= 0.001, "(got %.6f, want %.6f)" % (k4 - k1, want))
        # C5: recorder rows over the whole run
        start = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(reads[0][0] - 600))
        rows = {}
        for eid in (rt.PFX + "kwh", rt.ACC + "kwh", rt.PFX + "cost_cents", rt.ACC + "cost_cents"):
            q = "history/period/%s?filter_entity_id=%s&minimal_response&no_attributes" % (urllib.parse.quote(start), eid)
            res = rt.api("GET", q)
            rows[eid] = len(res[0]) if res else 0
        say("recorder rows: %s" % json.dumps(rows))
        record("C5 recorder: accumulators wrote 0 rows, counters at most 12", rows[rt.ACC + "kwh"] == 0 and rows[rt.ACC + "cost_cents"] == 0
               and 1 <= rows[rt.PFX + "kwh"] <= 12 and 1 <= rows[rt.PFX + "cost_cents"] <= 12)
        # C6: an accumulator with no number starts from its counter
        sleep_until(next_copy() + 3)
        rt.api("POST", "states/" + rt.ACC + "kwh", {"state": "unknown", "attributes": {}})
        cnt = float(rt.state(rt.PFX + "kwh")["state"])
        rt.sleep_past(3.0)
        acc = float(rt.state(rt.ACC + "kwh")["state"])
        record("C6 accumulator with no number starts from its counter", cnt - 1e-9 <= acc <= cnt + 0.001, "(counter %s, accumulator %s)" % (cnt, acc))
    finally:
        down()
    bad = [l for l, ok in results if not ok]
    print("\nSUMMARY\n%d/%d PASS%s" % (len(results) - len(bad), len(results), "" if not bad else ", FAILED: " + "; ".join(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
