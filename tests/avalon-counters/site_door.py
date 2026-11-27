"""Site door for packages/avalon_display.yaml: the cgminer probe, the 5-minute hold, the held site surviving a restart.

    python -I tests/avalon-counters/site_door.py        up, run every step on the REAL clock (about 27 minutes), then remove everything

Runs the SHIPPED package byte for byte (run_tests.py cuts the probe out for its window tests; this does not). The probe really
runs inside the throwaway HA, against stand-in cgminer servers on two Docker networks that use the real subnets:
    avalon-p15-n1   192.168.1.0/24    stand-in avalon-p15-sa at 192.168.1.130:4028   (garage)
    avalon-p15-n22  192.168.22.0/24   stand-in avalon-p15-sb at 192.168.22.115:4028  (bedroom)
The networks are private to Docker; the host and the real LAN are not touched. The stand-ins reply to anything with a cgminer
version line and log every word they receive, so the door can prove the probe only ever sent `version`.
Expected values live in expected.json under "site_door", written before the first run. Standard library only.
"""
import hashlib, json, os, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I implies -P: the script's folder is not on sys.path
import run_tests as rt

HERE = rt.HERE
SD = rt.EXP["site_door"]
HA, VOL, PORT = "avalon-p15-site", "avalon-p15-site-config", 18124
SA, SB = "avalon-p15-sa", "avalon-p15-sb"
N1, N22 = "avalon-p15-n1", "avalon-p15-n22"
rt.NAME, rt.VOL, rt.PORT = HA, VOL, PORT
rt.BASE = "http://127.0.0.1:%d" % PORT
rt.CLIENT_ID = rt.BASE + "/"
rt.WORK = os.path.join(tempfile.gettempdir(), "avalon_p15_site_work")
rt.TOKFILE = os.path.join(rt.WORK, "tokens.json")

SERVER = (
    "import socket,sys\n"
    "s=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);s.bind(('0.0.0.0',4028));s.listen(5)\n"
    "while True:\n"
    "    c,_=s.accept();c.settimeout(3)\n"
    "    try: d=c.recv(256)\n"
    "    except Exception: d=b''\n"
    "    print('RX',repr(d),flush=True)\n"
    "    c.sendall(b'STATUS=S,When=1,Code=22,Msg=CGMiner versions,Description=standin|VERSION,CGMiner=standin|\\x00')\n"
    "    c.close()\n"
)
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
    rt.sh(["docker", "network", "create", "--subnet", "192.168.1.0/24", N1])
    rt.sh(["docker", "network", "create", "--subnet", "192.168.22.0/24", N22])
    for name, net, ip in ((SA, N1, "192.168.1.130"), (SB, N22, "192.168.22.115")):
        rt.sh(["docker", "create", "--name", name, "--memory", "64m", "--network", net, "--ip", ip,
               "--entrypoint", "python3", rt.IMAGE, "-c", SERVER])
    d = rt.build_config(probe_live=True)
    rt.sh(["docker", "volume", "create", VOL])
    rt.sh(["docker", "create", "--name", HA, "--memory", "1g", "-v", VOL + ":/config", "-p", "%d:8123" % PORT,
           "-e", "TZ=Australia/Sydney", rt.IMAGE])
    rt.sh(["docker", "network", "connect", "--ip", "192.168.1.50", N1, HA])
    rt.sh(["docker", "network", "connect", "--ip", "192.168.22.50", N22, HA])
    rt.sh(["docker", "cp", d + os.sep + ".", HA + ":/config"])
    rt.sh(["docker", "start", HA])
    rt.onboard()
    rt.wait_ready()
    rt.set_inputs({"power_w": SD["power_w"], "price": SD["price"], "renewables": SD["renewables"], "heat": True,
                   "price_ok": True, "renew_ok": True})
    say("up: HA + stand-ins created, nothing answering on 4028 yet")


def down(quiet=False):
    names = rt.sh(["docker", "ps", "-a", "--format", "{{.Names}}"], check=False).split()
    gone = [n for n in (HA, SA, SB) if n in names]
    for n in (HA, SA, SB):
        rt.sh(["docker", "rm", "-f", n], check=False)
    rt.sh(["docker", "volume", "rm", "-f", VOL], check=False)
    nets = rt.sh(["docker", "network", "ls", "--format", "{{.Name}}"], check=False).split()
    gone_n = [n for n in (N1, N22) if n in nets]
    for n in (N1, N22):
        rt.sh(["docker", "network", "rm", n], check=False)
    if not quiet:
        say("removed containers %s, volume %s, networks %s" % (gone, VOL, gone_n))


def site():
    s = rt.state("sensor.avalon_display_site")
    return s["state"] if s else None


def raw_site():
    s = rt.state("sensor.avalon_display_site_raw")
    return s["state"] if s else None


def sleep_until(t):
    time.sleep(max(0.0, t - time.time()))


def watch(label, secs, want, saw_raw=None):
    """Poll every 5 s for secs; the held site must equal want every time. saw_raw: the raw probe must show this value at least once."""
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
    # S0 first boot: no default, no stand-in answering
    s = site()
    record("S0 first boot, nothing answering: held site", s == SD["steps"][0]["expect_site"], "expected unknown, held %s, raw %s" % (s, raw_site()))
    window("S0 counters (unknown site)", SD["steps"][0]["per_hour"])
    # S1 garage
    t_sw = time.time(); rt.sh(["docker", "start", SA]); say("S1 switch: started stand-in %s at 192.168.1.130" % SA)
    hold_check("S1 garage", t_sw, "unknown", "garage")
    window("S1 counters (garage, 800 W, $0.20: 16c per hour)", SD["steps"][1]["per_hour"])
    # S2 blip
    rt.sh(["docker", "stop", "-t", "1", SA]); say("S2 blip: stand-in %s stopped for 60 s" % SA)
    watch("S2 60 s blip changes nothing", 60, "garage", saw_raw="unknown")
    rt.sh(["docker", "start", SA]); say("S2 blip over: stand-in %s answering again" % SA)
    watch("S2 after the blip", 30, "garage", saw_raw="garage")
    # S3 bedroom
    t_sw = time.time(); rt.sh(["docker", "start", SB]); rt.sh(["docker", "stop", "-t", "1", SA])
    say("S3 switch: started %s at 192.168.22.115, stopped %s" % (SB, SA))
    hold_check("S3 bedroom", t_sw, "garage", "bedroom")
    window("S3 counters (bedroom: split 40/60, cost not known)", SD["steps"][3]["per_hour"])
    # S4 restart with bedroom held
    rt.restart()
    s = site()
    record("S4 held site survives a HA restart", s == SD["steps"][4]["expect_site_after_restart"], "expected bedroom, held %s, raw %s" % (s, raw_site()))
    # S5 both answering
    rt.sh(["docker", "start", SA]); say("S5: both stand-ins answering for 60 s")
    watch("S5 both answering reads unknown raw, held holds", 60, "bedroom", saw_raw="unknown")
    rt.sh(["docker", "stop", "-t", "1", SA])
    watch("S5 back to one answer", 20, "bedroom", saw_raw="bedroom")
    # S6 silence
    t_sw = time.time(); rt.sh(["docker", "stop", "-t", "1", SB]); say("S6 switch: stopped %s, nothing answering" % SB)
    hold_check("S6 silence", t_sw, "bedroom", "unknown")
    window("S6 counters (unknown: not attributed, cost not known)", SD["steps"][6]["per_hour"])
    # read-only proof + hash bar
    words = set()
    for n in (SA, SB):
        out = rt.sh(["docker", "logs", n], check=False) + rt.sh(["docker", "logs", n], check=False)
        for ln in out.splitlines():
            if ln.startswith("RX"):
                words.add(ln)
    only_version = bool(words) and all(w.strip() in ("RX b'version'", "RX b'version\\n'") for w in words)
    record("probe only ever sent `version`", only_version, "distinct requests seen by the stand-ins: %s" % sorted(words))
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
