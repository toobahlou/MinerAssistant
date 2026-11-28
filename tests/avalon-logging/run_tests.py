"""Known-answer tests for the P12 logging change (configuration.yaml recorder block + packages/avalon_logging.yaml)
on a throwaway Home Assistant (Docker, pinned 2026.11.3). Reuses the P2 harness pattern.

    python -I tests/avalon-logging/run_tests.py up      copy the branch's real config + packages into a container, onboard
    python -I tests/avalon-logging/run_tests.py tests   run the seven tests, print PASS/FAIL, exit 1 on any FAIL
    python -I tests/avalon-logging/run_tests.py down    docker rm the container and its volume

Standard library only. The forecast sensors are fed by POST /api/states (same ids, same attribute shape as the
amberelectric integration's `forecasts` list). The token comes from HA's own onboarding, held in a file under
%TEMP%, never in the repo.
"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
NAME, VOL, PORT = "avalon-p12-ha", "avalon-p12-config", 18124
IMAGE = "ghcr.io/home-assistant/home-assistant:2026.11.3"
BASE = "http://127.0.0.1:%d" % PORT
CLIENT_ID = BASE + "/"
WORK = os.path.join(tempfile.gettempdir(), "avalon_p12_work")
TOKFILE = os.path.join(WORK, "tokens.json")
BASE_SHA = "b862707"
# Test 5 pins the scope of the P12 change itself ("P12: log the readings the decision back-test needs"),
# so it diffs to that commit, not to HEAD, which carries every later round.
SCOPE_SHA = "4b2813ea6eb679cdfb9a52e431a08f5bc4dbc9b2"
BUY, FIT, LOG = "sensor.amber_haberfield_general_forecast", "sensor.amber_haberfield_feed_in_forecast", "sensor.avalon_log_forecast"


def sh(args, check=True, input=None):
    r = subprocess.run(args, capture_output=True, text=True, input=input)
    if check and r.returncode != 0:
        raise RuntimeError("%s -> %s\n%s" % (args[:3], r.returncode, r.stderr.strip()))
    return r.stdout


def build_config():
    d = os.path.join(WORK, "config")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "packages"))
    shutil.copy(os.path.join(REPO, "configuration.yaml"), d)
    for f in os.listdir(os.path.join(REPO, "packages")):
        if f.endswith(".yaml"):
            shutil.copy(os.path.join(REPO, "packages", f), os.path.join(d, "packages", f))
    for f in ("customize.yaml", "automations.yaml"):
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
            return
        except Exception:
            time.sleep(2)
    raise RuntimeError("HA did not answer within %ds\n%s" % (seconds, sh(["docker", "logs", "--tail", "40", NAME], check=False)))


def onboard():
    wait_api()
    r = raw("POST", "/api/onboarding/users", {"client_id": CLIENT_ID, "name": "t", "username": "tester",
                                              "password": "x" + os.urandom(6).hex(), "language": "en"})
    t = raw("POST", "/auth/token", {"grant_type": "authorization_code", "code": r["auth_code"], "client_id": CLIENT_ID}, form=True)
    os.makedirs(WORK, exist_ok=True)
    json.dump({"access": t["access_token"], "at": time.time()}, open(TOKFILE, "w"))


def api(method, path, body=None):
    tok = json.load(open(TOKFILE))["access"]
    return raw(method, "/api/" + path, body, token=tok)


def up():
    sh(["docker", "rm", "-f", NAME], check=False)
    sh(["docker", "volume", "rm", "-f", VOL], check=False)
    d = build_config()
    sh(["docker", "volume", "create", VOL])
    sh(["docker", "create", "--name", NAME, "--memory", "1g", "-v", VOL + ":/config", "-p", "%d:8123" % PORT,
        "-e", "TZ=Australia/Sydney", IMAGE])
    sh(["docker", "cp", d + os.sep + ".", NAME + ":/config"])
    sh(["docker", "start", NAME])
    onboard()
    time.sleep(20)
    print("up: %s at %s" % (NAME, IMAGE))


def down():
    sh(["docker", "rm", "-f", NAME], check=False)
    sh(["docker", "volume", "rm", "-f", VOL], check=False)
    print("removed container %s and volume %s" % (NAME, VOL))


def interval(i, per_kwh):
    return {"duration": 30, "date": "2026-11-26", "nem_date": "2026-11-26T13:00:00+10:00", "per_kwh": per_kwh,
            "spot_per_kwh": per_kwh, "start_time": "2026-11-26T13:%02d:00+11:00" % (i % 60),
            "end_time": "2026-11-26T13:%02d:00+11:00" % ((i + 1) % 60), "renewables": 40,
            "spike_status": "none", "descriptor": "neutral"}


def post_forecasts(buy, fit):
    api("POST", "states/" + BUY, {"state": "0.21", "attributes": {"forecasts": buy, "channel_type": "general"}})
    api("POST", "states/" + FIT, {"state": "0.05", "attributes": {"forecasts": fit, "channel_type": "feedIn"}})


def get_log():
    for _ in range(15):
        try:
            return api("GET", "states/" + LOG)
        except urllib.error.HTTPError:
            time.sleep(1)


def db_rows(eid):
    q = ("import sqlite3,json;c=sqlite3.connect('file:/config/home-assistant_v2.db?mode=ro',uri=True);"
         "r=c.execute(\"select s.state,a.shared_attrs from states s join states_meta m on s.metadata_id=m.metadata_id "
         "join state_attributes a on s.attributes_id=a.attributes_id where m.entity_id=? order by s.state_id desc\",(%r,)).fetchall();"
         "print(json.dumps(r))" % eid)
    return json.loads(sh(["docker", "exec", NAME, "python3", "-c", q]))


RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(ok)
    print("%s  %s  %s" % ("PASS" if ok else "FAIL", name, detail))


def git(*a):
    return sh(["git", "-C", REPO] + list(a))


def tests():
    # 1. check_config on the branch tree
    r = subprocess.run(["docker", "exec", NAME, "python", "-m", "homeassistant", "--script", "check_config", "-c", "/config"],
                       capture_output=True, text=True)
    out = r.stdout + r.stderr
    check("1 check_config passes", r.returncode == 0 and "Failed config" not in out, "rc=%d" % r.returncode)
    # 2. compact sensor, 48 + 48 intervals
    buy = [interval(i, round(0.20 + i * 0.0013, 4)) for i in range(48)]
    fit = [interval(i, round(0.04 + i * 0.0007, 4)) for i in range(48)]
    post_forecasts(buy, fit)
    time.sleep(4)
    s = get_log()
    a = s["attributes"]
    size = len(json.dumps(a, separators=(",", ":")))
    check("2 state is 48", s["state"] == "48", "state=%s" % s["state"])
    check("2 buy_c and fit_c length 48", len(a.get("buy_c", [])) == 48 and len(a.get("fit_c", [])) == 48,
          "%d / %d" % (len(a.get("buy_c", [])), len(a.get("fit_c", []))))
    check("2 buy_c[0] and fit_c[47] equal fixture x100",
          a["buy_c"][0] == round(buy[0]["per_kwh"] * 100, 2) and a["fit_c"][47] == round(fit[47]["per_kwh"] * 100, 2),
          "buy_c[0]=%s fit_c[47]=%s" % (a["buy_c"][0], a["fit_c"][47]))
    check("2 start and step_min", a.get("start") == buy[0]["start_time"] and a.get("step_min") == 30,
          "%s %s" % (a.get("start"), a.get("step_min")))
    check("2 attribute JSON under 2000 bytes", size < 2000, "%d bytes" % size)
    # 2b. one interval with no per_kwh, one with a non-number: slot is null, length kept, others unchanged
    gap = [dict(x) for x in buy]
    del gap[5]["per_kwh"]
    gap[6]["per_kwh"] = "n/a"
    post_forecasts(gap, fit)
    time.sleep(4)
    a2 = get_log()["attributes"]
    ok = (len(a2["buy_c"]) == 48 and a2["buy_c"][5] is None and a2["buy_c"][6] is None
          and a2["buy_c"][4] == round(buy[4]["per_kwh"] * 100, 2) and a2["buy_c"][7] == round(buy[7]["per_kwh"] * 100, 2))
    check("2b missing/non-number per_kwh is null, length kept", ok, "len=%d [4..7]=%s" % (len(a2["buy_c"]), a2["buy_c"][4:8]))
    post_forecasts(buy, fit)
    time.sleep(4)
    # 4. recorder row (before test 3 so the 48-row exists)
    time.sleep(8)
    rows = db_rows(LOG)
    got = [x for x in rows if x[0] == "48" and '"buy_c"' in x[1]]
    check("4 recorder keeps a row with attributes", bool(got), "%d rows, %d with state 48 + buy_c" % (len(rows), len(got)))
    # 3. unavailable forecast
    mark = len((sh(["docker", "logs", NAME], check=False)).splitlines())
    api("POST", "states/" + BUY, {"state": "unavailable", "attributes": {}})
    api("POST", "states/" + FIT, {"state": "unavailable", "attributes": {}})
    time.sleep(4)
    s = get_log()
    a = s["attributes"]
    lg = subprocess.run(["docker", "logs", NAME], capture_output=True, text=True)
    new = (lg.stdout + lg.stderr).splitlines()
    bad = [l for l in new if "avalon_log_forecast" in l.lower() or "avalon log forecast" in l.lower()]
    check("3 state 0, both lists empty", s["state"] == "0" and a.get("buy_c") == [] and a.get("fit_c") == [],
          "state=%s buy_c=%s fit_c=%s" % (s["state"], a.get("buy_c"), a.get("fit_c")))
    check("3 no template error in the log", not bad, "%d lines (mark %d)" % (len(bad), mark))
    # 5. diff scope
    names = sorted(git("diff", "--name-only", BASE_SHA, SCOPE_SHA).split())
    check("5 diff is the two files plus tests only",
          [n for n in names if not n.startswith("tests/avalon-logging/")] == ["configuration.yaml", "packages/avalon_logging.yaml"], str(names))
    dl = git("diff", BASE_SHA, SCOPE_SHA, "--", "configuration.yaml").splitlines()
    added = [l for l in dl if l.startswith("+") and not l.startswith("+++")]
    removed = [l for l in dl if l.startswith("-") and not l.startswith("---")]
    nc = [l for l in added if not l[1:].strip().startswith("#")]
    check("5 configuration.yaml: 34 added non-comment lines, 0 removed", len(nc) == 34 and not removed,
          "added %d (non-comment %d), removed %d" % (len(added), len(nc), len(removed)))
    # 6. tests ride the commit
    tracked = git("ls-tree", "-r", "--name-only", "HEAD", "tests/avalon-logging").split()
    check("6 test files tracked at HEAD", "tests/avalon-logging/run_tests.py" in tracked, str(tracked))
    print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    return all(RESULTS)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "up":
        up()
    elif cmd == "tests":
        sys.exit(0 if tests() else 1)
    elif cmd == "down":
        down()
    else:
        print(__doc__)
