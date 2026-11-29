"""Site door for packages/avalon_display.yaml: the 5-minute hold and the held site surviving a restart.

    python -I tests/avalon-counters/site_door.py        up, run every step on the REAL clock (about 24 minutes), then remove everything

Runs the SHIPPED package byte for byte in a throwaway HA. The package reads sensor.avalon_site (the box's own address); here that
sensor is a stand-in (config/standins_site.yaml) driven from input_select.test_site, so each step is a service call and the clock
that matters is the package's own: hold_s 300 and the 10 s tick. Nothing is probed and no network is created.
Expected values live in expected.json under "site_door", written before the first run. Standard library only.
"""
import hashlib, json, os, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I implies -P: the script's folder is not on sys.path
import run_tests as rt

HERE = rt.HERE
SD = rt.EXP["site_door"]
HA, VOL, PORT = "avalon-p15-site", "avalon-p15-site-config", 18124
rt.NAME, rt.VOL, rt.PORT = HA, VOL, PORT
rt.BASE = "http://127.0.0.1:%d" % PORT
rt.CLIENT_ID = rt.BASE + "/"
rt.WORK = os.path.join(tempfile.gettempdir(), "avalon_p15_site_work")
rt.TOKFILE = os.path.join(rt.WORK, "tokens.json")

results = []
log = []


def say(msg):
    line = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    log.append(line)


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
    rt.set_inputs({"power_w": SD["power_w"], "price": SD["price"], "renewables": SD["renewables"], "heat": True,
                   "price_ok": True, "renew_ok": True})
    set_raw("unknown")
    say("up: HA created, the site stand-in reads unknown")


def down(quiet=False):
    names = rt.sh(["docker", "ps", "-a", "--format", "{{.Names}}"], check=False).split()
    gone = [n for n in (HA,) if n in names]
    rt.sh(["docker", "rm", "-f", HA], check=False)
    rt.sh(["docker", "volume", "rm", "-f", VOL], check=False)
    if not quiet:
        say("removed containers %s, volume %s" % (gone, VOL))


def set_raw(v):
    """The address the package reads (stand-in for sensor.avalon_site): garage / bedroom / unknown."""
    rt.api("POST", "services/input_select/select_option", {"entity_id": "input_select.test_site", "option": v})


def site():
    s = rt.state("sensor.avalon_display_site")
    return s["state"] if s else None


def raw_site():
    s = rt.state("sensor.avalon_site")
    return s["state"] if s else None


def sleep_until(t):
    time.sleep(max(0.0, t - time.time()))


def watch(label, secs, want, saw_raw=None):
    """Poll every 5 s for secs; the held site must equal want every time. saw_raw: the site read must show this value at least once."""
    end, seen_raw, bad = time.time() + secs, set(), []
    while time.time() < end:
        s = site()
        seen_raw.add(raw_site())
        if s != want:
            bad.append((time.strftime("%H:%M:%S"), s))
        time.sleep(5)
    ok = not bad and (saw_raw is None or saw_raw in seen_raw)
    record(label, ok, "held site stayed %s; raw values seen %s%s" % (want, sorted(map(str, seen_raw)), "" if not bad else "; WRONG at %s" % bad[:3]))


def hold_check(label, t_sw, before_want, after_want):
    sleep_until(t_sw + SD["before_s"])
    got = site()
    record(label + " at %d s still OLD" % SD["before_s"], got == before_want, "expected %s, held %s, raw %s" % (before_want, got, raw_site()))
    sleep_until(t_sw + SD["after_s"])
    got = site()
    record(label + " at %d s NEW" % SD["after_s"], got == after_want, "expected %s, held %s, raw %s" % (after_want, got, raw_site()))


def window(label, per_hour):
    exp = {k: v * SD["window_s"] / 3600.0 for k, v in per_hour.items()}
    rt.sleep_to_grid()
    before = rt.read_counters()
    time.sleep(SD["window_s"])
    after = rt.read_counters()
    say("counters over %d s, expected vs actual:" % SD["window_s"])
    rt.compare(before, after, exp, label, results)


def run():
    # S0 first boot: nothing readable, no default
    s = site()
    record("S0 first boot, address unreadable: held site", s == SD["steps"][0]["expect_site"], "expected unknown, held %s, raw %s" % (s, raw_site()))
    window("S0 counters (unknown site)", SD["steps"][0]["per_hour"])
    # S1 garage
    t_sw = time.time(); set_raw("garage"); say("S1 switch: the box reads a garage address")
    hold_check("S1 garage", t_sw, "unknown", "garage")
    window("S1 counters (garage, 800 W, $0.20: 16c per hour)", SD["steps"][1]["per_hour"])
    # S2 blip
    set_raw("unknown"); say("S2 blip: the address reads unknown for 60 s")
    watch("S2 60 s blip changes nothing", 60, "garage", saw_raw="unknown")
    set_raw("garage"); say("S2 blip over: the box reads a garage address again")
    watch("S2 after the blip", 30, "garage", saw_raw="garage")
    # S3 bedroom
    t_sw = time.time(); set_raw("bedroom"); say("S3 switch: the box reads a home address")
    hold_check("S3 bedroom", t_sw, "garage", "bedroom")
    window("S3 counters (bedroom: split 40/60, cost not known)", SD["steps"][3]["per_hour"])
    # S4 restart with bedroom held
    rt.restart()
    s = site()
    record("S4 held site survives a HA restart", s == SD["steps"][4]["expect_site_after_restart"], "expected bedroom, held %s, raw %s" % (s, raw_site()))
    # S5 a foreign readable address reads unknown, and the 5-minute hold still protects the held site
    set_raw("unknown"); say("S5: a foreign address (unknown) for 60 s")
    watch("S5 foreign address reads unknown raw, held holds", 60, "bedroom", saw_raw="unknown")
    set_raw("bedroom")
    watch("S5 back to the home address", 20, "bedroom", saw_raw="bedroom")
    # S6 silence
    t_sw = time.time(); set_raw("unknown"); say("S6 switch: the address reads unknown and stays there")
    hold_check("S6 unknown", t_sw, "bedroom", "unknown")
    window("S6 counters (unknown: not attributed, cost not known)", SD["steps"][6]["per_hour"])
    # hash bar
    inside = rt.sh(["docker", "exec", HA, "cat", "/config/packages/avalon_display.yaml"]).replace("\r\n", "\n").encode()
    shipped = open(os.path.join(rt.REPO, "packages", "avalon_display.yaml"), "rb").read().replace(b"\r\n", b"\n")
    record("package in the container is the shipped file", hashlib.sha256(inside).hexdigest() == hashlib.sha256(shipped).hexdigest(),
           hashlib.sha256(shipped).hexdigest())


if __name__ == "__main__":
    code = 1
    try:
        up()
        run()
    finally:
        down()
    print("\nSUMMARY")
    for label, ok in results:
        print("  %-60s %s" % (label, "PASS" if ok else "FAIL"))
    bad = [l for l, ok in results if not ok]
    print("%d/%d PASS%s" % (len(results) - len(bad), len(results), "" if not bad else ", FAILED: " + ", ".join(bad)))
    sys.exit(1 if bad else 0)
