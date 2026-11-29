"""Row door for packages/avalon_display.yaml: the 5-minute window and the 12-month CSV (Elon 08:12 spec, items 1-5).

    python -I tests/avalon-counters/row_door.py        up, about 35 minutes on the REAL clock, then remove everything

Runs the SHIPPED package in a throwaway HA. It boots WITHOUT the package's command_line and automation blocks
(plus a stand-in command_line sensor, because the box already has command_line configured), then copies the
full package in and reloads, so item 3 is proved the way the install does it: reload, no restart.
  R1  every closed window has n = 30; a 0 -> 1000 W step at mid-window averages 500 +/- 34; a set price is exact
  R2  the CSV has the header once and one row per window; counter differences = the kWh feed to 0.001
  R3  reload with no restart: notify.avalon_5min registers and the first row lands
  R4  retention: a month file aged 400 days is deleted on the next append, one aged 300 days stays
  R5  sensor.avalon_display_acc_window is in no recorder list and wrote 0 recorder rows
  R6  dedup: the same ts sent twice adds one line, not two
Standard library only. The container and volume are removed at the end, pass or fail.
"""
import json, os, re, sys, tempfile, time, urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_tests as rt

HA, VOL, PORT = "avalon-row-ha", "avalon-row-config", 18126
rt.NAME, rt.VOL, rt.PORT = HA, VOL, PORT
rt.BASE = "http://127.0.0.1:%d" % PORT
rt.CLIENT_ID = rt.BASE + "/"
rt.WORK = os.path.join(tempfile.gettempdir(), "avalon_row_work")
rt.TOKFILE = os.path.join(rt.WORK, "tokens.json")

WIN = "sensor.avalon_display_acc_window"
PRICE = 0.2           # $/kWh -> 20 c
PRICE_C = 20.0
NWIN = 6
results = []


def say(msg):
    print("%s  %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def record(label, ok, detail=""):
    results.append((label, ok))
    say("%s  %s %s" % ("PASS" if ok else "FAIL", label, detail))


def sleep_until(ts):
    time.sleep(max(0.0, ts - time.time()))


def build():
    """Config dir with the package cut before its top-level command_line block (the boot copy), and the full package aside.
    The box already configures command_line, so a stand-in sensor makes command_line.reload exist before the install."""
    d = rt.build_config()
    src = open(os.path.join(rt.REPO, "packages", "avalon_display.yaml"), "rb").read().decode().replace("\r\n", "\n")
    m = re.search(r"(?m)^command_line:", src)
    assert m, "package has no top-level command_line block"
    cfg = open(os.path.join(d, "configuration.yaml"), encoding="utf-8").read()
    cfg += ("\n# stand-in: the box already configures command_line\ncommand_line:\n  - sensor:\n"
            "      name: row door standin\n      command: echo 1\n      scan_interval: 3600\n")
    open(os.path.join(d, "configuration.yaml"), "w", encoding="utf-8", newline="\n").write(cfg)
    open(os.path.join(d, "packages", "avalon_display.yaml"), "w", encoding="utf-8", newline="\n").write(src[:m.start()])
    full = os.path.join(rt.WORK, "avalon_display_full.yaml")
    open(full, "w", encoding="utf-8", newline="\n").write(src)
    return d, full, cfg


def dx(*args):
    return rt.sh(["docker", "exec", HA] + list(args), check=False)


def csv_lines():
    out = dx("sh", "-c", "cat /config/avalon_5min/$(date -u +%Y-%m).csv 2>/dev/null")
    return [l for l in out.splitlines() if l.strip()]


def down(quiet=False):
    rt.sh(["docker", "rm", "-f", HA], check=False)
    rt.sh(["docker", "volume", "rm", "-f", VOL], check=False)
    if not quiet:
        say("removed container %s and volume %s" % (HA, VOL))


def main():
    down(quiet=True)
    os.makedirs(rt.WORK, exist_ok=True)
    d, full, cfg = build()
    rt.guard_port()
    rt.sh(["docker", "volume", "create", VOL])
    rt.sh(["docker", "create", "--name", HA, "--memory", "1g", "-v", VOL + ":/config", "-p", "%d:8123" % PORT,
           "-e", "TZ=Australia/Sydney", rt.IMAGE])
    rt.sh(["docker", "cp", d + os.sep + ".", HA + ":/config"])
    rt.sh(["docker", "start", HA])
    try:
        rt.onboard()
        rt.wait_ready()
        rt.set_inputs({"power_w": 1000, "price": PRICE, "renewables": 40, "heat": True, "price_ok": True, "renew_ok": True, "site": "bedroom"})
        # The bedroom site prices from sensor.amber_general_price, which no stand-in file provides: set it here.
        rt.api("POST", "states/sensor.amber_general_price", {"state": str(PRICE), "attributes": {"unit_of_measurement": "$/kWh"}})
        say("up: %s, booted without the row blocks" % HA)
        svc0 = {s["domain"]: list(s["services"]) for s in rt.api("GET", "services")}
        pre = "avalon_5min" in svc0.get("notify", []) or rt.state("notify.avalon_5min") is not None
        # ---- R3: install by reload
        rt.sh(["docker", "cp", full, HA + ":/config/packages/avalon_display.yaml"])
        for dom in ("template", "automation", "command_line"):
            rt.api("POST", "services/%s/reload" % dom, {})
        time.sleep(5)
        svc = {s["domain"]: list(s["services"]) for s in rt.api("GET", "services")}
        ent = rt.state("notify.avalon_5min")
        auto = rt.state("automation.avalon_5_minute_row")
        say("after reload: notify services %s, entity notify.avalon_5min %s, automation %s"
            % (svc.get("notify"), ent and ent["state"], auto and auto["state"]))
        registered = (not pre) and (ent is not None or "avalon_5min" in svc.get("notify", []))
        # ---- feed: window 1 steps 0 -> 1000 W at +145 s (15 ticks at 0, 15 at 1000), then steady 1000 W
        t1 = ((time.time() + 25) // 300 + 1) * 300
        say("window 1 starts %s" % time.strftime("%H:%M:%S", time.localtime(t1)))
        sleep_until(t1 - 6)
        rt.set_inputs({"power_w": 0})
        sleep_until(t1 + 145)
        rt.set_inputs({"power_w": 1000})
        wins = []
        for k in range(1, NWIN + 1):
            end = t1 + 300 * k
            sleep_until(end + 40)                       # window closed at end+0, row written at the :30 after it
            a = rt.state(WIN)["attributes"]
            wins.append((end, a))
            say("window %d (ending %s): closed_win %s n %s p_w %s price_c %s n_price %s" % (
                k, time.strftime("%H:%M:%S", time.localtime(end)), a.get("closed_win"), a.get("closed_n"),
                a.get("closed_p_w"), a.get("closed_price_c"), a.get("closed_n_price")))
            if k == 1:
                rows = csv_lines()
                record("R3 reload, no restart: notify.avalon_5min registered and first row landed",
                       registered and len(rows) >= 2, "(registered %s, csv lines %d)" % (registered, len(rows)))
        # ---- R1
        for k, (end, a) in enumerate(wins, 1):
            want_w = 500.0 if k == 1 else 1000.0
            ok = (str(a.get("closed_win")) == str(int(end // 300) - 1) and int(a.get("closed_n") or 0) == 30
                  and abs(float(a.get("closed_p_w") or -1) - want_w) <= (34 if k == 1 else 0)
                  and float(a.get("closed_price_c") or -1) == PRICE_C and int(a.get("closed_n_price") or 0) == 30)
            record("R1 window %d: n 30, power %s W, price %.1f c exact" % (k, want_w, PRICE_C), ok,
                   "(n %s, p_w %s, price_c %s, n_price %s)" % (a.get("closed_n"), a.get("closed_p_w"), a.get("closed_price_c"), a.get("closed_n_price")))
        # ---- R2
        lines = csv_lines()
        say("csv:\n" + "\n".join(lines))
        hdr = [l for l in lines if l.startswith("ts_utc,")]
        byts = {}
        for l in lines[1:]:
            f = l.split(",")
            byts[f[0]] = f
        want_ts = [time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(end)) for end, _ in wins]
        have = [ts in byts for ts in want_ts]
        widths = {len(f) for f in byts.values()}
        record("R2a header once, one row per window, 17 fields", len(hdr) == 1 and lines[0] == hdr[0] and all(have)
               and widths == {17} and len(byts) == len(lines) - 1,
               "(header %d, rows %d, window rows %d/%d, widths %s)" % (len(hdr), len(lines) - 1, sum(have), NWIN, sorted(widths)))
        if all(have):
            r1, r6 = byts[want_ts[0]], byts[want_ts[-1]]
            dk = float(r6[6]) - float(r1[6])
            dc = float(r6[15]) - float(r1[15])
            want_k = 1.0 * 300 * (NWIN - 1) / 3600.0
            record("R2b kWh row 6 - row 1 = 1000 W x 25 min, to 0.001", abs(dk - want_k) <= 0.001, "(got %.6f, want %.6f)" % (dk, want_k))
            record("R2c cost row 6 - row 1 = kWh x 20 c, to 0.02 c", abs(dc - want_k * PRICE_C) <= 0.02, "(got %.4f, want %.4f)" % (dc, want_k * PRICE_C))
            steps = [float(byts[want_ts[i + 1]][6]) - float(byts[want_ts[i]][6]) for i in range(NWIN - 1)]
            record("R2d each 5-min step = 0.083333 kWh to 0.001", all(abs(s - 300 / 3600.0) <= 0.001 for s in steps), "(steps %s)" % ["%.6f" % s for s in steps])
        # ---- R6 dedup and R4 retention (the second send is the append that triggers the clean-up)
        dx("python3", "-c", "import os,time\nos.makedirs('/config/avalon_5min',exist_ok=True)\n"
           "for n,d in (('2025-01.csv',400),('2025-04.csv',300)):\n p='/config/avalon_5min/'+n; open(p,'w').write('x\\n'); t=time.time()-d*86400; os.utime(p,(t,t))")
        before = len(csv_lines())
        fake = "2099-01-01T00:00:00Z,bedroom,30,1,1,30,1,1,1,1,1,1,1,1,1,1,1"
        for _ in range(2):
            rt.api("POST", "services/notify/avalon_5min", {"message": fake})
            time.sleep(3)
        after = csv_lines()
        record("R6 dedup: the same ts sent twice adds one line", len(after) - before == 1 and after.count(fake) == 1,
               "(lines %d -> %d, copies %d)" % (before, len(after), after.count(fake)))
        ls = dx("ls", "/config/avalon_5min")
        say("folder: %s" % ls.split())
        record("R4 retention: 400-day file deleted, 300-day file kept", "2025-01.csv" not in ls and "2025-04.csv" in ls, "(%s)" % ls.split())
        # ---- R5
        q = "history/period/%s?filter_entity_id=%s&minimal_response&no_attributes" % (
            urllib.parse.quote(time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(t1 - 900))), WIN)
        res = rt.api("GET", q)
        nrows = len(res[0]) if res else 0
        box = open(os.path.join(rt.REPO, "configuration.yaml"), encoding="utf-8").read().count("avalon_display_acc_window")
        rec = open(os.path.join(rt.REPO, "docs", "avalon_display_recorder_lines.yaml"), encoding="utf-8").read().count("avalon_display_acc_window")
        record("R5 window sensor never recorded", box == 0 and rec == 0 and cfg.count("avalon_display_acc_window") == 0 and nrows == 0,
               "(configuration.yaml %d, recorder lines %d, test config %d, recorder rows %d)" % (box, rec, cfg.count("avalon_display_acc_window"), nrows))
        errs = [l for l in rt.sh(["docker", "logs", HA], check=False).splitlines() if "avalon" in l.lower() and ("ERROR" in l or "WARNING" in l)]
        say("HA log avalon errors/warnings: %d%s" % (len(errs), "\n" + "\n".join(errs[:10]) if errs else ""))
    finally:
        down()
    bad = [l for l, ok in results if not ok]
    print("\nSUMMARY\n%d/%d PASS%s" % (len(results) - len(bad), len(results), "" if not bad else ", FAILED: " + "; ".join(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
