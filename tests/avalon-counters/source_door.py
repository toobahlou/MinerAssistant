"""Source door for packages/avalon_display.yaml: the five measured sources, the Envoy check, stale.

    python -I tests/avalon-counters/source_door.py      up, run every leg on the real clock (about 19 min), then remove everything

Runs the SHIPPED package (the command_line site probe is cut out exactly as run_tests.py cuts it,
and the held site is forced to garage) against stand-ins for the four Powerwall sensors and the
Envoy (config/standins_sources.yaml). Expected values live in expected.json under "source_door",
written before the first run.

What only a running HA can prove, and this proves it:
  * last_reported moves when the value does NOT change, so the 120 s stale test is about silence,
    not about a reading sitting still;
  * age_coverage_ratio starts at 0 off a single sample and fills as reports arrive, so "warming"
    cannot be passed by a mean off one tick, and the check only runs past cover_min (0.8);
  * a mean from BOTH meters is what the check judges: 737 W apart at coverage is `disagree` and
    blocks attribution, then clears as the lagging mean catches up;
  * the counters move by the shares in the shipped variable block: solar/battery at 0 c, only the
    grid slice costed (W4), the plain grid-only cost at 16.0 c per hour (W5b), the negative price
    path at -4.0 c per hour (W5), the miner-above-load guard, and a non-number source;
  * the tick's sum check holds on live counters.

Standard library only. Containers: avalon-p16-src (+ its volume). Removed at the end, always.
"""
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.request

# python -I does not put the script's directory on sys.path (it implies -P), so the sibling import
# has to be wired by hand. site_door.py in C2 has the same import and the same -I in its docstring
# and would die with ModuleNotFoundError before it starts.
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import run_tests as rt

HA, VOL, PORT = "avalon-p16-src", "avalon-p16-src-config", 18125
rt.NAME, rt.VOL, rt.PORT = HA, VOL, PORT
rt.BASE = "http://127.0.0.1:%d" % PORT
rt.CLIENT_ID = rt.BASE + "/"
rt.WORK = os.path.join(tempfile.gettempdir(), "avalon_p16_src_work")
rt.TOKFILE = os.path.join(rt.WORK, "tokens.json")

SD = rt.EXP["source_door"]
STATE = "sensor.avalon_display_source_state"
SIX = ["solar_kwh", "battery_kwh", "grid_ren_kwh", "grid_other_kwh", "grid_unsplit_kwh", "unattributed_kwh"]
SRC = {
    "s": "sensor.powerwall_192_168_1_123_solar_power",
    "b": "sensor.powerwall_192_168_1_123_battery_power",
    "g": "sensor.powerwall_192_168_1_123_site_power",
    "l": "sensor.powerwall_192_168_1_123_load_power",
    "e": "sensor.envoy_122427013356_current_power_production",
}
PW_MEAN, EN_MEAN = "sensor.avalon_pw_solar_10m_mean", "sensor.avalon_envoy_solar_10m_mean"

results, log = [], []


def say(msg):
    line = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    log.append(line)


def record(label, ok, detail=""):
    results.append((label, bool(ok)))
    say("%s  %s %s" % ("PASS" if ok else "FAIL", label, detail))


# ------------------------------------------------------------------ HA plumbing
def post_text(path, body):
    """POST /api/template returns text/plain, which rt.raw() cannot parse; this is the one call that needs it."""
    hdr = {"Content-Type": "application/json", "Authorization": "Bearer " + rt.token()}
    rq = urllib.request.Request(rt.BASE + path, data=json.dumps(body).encode(), headers=hdr, method="POST")
    with urllib.request.urlopen(rq, timeout=20) as r:
        return r.read().decode()


def tpl(expr):
    return post_text("/api/template", {"template": expr}).strip()


def attr(eid, name):
    s = rt.state(eid) or {}
    return (s.get("attributes") or {}).get(name)


def src():
    s = rt.state(STATE) or {}
    return s.get("state"), (s.get("attributes") or {})


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _sv(eid):
    """An entity's state as a stripped string ('' when it is missing or null)."""
    s = rt.state(eid) or {}
    v = s.get("state")
    return "" if v is None else str(v).strip()


def same(want, got):
    """Whether a stand-in sensor has caught up with the value written to its input_text.

    A numeric write is carried when the sensor reads it (within 1e-3; the states are strings like
    "1.156"). A NON-numeric write can never be carried: the five stand-ins are numeric-typed template
    sensors (unit_of_measurement kW, state_class measurement), so HA runs the state through its
    number validator and a write like W7's "n/a" becomes None -> "unknown". There the ordering the
    poll establishes is that the stale NUMBER is gone - a non-numeric, non-empty state - not that
    the sensor equals "n/a". Comparing the two as strings would never be true and would burn the
    full timeout on W7.
    """
    w = num(want)
    if w is None:
        return got != "" and num(got) is None
    g = num(got)
    return g is not None and abs(w - g) <= 0.001


def await_sources(timeout=30, step=1.0):
    """Poll the five stand-in SENSORS until each has caught up with the value just written to its input_text.

    "Caught up" is per value: a number must be there (1e-3), and a non-numeric write is carried as a
    non-numeric state, because a numeric-typed sensor cannot hold a string - see same().

    The counter block and the stand-ins are two independent 10 s time_pattern renders, and nothing
    orders them against each other. sleep_past() past the next boundary proves the COUNTER rendered;
    it does not prove the stand-in it reads had rendered first. So a counter tick can read a stand-in
    still carrying the PREVIOUS profile - run 7's W6 red at 17:16:23 (guard=passed off a stale l=1.0
    when the write was l=0.5), run 1's W6, and run 6's W6 the time the toss went the other way. The
    same exposure sits under every leg, so this waits at the choke point (settle) rather than at W6.

    The input_text is only the EXPECTATION - it lands synchronously, so polling it would pass
    instantly and reproduce the bug. The poll is on SRC.values(), the exact sensor ids the package
    reads: once those carry the write, one boundary later the counter reads them.

    Silent on success, so a clean run stays at 33 rows; on timeout it records one FAIL naming each
    stale entity and its actual value and returns False, and the caller carries on to the end.
    """
    want = {k: _sv("input_text.src_" + k) for k in SRC}
    deadline = time.time() + timeout
    while True:
        stale = ["%s=%r (want %r)" % (eid, _sv(eid), want[k])
                 for k, eid in SRC.items() if not same(want[k], _sv(eid))]
        if not stale:
            return True
        if time.time() >= deadline:
            record("stand-ins carry the profile write", False,
                   "stale after %d s: %s" % (timeout, ", ".join(stale)))
            return False
        time.sleep(step)


def settle():
    """An input written between ticks is only in the sensor on the NEXT tick.

    The counter block is a trigger template sensor on a 10 s time_pattern, so a value written by
    set_profile, or by up()'s input forcing, reaches it only when it next renders. Reading
    source_state in the same second as the write returns the PREVIOUS tick (run 1, 27/11: W1 read 8 s
    early as not_garage/not_mining, W6 read guard=passed on the tick before the guard profile).
    sleep_past waits past the first boundary STRICTLY AFTER the write, plus the harness's own 3 s
    margin: up() forced site=garage at 15:18:20.5, so the tick at :20 had already rendered and
    could not carry it; the :30 tick could (run 3, 27/11: W1 read not_garage 2 s after up because
    the old wait stopped at :23). The window tests keep sleep_to_grid, whose write alignment lands
    exactly one 60 s window later.

    await_sources() comes first: the boundary sleep_past waits for orders the counter's render, not
    the stand-ins' render on that same boundary, and the counter reads the stand-ins. Both callers
    (set_profile and the top of run() after up()) come through here, so the ordering is fixed once.
    """
    await_sources()
    rt.sleep_past()


def set_profile(name, price=None):
    p = SD["profiles"][name]
    for k in ("s", "b", "g", "l", "e"):
        rt.api("POST", "services/input_text/set_value", {"entity_id": "input_text.src_" + k, "value": str(p[k])})
    if price is not None:
        rt.api("POST", "services/input_number/set_value", {"entity_id": "input_number.test_price", "value": price})
    say("profile %s -> %s (price %s)" % (name, p, "unchanged" if price is None else price))
    settle()


def up():
    down(quiet=True)
    d = rt.build_config(sources=True)
    rt.sh(["docker", "volume", "create", VOL])
    rt.sh(["docker", "create", "--name", HA, "--memory", "1g", "-v", VOL + ":/config", "-p", "%d:8123" % PORT,
           "-e", "TZ=Australia/Sydney", rt.IMAGE])
    rt.sh(["docker", "cp", d + os.sep + ".", HA + ":/config"])
    rt.sh(["docker", "start", HA])
    rt.onboard()
    rt.wait_ready()
    rt.set_inputs({"power_w": 800, "price": SD["price"], "renewables": SD["renewables"], "heat": True,
                   "price_ok": True, "renew_ok": True})
    rt.set_inputs({"site": "garage"})
    say("up: %s at %s, held site forced to garage, miner 800 W" % (HA, rt.IMAGE))


def down(quiet=False):
    names = rt.sh(["docker", "ps", "-a", "--format", "{{.Names}}"], check=False).split()
    gone = [n for n in (HA,) if n in names]
    rt.sh(["docker", "rm", "-f", HA], check=False)
    rt.sh(["docker", "volume", "rm", "-f", VOL], check=False)
    if not quiet:
        # The door's own word on cleanup is not evidence: run 2 printed "removed container [], volume
        # avalon-p16-src-config" while the volume still existed. Re-list after the rm and record it,
        # so the SUMMARY carries the door's own post-run listing next to the operator's.
        #
        # The re-list answers TWO questions, and the second one is why this is not rt.sh: that the
        # objects are absent, AND that docker was there to be asked. Read through sh(check=False) a
        # dead engine returns the same '' as an empty list, so `not survived` alone records PASS "are
        # gone" on a run that lost the engine mid-cleanup - this lane's own failure mode (runs 4, 5,
        # and the 15:12/15:56 drops). The return code is what turns absence into testimony; without
        # it the row says UNPROVEN and FAILs, which is the only honest verdict for silence.
        #
        # `docker info` is asked FIRST and gated too: it is the one call that says the daemon was
        # reachable at all, so a run where the engine answered `ps` off a stale socket but not the
        # volume API cannot pass on the strength of two empty strings. All three codes go into the
        # PASS label, so the reader does not have to take "are gone" on trust.
        rc_i, _, err_i = rt.sh_rc(["docker", "info"])
        rc_c, out_c, err_c = rt.sh_rc(["docker", "ps", "-a", "--format", "{{.Names}}"])
        rc_v, out_v, err_v = rt.sh_rc(["docker", "volume", "ls", "--format", "{{.Name}}"])
        left_c, left_v = out_c.split(), out_v.split()
        survived = [n for n in left_c if n == HA] + [v for v in left_v if v == VOL]
        answered = rc_i == 0 and rc_c == 0 and rc_v == 0
        say("removed container %s, volume %s" % (gone, VOL))
        if answered and not survived:
            record("cleanup: %s and %s are gone (docker info %d, ps %d, volume ls %d)"
                   % (HA, VOL, rc_i, rc_c, rc_v), True,
                   "post-rm ps -a avalon* %s | volume ls avalon* %s"
                   % ([n for n in left_c if n.startswith("avalon")],
                      [v for v in left_v if v.startswith("avalon")]))
        elif answered:
            # Docker spoke and named the objects: the cleanup did not happen. A separate row from the
            # silent case, because "docker did not answer" would be a false description of this.
            record("cleanup FAILED: %s still present (ps %s, volume %s)"
                   % (survived, rc_c, rc_v), False,
                   "post-rm ps -a avalon* %s | volume ls avalon* %s"
                   % ([n for n in left_c if n.startswith("avalon")],
                      [v for v in left_v if v.startswith("avalon")]))
        else:
            said = (err_i.strip() or err_c.strip() or err_v.strip()).splitlines()
            record("cleanup unproven: docker did not answer (docker info rc %d, ps rc %d, volume rc %d)"
                   % (rc_i, rc_c, rc_v), False,
                   "nothing re-listed to read%s" % (", stderr: " + said[0][:160] if said else ""))


def check_standins():
    missing = [e for e in SRC.values() if rt.state(e) is None]
    if missing:
        live = sorted(x["entity_id"] for x in rt.api("GET", "states")
                      if "powerwall" in x["entity_id"] or "envoy" in x["entity_id"])
        record("stand-in entity ids", False, "missing %s; live powerwall/envoy ids: %s" % (missing, live))
        return False
    record("stand-in entity ids", True, "%d ids, the exact ones the package reads" % len(SRC))
    return True


def last_reported_proof():
    """The premise the stale test rests on: an UNCHANGED reading still moves last_reported."""
    eid = SRC["s"]
    a_rep, a_upd = tpl("{{ states.%s.last_reported.isoformat() }}" % eid), tpl("{{ states.%s.last_updated.isoformat() }}" % eid)
    v0 = tpl("{{ states('%s') }}" % eid)
    time.sleep(35)
    b_rep, b_upd = tpl("{{ states.%s.last_reported.isoformat() }}" % eid), tpl("{{ states.%s.last_updated.isoformat() }}" % eid)
    v1 = tpl("{{ states('%s') }}" % eid)
    moved = a_rep < b_rep
    record("last_reported moves on an unchanged value", (v0 == v1) and moved,
           "value %s -> %s | last_reported %s -> %s | last_updated %s -> %s"
           % (v0, v1, a_rep, b_rep, a_upd, b_upd))
    return moved


def coverage_proof():
    """One sample gives 0 coverage; coverage then grows with the window, not with 'a mean exists'."""
    cov_s, cov_e, mean_s, mean_e = (tpl("{{ state_attr('%s','age_coverage_ratio') }}" % PW_MEAN),
                                    tpl("{{ state_attr('%s','age_coverage_ratio') }}" % EN_MEAN),
                                    tpl("{{ states('%s') }}" % PW_MEAN), tpl("{{ states('%s') }}" % EN_MEAN))
    c1 = num(cov_s)
    time.sleep(40)
    c2 = num(tpl("{{ state_attr('%s','age_coverage_ratio') }}" % PW_MEAN))
    grew = (c1 is not None and c2 is not None and c2 > c1)
    record("coverage counts samples, not samples-with-a-change", c1 is not None and grew,
           "solar cover %s -> %s while the mean stayed %s (envoy mean %s)" % (cov_s, c2, mean_s, mean_e))
    return c1


def wait_state(want, timeout=900, step=5):
    end, seen = time.time() + timeout, []
    while time.time() < end:
        st, a = src()
        if st != (seen[-1] if seen else None):
            seen.append(st)
            say("source_state -> %s (envoy_check %s, gap %s W, band %s W, cover %s/%s)"
                % (st, a.get("envoy_check"), a.get("gap_w"), a.get("band_w"), a.get("solar_cover"), a.get("envoy_cover")))
        if st == want:
            return True
        time.sleep(step)
    record("wait for %s" % want, False, "still %s after %d s" % (src()[0], timeout))
    return False


def wait_gap(pin, timeout=900, step=5):
    """Wait until the gap attribute is the pinned value. gap_w is '' until the Envoy check runs.

    Convergence bound, not a measurement: its own PASS row carries the pin, the tolerance and the
    measured elapsed in the detail (the label stays fixed so runs compare row by row), and the FAIL
    row carries what the gap was still reading. The three attributes are asserted separately by
    expect_attrs("W3", ...) after the window, which is the row a band or share failure lands on.
    """
    want, tol = pin[0], pin[1]
    start = time.time()
    end = start + timeout
    while time.time() < end:
        g = num(attr(STATE, "gap_w"))
        if g is not None and abs(g - want) <= tol:
            elapsed = int(round(time.time() - start))
            say("gap_w -> %s W (pin %s +/- %s W) after %d s" % (g, want, tol, elapsed))
            record("W3 gap_w converged to pin", True,
                   "gap_w %s W (pin %s +/- %s W) after %d s" % (g, want, tol, elapsed))
            return True
        time.sleep(step)
    record("W3 gap_w did not converge to pin", False,
           "gap_w still %r (pin %s +/- %s W) after %d s (band %r)"
           % (attr(STATE, "gap_w"), want, tol, timeout, attr(STATE, "band_w")))
    return False


def window(label, per_hour):
    exp = {k: v * SD["window_s"] / 3600.0 for k, v in per_hour.items()}
    rt.sleep_to_grid()
    before = rt.read_counters()
    time.sleep(SD["window_s"])
    after = rt.read_counters()
    say("counters over %d s, expected vs actual:" % SD["window_s"])
    rt.compare(before, after, exp, label, results)
    d = {c: (after[c] - before[c]) if (before[c] is not None and after[c] is not None) else None for c in rt.COUNTERS}
    if any(d[c] is None for c in SIX + ["kwh"]):
        record(label + " sum check", False, "a counter is missing")
    else:
        s6 = sum(d[c] for c in SIX)
        resid = abs(s6 - d["kwh"])
        record(label + " sum check", resid <= 5e-6,
               "solar+battery+ren+other+unsplit+unattributed %.9f  kwh %.9f  residual %.1e" % (s6, d["kwh"], resid))


def expect_attrs(label, want, row=None):
    ok = True
    for k, v in want.items():
        got = attr(STATE, k)
        if v == "empty":
            good = got == ""
        elif isinstance(v, (list, tuple)):
            g = num(got)
            good = g is not None and abs(g - v[0]) <= v[1]
        elif isinstance(v, float):
            g = num(got)
            good = g is not None and abs(g - v) <= 1e-5
        else:
            good = got == v or num(got) == v
        ok &= good
        say("   attr %-14s expected %-12s actual %-12s %s" % (k, v, repr(got), "ok" if good else "FAIL"))
    record(row or (label + " attributes"), ok)


def restart_leg():
    """A fresh statistics window: the first coverage off ONE sample is 0, and the check cannot run."""
    rt.sh(["docker", "restart", HA])
    rt.wait_api()
    first = None
    end = time.time() + 90
    while time.time() < end:
        c = num(tpl("{{ state_attr('%s','age_coverage_ratio') }}" % PW_MEAN))
        if c is not None:
            first = c
            break
        time.sleep(1)
    st, a = src()
    record("one sample gives 0 coverage (after a restart)", first == 0.0,
           "first coverage read off the fresh window %r, envoy_check %s, state %s" % (first, a.get("envoy_check"), st))
    rt.wait_ready()
    say("after the restart the box is healthy again")


def hash_bar():
    """The container must run THIS tree's package, minus exactly the probe block build_config cuts.

    The earlier version compared the container's (cut) file against the shipped file, so it could never
    pass: two different texts by construction. The bar is the cut text, and separately the proof that the
    cut removed the command_line probe and nothing else."""
    inside = rt.sh(["docker", "exec", HA, "cat", "/config/packages/avalon_display.yaml"]).replace("\r\n", "\n")
    shipped = open(os.path.join(rt.REPO, "packages", "avalon_display.yaml"), encoding="utf-8").read().replace("\r\n", "\n")
    cut = rt.cut_probe(shipped)
    a, b = hashlib.sha256(inside.encode()).hexdigest(), hashlib.sha256(cut.encode()).hexdigest()
    trimmed = len(shipped.splitlines()) - len(cut.splitlines())
    clean = "command_line" not in re.sub(r"(?m)^\s*#.*$", "", cut)
    record("package the container runs is this tree's, minus the probe block", a == b and clean,
           "container sha256 %s, shipped-minus-probe %s, %d lines cut, no command_line left: %s"
           % (a, b, trimmed, clean))


def run():
    if not check_standins():
        return
    leg = {l["id"]: l for l in SD["legs"]}
    settle()  # up() forced site/inputs this second; read the tick that carries them, not the one before

    # W1 first, while the ten-minute means are still warming (coverage is low for the first ~8 min, so
    # this window cannot run into the disagree transition; the proofs below then use that same wait).
    st, a = src()
    record("W1 state while warming", st == leg["W1"]["state"] and a.get("envoy_check") == leg["W1"]["envoy_check"],
           "state %s, envoy_check %s, guard %s, cover %s/%s"
           % (st, a.get("envoy_check"), a.get("guard"), a.get("solar_cover"), a.get("envoy_cover")))
    window("W1 warming", leg["W1"]["per_hour"])
    expect_attrs("W1", leg["W1"]["attrs"])

    coverage_proof()
    last_reported_proof()

    # W2: coverage passes, the means disagree
    say("waiting for both means to cover %.0f %% of the ten minutes" % (100 * SD["cover_min"]))
    if wait_state("disagree", timeout=900):
        window("W2 disagree", leg["W2"]["per_hour"])
        expect_attrs("W2", leg["W2"]["attrs"])

    # W3: E comes back to S. `state == ok` is the gap dipping inside the band, not the means agreeing:
    # in run 1 the crossing came at gap 577 W against a 579 W band and the pin (0 +/- 5 W) was still
    # 491 W 70 s later. The pin lands when the lagging envoy mean ages out of the ten-minute window,
    # so wait on the pin itself, then take the window.
    set_profile("sunny")
    if wait_state("ok", timeout=420) and wait_gap(leg["W3"]["attrs"]["gap_w"], timeout=900):
        window("W3 agreed", leg["W3"]["per_hour"])
        # Two rows, on purpose: wait_gap() above is the convergence bound and now records its own PASS
        # with the measured elapsed. This row is the measurement, so its label names all three attrs
        # it asserts - a band_w or share_solar failure must not read as a gap failure in the SUMMARY.
        # gap_w stays here because this is a fresh read after the 60 s window, not a duplicate.
        expect_attrs("W3", leg["W3"]["attrs"], row="W3 attrs: gap_w, band_w, share_solar")

    # W4: battery charging with a real import
    set_profile("import")
    if wait_state("ok", timeout=300):
        window("W4 import", leg["W4"]["per_hour"])
        expect_attrs("W4", leg["W4"]["attrs"])

    # W5: grid only at a negative price
    set_profile("grid_only", price=SD["price_neg"])
    if wait_state("ok", timeout=300):
        window("W5 negative price", leg["W5"]["per_hour"])
        expect_attrs("W5", leg["W5"]["attrs"])
    rt.api("POST", "services/input_number/set_value", {"entity_id": "input_number.test_price", "value": SD["price"]})

    # W5b: the same grid-only profile at the normal price - the plain garage cost case (16.0 c per hour).
    # No profile change, so the ten-minute means are untouched; only the cost line moves.
    if wait_state("ok", timeout=120):
        window("W5b plain grid cost", leg["W5b"]["per_hour"])
        expect_attrs("W5b", leg["W5b"]["attrs"])

    # W6: the miner is above the load it is metered with
    set_profile("guard")
    if wait_state("ok", timeout=300):
        st, a = src()
        record("W6 guard trips", a.get("guard") == leg["W6"]["guard"],
               "guard %s, attributed %s" % (a.get("guard"), a.get("attributed")))
        window("W6 guard", leg["W6"]["per_hour"])
        expect_attrs("W6", leg["W6"]["attrs"])

    # W7: a source reading that is not a number
    set_profile("pw_bad")
    if wait_state("powerwall_stale", timeout=120):
        window("W7 unreadable source", leg["W7"]["per_hour"])
        expect_attrs("W7", leg["W7"]["attrs"])

    restart_leg()
    hash_bar()


if __name__ == "__main__":
    try:
        up()
        run()
    finally:
        down()
    print("\nSUMMARY")
    for label, ok in results:
        print("  %-62s %s" % (label, "PASS" if ok else "FAIL"))
    bad = [l for l, ok in results if not ok]
    print("%d/%d PASS%s" % (len(results) - len(bad), len(results), "" if not bad else ", FAILED: " + ", ".join(bad)))
    sys.exit(1 if bad else 0)
