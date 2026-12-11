"""Dusk door for packages/avalon_display.yaml: a solar share under 0.1 W must not break acc_solar_kwh.

    python -I tests/avalon-counters/float_door.py      up, about 4 minutes on the real clock, then remove everything

A number below 1e-4 renders as 9.8e-05, which HA keeps as TEXT. On 06/12 (84 errors) the miner was idle, so
0 * "<share>" gave "" and the acc_solar_kwh state template raised. Mining, the same share breaks the
variables block instead and all eleven counters stop.
Also run by `run_tests.py tests` (ONLY=float picks it alone). Uses source_door.py's stand-ins and container (avalon-p16-src), so never beside it.
The counter is rounded to 6 dp and one tick of such a share adds under 5e-7 kWh, so it cannot visibly move
DURING the trickle: there the proof is no render error and last_ts still advancing; it must move up after.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I drops the script dir
import source_door as sd

rt = sd.rt
ACC = "sensor.avalon_display_acc_solar_kwh"


def acc():
    s = rt.state(ACC) or {}
    return sd.num(s.get("state")), sd.num((s.get("attributes") or {}).get("last_ts"))


def errors():
    """HA logs this failure as 'Error doing job: Task exception was never retrieved', without the entity id."""
    r = rt.sh_rc(["docker", "logs", sd.HA])
    assert r[0] == 0, "docker logs failed"
    return [l for l in (r[1] + r[2]).splitlines() if "TemplateError:" in l or "Error rendering" in l]


def ticks():
    """last_ts of all eleven counters: the failing one aborts the update of those after it in the block."""
    return {c: sd.num(((rt.state(rt.ACC + c) or {}).get("attributes") or {}).get("last_ts")) for c in rt.COUNTERS}


def idle_dusk():
    """The 06/12 shape: not mining, so p_kw is int 0, and 0 * "5e-05" (the share as text) is ""."""
    rt.set_inputs({"power_w": 0})
    sd.set_profile("idle")
    all0 = ticks()
    time.sleep(45)
    all1 = ticks()
    err = errors()
    attributed, share = sd.attr(sd.STATE, "attributed"), sd.num(sd.attr(sd.STATE, "share_solar"))
    sd.record("not mining: attributed, solar share under 1e-4", attributed is True and share is not None and share < 1e-4,
              "attributed %r, share_solar %r" % (attributed, share))
    sd.record("not mining: no template error in the log", not err, "%d error lines%s" % (len(err), ": " + err[0][-170:] if err else ""))
    frozen = [c for c in rt.COUNTERS if None in (all0[c], all1[c]) or all1[c] - all0[c] < 30]
    sd.record("not mining: all %d counters keep rendering" % len(rt.COUNTERS), not frozen, "frozen: %s" % (frozen or "none"))


def run():
    if not sd.check_standins():
        return
    sd.SD["profiles"]["day"] = {"s": 0.5, "b": 0.0, "g": 0.5, "l": 1.0, "e": 0.5}
    sd.SD["profiles"]["dusk"] = {"s": 0.0001, "b": 0.0, "g": 1.0, "l": 1.0, "e": 0.0001}
    sd.SD["profiles"]["idle"] = {"s": 0.0002, "b": 0.0, "g": 4.0, "l": 4.0, "e": 0.0002}  # share 5e-05, reading itself not under 1e-4
    sd.set_profile("day")
    time.sleep(30)
    day, _ = acc()
    sd.record("daytime: acc_solar_kwh is counting", day is not None and day > 0, "state %s" % day)
    idle_dusk()
    seen = len(errors())
    rt.set_inputs({"power_w": 800})
    sd.set_profile("dusk")
    v0, t0, all0 = *acc(), ticks()
    time.sleep(45)
    v1, t1, all1 = *acc(), ticks()
    err = errors()[seen:]
    share = sd.num(sd.attr(sd.STATE, "share_solar"))
    p = sd.SD["profiles"]["dusk"]
    kw = 0.8 * p["s"] / (p["s"] + p["g"])  # 800 W miner x solar share
    sd.record("dusk: solar rate under 1e-4 kW and source_state followed", 0 < kw < 1e-4 and share is not None and share < 0.001,
              "rate %.3g kW, share_solar %r" % (kw, share))
    sd.record("dusk: no template error in the log", not err, "%d error lines%s" % (len(err), ": " + err[0][-120:] if err else ""))
    frozen = [c for c in rt.COUNTERS if None in (all0[c], all1[c]) or all1[c] - all0[c] < 30]
    sd.record("dusk: all %d counters keep rendering (last_ts advances)" % len(rt.COUNTERS), not frozen, "frozen: %s" % (frozen or "none"))
    sd.record("dusk: acc_solar_kwh not lower", None not in (v0, v1) and v1 >= v0, "state %s -> %s" % (v0, v1))
    sd.set_profile("day")
    time.sleep(30)
    after, _ = acc()
    sd.record("after dusk: acc_solar_kwh moves up", None not in (after, v1) and after > v1, "state %s -> %s" % (v1, after))
    sd.hash_bar()


if __name__ == "__main__":
    try:
        sd.up()
        run()
    finally:
        sd.down()
    print("\nSUMMARY")
    for label, ok in sd.results:
        print("  %-72s %s" % (label, "PASS" if ok else "FAIL"))
    bad = [l for l, ok in sd.results if not ok]
    print("%d/%d PASS%s" % (len(sd.results) - len(bad), len(sd.results), "" if not bad else ", FAILED: " + ", ".join(bad)))
    sys.exit(1 if bad else 0)
