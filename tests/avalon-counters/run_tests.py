"""Known-answer tests for packages/avalon_display.yaml on a throwaway Home Assistant (Docker, pinned 2026.11.3).

    python -I tests/avalon-counters/run_tests.py up        build config, start container, onboard, set base inputs
    python -I tests/avalon-counters/run_tests.py tests     run the ten tests (+ card-id check and float_door.py), print expected vs actual
    python -I tests/avalon-counters/run_tests.py stats     hourly statistics rows through the card's websocket call
    python -I tests/avalon-counters/run_tests.py down      docker rm the container and its volume

Do not run `tests` beside source_door.py: float_door.py uses and removes the same container (avalon-p16-src).
Standard library only. Expected values live in expected.json, written before the first run.
The test token is minted by HA's own onboarding call, kept in memory and in a file under %TEMP%, never in the repo.
Time: counters tick every 10 s on the wall clock. Inputs are changed 3 s after a tick so a 60 s window is exactly six ticks.
"""
import json, os, re, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
NAME, VOL, PORT = "avalon-p2-ha", "avalon-p2-config", 18127
IMAGE = "ghcr.io/home-assistant/home-assistant:2026.11.3"
BASE = "http://127.0.0.1:%d" % PORT
CLIENT_ID = BASE + "/"
WORK = os.path.join(tempfile.gettempdir(), "avalon_p2_work")
TOKFILE = os.path.join(WORK, "tokens.json")
EXP = json.load(open(os.path.join(HERE, "expected.json"), encoding="utf-8"))
TICK, WIN = EXP["tick_s"], EXP["window_s"]
COUNTERS = ["kwh", "hours", "heat_kwh", "solar_kwh", "battery_kwh", "grid_ren_kwh", "grid_other_kwh",
            "grid_unsplit_kwh", "unattributed_kwh", "cost_cents", "cost_unknown_kwh"]
PFX = "sensor.avalon_display_"
STANDINS = ["sensor.avalon_power_draw", "sensor.amber_haberfield_general_price", "sensor.amber_haberfield_renewables", "binary_sensor.heating_conditions_met"]


def sh(args, check=True, input=None):
    r = subprocess.run(args, capture_output=True, text=True, input=input)
    if check and r.returncode != 0:
        raise RuntimeError("%s -> %s\n%s" % (args[:3], r.returncode, r.stderr.strip()))
    return r.stdout


def sh_rc(args, input=None):
    """Run a command and keep the return code: (rc, stdout, stderr), never raising.

    Only for questions whose answer must distinguish "the answer was empty" from "nothing
    answered". A re-list read through sh(check=False) returns '' for both an empty list and a
    dead engine, so any check built on stdout alone passes when docker is not there to testify.
    """
    r = subprocess.run(args, capture_output=True, text=True, input=input)
    return r.returncode, r.stdout, r.stderr


# ------------------------------------------------------------------ config + container
def build_config(sources=False):
    """The shipped package goes in byte for byte. A stand-in sensor.avalon_site (the box's own address, which the real
    one derives from the network and the package here only reads) lets the harness force the site.
    sources=True (source_door.py) adds stand-ins for the four Powerwall sensors and the Envoy: the window tests run
    without them on purpose, so their garage cases prove the not-attributed path deterministically."""
    d = os.path.join(WORK, "config")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "packages"))
    lines = []
    rec = os.path.join(REPO, "docs", "avalon_display_recorder_lines.yaml")
    if os.path.exists(rec):
        for ln in open(rec, encoding="utf-8"):
            m = re.match(r"\s*-\s+(\S+)", ln)
            if m:
                lines.append(m.group(1))
    lines += STANDINS
    cfg = open(os.path.join(HERE, "config", "configuration.yaml"), encoding="utf-8").read()
    cfg = cfg.replace("#RECORDER_ENTITIES#", "\n".join("      - " + e for e in lines))
    open(os.path.join(d, "configuration.yaml"), "w", encoding="utf-8", newline="\n").write(cfg)
    shutil.copy(os.path.join(HERE, "config", "standins.yaml"), os.path.join(d, "packages", "standins.yaml"))
    shutil.copy(os.path.join(HERE, "config", "standins_site.yaml"), os.path.join(d, "packages", "standins_site.yaml"))
    if sources:
        shutil.copy(os.path.join(HERE, "config", "standins_sources.yaml"), os.path.join(d, "packages", "standins_sources.yaml"))
    pkg = os.path.join(REPO, "packages", "avalon_display.yaml")
    if os.path.exists(pkg):
        src = open(pkg, "rb").read().decode()
        bare = re.sub(r"(?m)^\s*#.*$", "", src)
        # The one command the package may run is the 5-minute row notify (C3). Anything else under command_line,
        # a sensor above all, would mean the site is probed, not read.
        blocks = re.findall(r"(?ms)^command_line:\n(.*?)(?=^\S|\Z)", bare.replace("\r\n", "\n"))
        assert len(blocks) <= 1 and bare.count("command_line") == len(blocks), "command_line outside the one top-level block"
        for blk in blocks:
            assert re.findall(r"(?m)^  - (\w+):", blk) == ["notify"] and "name: avalon_5min" in blk, "the package must not run a command: the site is read, not probed"
        assert "sensor.avalon_site'" in bare, "the held-site template does not read sensor.avalon_site"
        for eid in ("avalon_pw_solar_10m_mean", "avalon_envoy_solar_10m_mean"):
            assert eid in bare, "the package lost the statistics sensor %s" % eid
        shutil.copy(pkg, os.path.join(d, "packages", "avalon_display.yaml"))
    for f in ("customize.yaml",):
        open(os.path.join(d, f), "w").close()
    return d


def raw(method, path, body=None, token=None, form=False):
    data, hdr = None, {}
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            hdr["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            hdr["Content-Type"] = "application/json"
    if token:
        hdr["Authorization"] = "Bearer " + token
    rq = urllib.request.Request(BASE + path, data=data, headers=hdr, method=method)
    with urllib.request.urlopen(rq, timeout=15) as r:
        t = r.read().decode()
        return json.loads(t) if t else None


def wait_api(seconds=240):
    end = time.time() + seconds
    while time.time() < end:
        try:
            urllib.request.urlopen(BASE + "/api/onboarding", timeout=3).read()
            return True
        except Exception:
            time.sleep(2)
    raise RuntimeError("HA did not answer within %ds" % seconds)


def onboard():
    wait_api()
    r = raw("POST", "/api/onboarding/users", {"client_id": CLIENT_ID, "name": "t", "username": "tester",
                                              "password": "x" + os.urandom(6).hex(), "language": "en"})
    t = raw("POST", "/auth/token", {"grant_type": "authorization_code", "code": r["auth_code"], "client_id": CLIENT_ID}, form=True)
    os.makedirs(WORK, exist_ok=True)
    json.dump({"access": t["access_token"], "refresh": t["refresh_token"], "at": time.time()}, open(TOKFILE, "w"))


_tok = {}


def token():
    if not _tok:
        _tok.update(json.load(open(TOKFILE)))
    if time.time() - _tok["at"] > 1200:
        t = raw("POST", "/auth/token", {"grant_type": "refresh_token", "refresh_token": _tok["refresh"], "client_id": CLIENT_ID}, form=True)
        _tok.update({"access": t["access_token"], "at": time.time()})
        json.dump(_tok, open(TOKFILE, "w"))
    return _tok["access"]


def api(method, path, body=None):
    return raw(method, "/api/" + path, body, token=token())


def state(eid):
    try:
        return api("GET", "states/" + eid)
    except urllib.error.HTTPError:
        return None


def guard_port():
    """Abort if anything already answers on 127.0.0.1:PORT (28/11: an ssh tunnel to the live box sat on 18123 and the suite polled it)."""
    import socket
    s = socket.socket()
    s.settimeout(2)
    try:
        s.connect(("127.0.0.1", PORT))
    except OSError:
        return
    finally:
        s.close()
    raise SystemExit("port %d in use by a non-test process" % PORT)


def up():
    sh(["docker", "rm", "-f", NAME], check=False)
    sh(["docker", "volume", "rm", "-f", VOL], check=False)
    guard_port()
    d = build_config()
    sh(["docker", "volume", "create", VOL])
    sh(["docker", "create", "--name", NAME, "--memory", "1g", "-v", VOL + ":/config", "-p", "127.0.0.1:%d:8123" % PORT,
        "-e", "TZ=Australia/Sydney", IMAGE])
    sh(["docker", "cp", d + os.sep + ".", NAME + ":/config"])
    sh(["docker", "start", NAME])
    onboard()
    wait_ready()
    set_inputs(dict(EXP["base_inputs"]))
    print("up: %s at %s" % (NAME, IMAGE))


def wait_ready(seconds=240):
    end = time.time() + seconds
    while time.time() < end:
        try:
            s = state("input_number.test_power_w")
            if s and s["state"] not in ("unavailable", "unknown"):
                if all(v is not None for v in read_counters().values()):    # counters show "unknown" until their first tick
                    return
        except Exception:
            pass
        time.sleep(3)
    raise RuntimeError("stand-ins did not come up (config error?)\n" + sh(["docker", "logs", "--tail", "40", NAME], check=False))


def down():
    sh(["docker", "rm", "-f", NAME], check=False)
    sh(["docker", "volume", "rm", "-f", VOL], check=False)
    print("removed container %s and volume %s" % (NAME, VOL))


def restart():
    sh(["docker", "restart", NAME])
    wait_api()
    wait_ready()


# ------------------------------------------------------------------ inputs and counters
def set_inputs(s):
    m = {"power_w": ("input_number", "test_power_w"), "price": ("input_number", "test_price"), "renewables": ("input_number", "test_renew")}
    for k, v in s.items():
        if k in m:
            api("POST", "services/input_number/set_value", {"entity_id": "%s.%s" % m[k], "value": v})
        elif k in ("heat", "price_ok", "renew_ok"):
            eid = {"heat": "input_boolean.test_heat", "price_ok": "input_boolean.test_price_ok", "renew_ok": "input_boolean.test_renew_ok"}[k]
            api("POST", "services/input_boolean/turn_%s" % ("on" if v else "off"), {"entity_id": eid})
        elif k == "site":
            # sensor.avalon_site is stood in by input_select.test_site. The HELD site is forced to the same value, so a window test
            # starts from a settled site. site_door.py proves the 5-minute hold itself, on the real clock.
            api("POST", "services/input_select/select_option", {"entity_id": "input_select.test_site", "option": v})
            api("POST", "states/sensor.avalon_display_site", {"state": v, "attributes": {"pending": v, "pending_since": 0, "icon": "mdi:map-marker",
                                                                                         "friendly_name": "Avalon Display Site"}})


ACC = PFX + "acc_"      # the 10 s accumulators: the window tests read these, the card's counters are 5-minute copies of them


def read_counters(prefix=ACC):
    out = {}
    for c in COUNTERS:
        s = state(prefix + c)
        out[c] = float(s["state"]) if s and s["state"] not in ("unknown", "unavailable") else None
    return out


def sleep_to_grid(offset=3.0):
    """Sleep to the tick boundary at `now`, plus the margin.

    This is the WRITE alignment: a value written just past a render is picked up by the next one
    on its own, and run_window_test's later call lands exactly one window after the write, so a
    60 s window stays 60 s. It is NOT safe before a READ (see sleep_past).
    """
    now = time.time()
    t = (now // TICK) * TICK + offset
    if t < now + 0.5:
        t += TICK
    time.sleep(max(0, t - now))
    return t


def sleep_past(offset=3.0):
    """Sleep past the FIRST tick boundary strictly after now, plus the margin. Use before a READ.

    sleep_to_grid targets the boundary that has already rendered when now is 0.5-2.5 s past it:
    up() forced site=garage at 15:18:20.5, it returned 15:18:23, and W1 read the tick rendered at
    :20, before the write (run 3, 27/11: not_garage 2 s after up). Any tick at or before `now`
    cannot carry a write made at `now`, so a read that must see the write waits for the next one.
    """
    now = time.time()
    t = ((now // TICK) + 1) * TICK + offset
    time.sleep(max(0, t - now))
    return t


def tol(exp):
    return EXP["tolerance"]["abs"] + EXP["tolerance"]["rel"] * abs(exp)


def compare(before, after, expected, label, results):
    ok_all = True
    for c in COUNTERS:
        exp = expected.get(c, 0.0)
        if before[c] is None or after[c] is None:
            act, ok = None, False
        else:
            act = after[c] - before[c]
            ok = abs(act - exp) <= tol(exp)
        ok_all &= ok
        print("   %-18s expected %+.6f  actual %s  %s" % (c, exp, "missing" if act is None else "%+.6f" % act, "ok" if ok else "FAIL"))
    results.append((label, ok_all))
    return ok_all


def scaled(phases):
    exp = {}
    for p in phases:
        for k, v in p["per_hour"].items():
            exp[k] = exp.get(k, 0.0) + v * WIN / 3600.0
    return exp


def idle():
    set_inputs(dict(EXP["base_inputs"]))


def run_window_test(t, results):
    idle()
    time.sleep(2)
    before = read_counters()
    for i, p in enumerate(t["phases"]):
        sleep_to_grid()
        set_inputs(p["set"])
        time.sleep(WIN - 2.0)           # lands 1 s before the next aligned slot, so the next sleep_to_grid is exactly one window on
    sleep_to_grid()
    set_inputs({"power_w": 0})
    time.sleep(TICK + 4)
    after = read_counters()
    # phases are each one window long; the aligned waits above make each exactly WIN seconds
    return before, after, scaled(t["phases"])


def check_after_restart(t, results):
    if "after_restart" not in t:
        return
    restart()
    ok = True
    for eid, want in t["after_restart"].items():
        got = state(eid)["state"]
        good = got == want
        ok &= good
        print("   after restart %-34s expected %-8s actual %-8s %s" % (eid, want, got, "ok" if good else "FAIL"))
    results.append(("%d after restart" % t["id"], ok))


def run_restart_test(t, results):
    idle()
    time.sleep(2)
    before = read_counters()
    sleep_to_grid()
    t_start = time.time()
    set_inputs(t["set"])
    time.sleep(t["pre_seconds"])
    pre = read_counters()
    t_restart = time.time()
    restart()
    first = read_counters()
    t_first = time.time()
    time.sleep(WIN)
    sleep_to_grid()
    t_stop = time.time()
    set_inputs({"power_w": 0})
    time.sleep(TICK + 4)
    after = read_counters()
    slack = t["tick_slack_s"]
    ok = True
    rate = {c: t["per_hour"].get(c, 0.0) / 3600.0 for c in COUNTERS}
    print("   restart took %.0f s (down + up, API ready); pre-restart window %d s" % (t_first - t_restart, t["pre_seconds"]))
    for c in COUNTERS:
        if None in (before[c], pre[c], first[c], after[c]):
            print("   %-18s missing value" % c); ok = False; continue
        pre_d = pre[c] - before[c]
        reset_ok = first[c] >= pre[c] - 1e-9                                           # no reset
        upper_first = pre[c] + rate[c] * (t_first - t_restart) + tol(0)                 # cannot add more than the time that passed
        nodouble_ok = first[c] <= upper_first
        post_d = after[c] - first[c]
        lo = rate[c] * max(0.0, (t_stop - t_first) - slack) - tol(rate[c] * 60)
        hi = rate[c] * ((t_stop - t_first) + slack) + tol(rate[c] * 60)
        post_ok = lo <= post_d <= hi
        exp_pre = rate[c] * (TICK * round((t_start - t_start) + t["pre_seconds"] / TICK))
        pre_ok = abs(pre_d - exp_pre) <= tol(exp_pre) + rate[c] * TICK
        good = reset_ok and nodouble_ok and post_ok and pre_ok
        ok &= good
        print("   %-18s pre %+.6f (want %+.6f) | right after restart %.6f (floor %.6f, ceiling %.6f) | after-restart growth %+.6f (want %.6f to %.6f)  %s"
              % (c, pre_d, exp_pre, first[c], pre[c], upper_first, post_d, lo, hi, "ok" if good else "FAIL"))
    results.append(("7 restart mid-run", ok))


def card_ids(results):
    js = open(os.path.join(REPO, "www", "avalon-card", "avalon-card.js"), encoding="utf-8").read()
    m = re.search(r"var COUNTERS = \[(.*?)\];", js, re.S)
    ids = re.findall(r"'([a-z_]+)'", m.group(1))
    pm = re.search(r"entity_prefix: '([^']+)'", js)
    prefix = pm.group(1)
    ok = True
    print("card file counters (read from www/avalon-card/avalon-card.js): %s, prefix %s" % (ids, prefix))
    for n in ids:
        s = state(prefix + n)
        good = s is not None and s["state"] not in ("unavailable",)
        ok &= good
        print("   %-40s %s" % (prefix + n, "exists" if good else "MISSING"))
    live = sorted(e["entity_id"] for e in api("GET", "states") if e["entity_id"].startswith(prefix)
                  and not e["entity_id"].startswith(ACC) and not e["entity_id"].endswith(("_site", "_site_raw", "_source_state")))
    same = live == sorted(prefix + n for n in ids)
    print("   package makes exactly the card's list: %s (%d live ids)" % ("yes" if same else "NO: " + str(live), len(live)))
    results.append(("card ids", ok and same))


def float_door(results):
    """float_door.py runs as its own process: importing source_door repoints this module's container, port and
    token file, which would strand the container the window tests (and `stats`) are using."""
    print("\nFLOAT DOOR (float_door.py, its own container, about 4 minutes)", flush=True)
    rc = subprocess.run([sys.executable, "-I", os.path.join(HERE, "float_door.py")]).returncode
    results.append(("float door", rc == 0))


def tests():
    results = []
    card_ids(results)
    only = os.environ.get("ONLY")
    for t in EXP["tests"]:
        if only and str(t["id"]) not in only.split(","):
            continue
        print("\nTEST %d: %s" % (t["id"], t["name"]))
        if t.get("kind") == "restart_mid_run":
            run_restart_test(t, results)
        else:
            before, after, exp = run_window_test(t, results)
            compare(before, after, exp, "%d" % t["id"], results)
            check_after_restart(t, results)
    if not only or "float" in only.split(","):
        float_door(results)
    print("\nSUMMARY")
    for label, ok in results:
        print("  %-22s %s" % (label, "PASS" if ok else "FAIL"))
    bad = [l for l, ok in results if not ok]
    print("%d/%d PASS%s" % (len(results) - len(bad), len(results), "" if not bad else ", FAILED: " + ", ".join(bad)))
    return 1 if bad else 0


def stats():
    ids = [PFX + c for c in COUNTERS] + STANDINS[1:3] + ["sensor.avalon_power_draw"]
    end = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 3600))
    start = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 4 * 3600))
    sh(["docker", "cp", os.path.join(HERE, "ws_stats.py"), NAME + ":/tmp/ws_stats.py"])
    for types in (["change"], ["mean"]):
        out = sh(["docker", "exec", "-i", NAME, "python3", "/tmp/ws_stats.py"],
                 input=json.dumps({"token": token(), "ids": ids, "start": start, "end": end, "types": types}))
        res = json.loads(out)
        print("types %s (the card's websocket call, period hour):" % types)
        for i in ids:
            rows = res.get(i, [])
            print("   %-42s %d hourly rows %s" % (i, len(rows), json.dumps([{k: r[k] for k in r if k in ("start", types[0])} for r in rows])[:260]))
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tests"
    sys.exit({"up": lambda: up() or 0, "tests": tests, "stats": stats, "down": lambda: down() or 0}[cmd]())
