#!/usr/bin/env python3
"""Avalon bedroom-tariff door — K1-K7 (Elon's 23:51 order, Lizy's K4b/K4c, Uncle's K4d).

Commit 2's only proof. Everything is read from the SHIPPED package text (the
worktree file, LF-normalised), never hand-copied:

  * `Avalon Site`, `Avalon Site Profile` and `Amber Price Cached` are lifted by
    NAME out of the package's template blocks;
  * the `avalon_emergency_shutdown` automation is lifted whole;
  * only `shell_command.avalon_off` is replaced - a timestamped append to
    /config/stop.log - because the trigger is under test, not the nc bytes.

One boot of the pinned image in its own container (port 18125, never the site
profile door's 18124). States are driven through POST /api/states. Writes are
ordered price-before-address in every case: a template trigger fires on the
render that resolves true after a site change, so a leftover high price fires
on arrival and poisons the count. Between cases the price is dropped low and
the trigger confirmed re-armed.

  K1  unknown at boot              no address; both prices 0.45 -> 0 stops,
                                   no "Error evaluating 'template' trigger";
                                   the log must exist and be non-empty
  K2  garage parity + crossing     0.10->0, 0.35->1, 0.36->1, 0.40->1,
                                   0.10->1, 0.31->2
  K3  bedroom                      0.25->0 new, 0.45->1 new, then the garage
                                   dropped to 0.10 (armed, silent) and taken to
                                   0.60 while bedroom is in force -> 0 new
  K4  cache                        follows the bedroom entity; unavailable ->
                                   state held and last_good_ts held; same 0.45
                                   again after >=2 s -> last_good_ts advances
  K4b same price, attributes only   0.45 restated with changed attributes ->
                                   last_good_ts advances and the cache stays 0.45
  K4d cross-site hold              the cache holds the garage's 0.45 while
                                   that house is in force; the identical held
                                   value does NOT survive the move to a house
                                   whose price entity is unavailable -> cache
                                   'unknown', effective 'unavailable' (K4 is the
                                   other half: the same 0.45 reads '0.45' when
                                   it is tagged with the entity in force)
  K4c frozen numeric source        no source write -> last_good_ts does NOT
                                   advance across >=90 s; the stamp's provenance
                                   is rendered from the shipped block (clock +1 h
                                   leaves it, source +120 moves it), and the same
                                   block with now().timestamp() substituted DOES
                                   advance on the clock (the instrument goes red
                                   on the design it replaced); then the shipped
                                   amber_price_effective template is rendered at
                                   last_good_ts now-899 (cached) and now-901
                                   (unavailable) - gate render proof, the 15-min
                                   wait is not a door
  K5  spike                        on -> 1 new; off -> on -> 1 more
  K6  arming                       garage 0.10 with bedroom already 0.45 -> 0
                                   new; address -> bedroom -> 1 new
  K7  static                       cache and shutdown-trigger text carry no
                                   entity_id and no haberfield; package-wide
                                   amber_haberfield hits = 4, matched by content
  L1  cent labels                  the shipped state machine rendered at a fixed
                                   fixture: price 0.1664236 -> '16.6c' on rows
                                   3, 12 and 13; -0.02 -> '-2.0c' on row 5; the
                                   left side of 12/13 is in the same unit as the
                                   threshold printed beside it
  L2  the labels are inert         the SAME fixture through
                                   git 28450d03:<package> and the round's file ->
                                   identical firing_id, active_state and per-row
                                   condition booleans

  python tests/avalon-bedroom-tariff/bedroom_tariff_door.py
  python tests/avalon-bedroom-tariff/bedroom_tariff_door.py --static   # static cases: K7, L1, L2

Exit 0 only when every case passes. The container and volume are removed in
the same run, green or red.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import yaml
from jinja2 import Environment

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PKG = "packages/avalon_solar_mining.yaml"
IMAGE = "ghcr.io/home-assistant/home-assistant:2026.11.3"
CONTAINER = "avalon-bedroom-tariff-door"
VOLUME = "avalon_bedroom_tariff_door_cfg"
PORT = 18125

GARAGE_PRICE = "sensor.amber_haberfield_general_price"
BEDROOM_PRICE = "sensor.amber_general_price"
GARAGE_SPIKE = "binary_sensor.amber_haberfield_price_spike"
BEDROOM_SPIKE = "binary_sensor.amber_price_spike"
ADDR = "sensor.avalon_host_addr"
ADDR_GARAGE = "192.168.1.137"
ADDR_BEDROOM = "192.168.22.115"
STOP_LOG = "/config/stop.log"
HA_LOG = "/config/home-assistant.log"

RESULTS = []


def door(case, expected, actual, ok, detail=""):
    RESULTS.append((case, expected, actual, bool(ok), detail))
    return ok


def summary():
    fails = [r for r in RESULTS if not r[3]]
    print()
    print("  {:<5} {:<34} {:<10} {}".format("case", "expected", "actual", "result"))
    for case, expected, actual, ok, detail in RESULTS:
        print("  {:<5} {:<34} {:<10} {}".format(case, expected, actual,
                                                "PASS" if ok else "FAIL"))
        if detail:
            print("        {}".format(detail))
    print()
    print("  {}/{} PASS".format(len(RESULTS) - len(fails), len(RESULTS)))
    if fails:
        print("  FAILED: {}".format(", ".join(r[0] for r in fails)))
    return 1 if fails else 0


# --------------------------------------------------------------------------
# package access - the shipped text, never a copy
# --------------------------------------------------------------------------
def pkg_text():
    return open(os.path.join(ROOT, PKG), "rb").read().decode("utf-8").replace("\r\n", "\n")


def extract_block(text, key_line):
    """The block under a key line, by indentation. Raises if it is not there."""
    lines = text.split("\n")
    hits = [i for i, line in enumerate(lines) if line.strip() == key_line]
    if not hits:
        raise LookupError("{} not found in {}".format(key_line, PKG))
    start = hits[0]
    key_indent = len(lines[start]) - len(lines[start].lstrip(" "))
    body = [lines[start]]
    for line in lines[start + 1:]:
        if line.strip() and (len(line) - len(line.lstrip(" "))) <= key_indent:
            break
        body.append(line)
    while body and not body[-1].strip():
        body.pop()
    return "\n".join(body)


def sensors(doc):
    out = []
    for block in doc["template"]:
        if isinstance(block, dict):
            out.extend(block.get("sensor") or [])
    return [s for s in out if isinstance(s, dict)]


def named(doc, name):
    hits = [s for s in sensors(doc) if s.get("name") == name]
    if not hits:
        raise LookupError("template sensor {!r} not found in {}".format(name, PKG))
    return hits[0]


def shutdown_automation(doc):
    hits = [a for a in doc["automation"] if isinstance(a, dict)
            and a.get("id") == "avalon_emergency_shutdown"]
    if not hits:
        raise LookupError("automation avalon_emergency_shutdown not found in " + PKG)
    return hits[0]


def trigger_section(text):
    """The shutdown automation's trigger block, as shipped."""
    auto = extract_block(text, "- id: avalon_emergency_shutdown")
    lines = auto.split("\n")
    start = next(i for i, l in enumerate(lines) if l.strip() == "trigger:")
    end = next(i for i, l in enumerate(lines) if i > start and l.strip() == "action:")
    return "\n".join(lines[start:end])


# --------------------------------------------------------------------------
# probe config
# --------------------------------------------------------------------------
def write_probe_config(doc, outdir):
    site = named(doc, "Avalon Site")
    prof = named(doc, "Avalon Site Profile")
    cache = named(doc, "Amber Price Cached")
    eff = named(doc, "Amber Price Effective")
    shutdown = shutdown_automation(doc)
    cfg = {
        "homeassistant": {"name": "bedroom-tariff-door", "time_zone": "Australia/Sydney"},
        "http": {"server_port": 8123},
        "logbook": {},
        "template": [{"sensor": [site, prof, cache, eff]}],
        "automation": [shutdown],
        # The only rewrite: the trigger is under test, not the nc bytes.
        "shell_command": {"avalon_off": "/bin/bash -c 'date -u +%FT%TZ >> " + STOP_LOG + "'"},
    }
    path = os.path.join(outdir, "configuration.yaml")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        yaml.safe_dump(cfg, fh, sort_keys=False, allow_unicode=True, width=100000)
    return path


# --------------------------------------------------------------------------
# docker + HA client
# --------------------------------------------------------------------------
def docker(*args, check=True):
    out = subprocess.run(["docker"] + list(args), capture_output=True, text=True)
    if check and out.returncode != 0:
        sys.exit("docker {} failed: {}".format(" ".join(args), out.stderr[-400:]))
    return out


def exec_sh(cmd):
    return docker("exec", CONTAINER, "bash", "-c", cmd).stdout


class HA:
    def __init__(self, port=PORT):
        self.base = "http://localhost:{}".format(port)
        self.token = None

    def req(self, method, path, data=None, token=None, form=False):
        headers = {}
        body = None
        if data is not None:
            if form:
                body = urllib.parse.urlencode(data).encode()
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                body = json.dumps(data).encode()
                headers["Content-Type"] = "application/json"
        tok = token if token is not None else self.token
        if tok:
            headers["Authorization"] = "Bearer " + tok
        req = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    def wait_up(self, timeout=240):
        started = time.time()
        while time.time() - started < timeout:
            try:
                st, _ = self.req("GET", "/api/")
                if st in (200, 401):
                    return True
            except Exception:
                pass
            time.sleep(3)
        return False

    def login(self):
        client = self.base + "/"
        st, body = self.req("POST", "/auth/login_flow", {
            "client_id": client, "handler": ["homeassistant", None],
            "redirect_uri": self.base + "/?auth_callback=1"}, token="")
        if st != 200:
            return st, body
        flow = json.loads(body)["flow_id"]
        st, body = self.req("POST", "/auth/login_flow/" + flow, {
            "client_id": client, "username": "probe", "password": "probe-probe-1234"}, token="")
        if st != 200:
            return st, body
        code = json.loads(body)["result"]
        st, body = self.req("POST", "/auth/token", {
            "grant_type": "authorization_code", "code": code, "client_id": client},
            token="", form=True)
        if st != 200:
            return st, body
        self.token = json.loads(body)["access_token"]
        return 200, "ok"

    def onboard(self):
        return self.req("POST", "/api/onboarding/users", {
            "client_id": self.base + "/", "name": "Probe", "username": "probe",
            "password": "probe-probe-1234", "language": "en"}, token="")

    def state(self, entity):
        st, body = self.req("GET", "/api/states/" + entity)
        return json.loads(body) if st == 200 else {"state": "<{}>".format(st), "attributes": {}}

    def set_state(self, entity, state, attrs=None):
        body = {"state": state}
        if attrs is not None:
            body["attributes"] = attrs
        st, _ = self.req("POST", "/api/states/" + entity, body)
        return st



# --------------------------------------------------------------------------
# K4c: the stamp's provenance, from the shipped template
# --------------------------------------------------------------------------
class _State:
    def __init__(self, state, last_updated):
        self.state = state
        self.last_updated = last_updated


class _AllStates:
    """HA's `states` is callable AND subscriptable; the cache template uses both."""

    def __init__(self, mapping):
        self.mapping = mapping

    def __call__(self, entity, default="unknown"):
        hit = self.mapping.get(entity)
        return hit.state if hit is not None else default

    def __getitem__(self, entity):
        return self.mapping[entity]


class _This:
    def __init__(self, attrs):
        self.state = "unavailable"
        self.attributes = attrs


def stamp_provenance(doc, t0, mutated=False):
    """Render the shipped last_good_ts attribute: clock moved, source moved.

    mutated=True is the negative control: the SAME lifted block with
    now().timestamp() substituted for the source's last_updated. It must move
    with the clock and ignore the source - the design this commit replaced.
    """
    cache = named(doc, "Amber Price Cached")
    src = cache["attributes"]["last_good_ts"]
    if mutated:
        needle = "as_timestamp(states[e].last_updated)"
        if src.count(needle) != 1:
            raise LookupError("{} x{} in the shipped last_good_ts template - "
                              "the mutation has no single seam".format(
                                  needle, src.count(needle)))
        src = src.replace(needle, "now().timestamp()")

    def render(source_ts, clock_ts):
        mapping = {BEDROOM_PRICE: _State("0.25", datetime.fromtimestamp(source_ts))}
        env = Environment(keep_trailing_newline=True)
        env.globals.update(
            states=_AllStates(mapping),
            state_attr=lambda e, a, default=None: (
                {"price_entity": BEDROOM_PRICE}.get(a, default)
                if e == "sensor.avalon_site_profile" else default),
            as_timestamp=lambda v: v.timestamp() if hasattr(v, "timestamp") else v,
            now=lambda: datetime.fromtimestamp(clock_ts),
            this=_This({"last_good_ts": 0, "last_good_iso": "never", "source_entity": ""}),
        )
        return int(float(env.from_string(src).render().strip()))

    return {"base": render(t0, t0),
            "clock_plus": render(t0, t0 + 3600),
            "source_plus": render(t0 + 120, t0)}


# --------------------------------------------------------------------------
# K4c, second half: the gate itself, rendered from the shipped template
# --------------------------------------------------------------------------
def gate_render(doc, now_ts):
    """Render the shipped `Amber Price Effective` state at two ages."""
    eff = named(doc, "Amber Price Effective")
    out = {}
    for label, age in (("now-899", 899), ("now-901", 901)):
        cached = "0.45"
        ts = now_ts - age
        states_map = {
            GARAGE_PRICE: "unavailable",
            BEDROOM_PRICE: "unavailable",
            "sensor.amber_price_cached": cached,
        }
        attrs_map = {
            "sensor.avalon_site_profile": {"price_entity": BEDROOM_PRICE},
            "sensor.amber_price_cached": {"last_good_ts": ts},
        }
        env = Environment(keep_trailing_newline=True)
        env.globals.update(
            states=lambda e, default="unknown": states_map.get(e, default),
            state_attr=lambda e, a, default=None: attrs_map.get(e, {}).get(a, default),
            is_state=lambda e, v: states_map.get(e) == v,
            now=lambda: datetime.fromtimestamp(now_ts),
        )
        out[label] = env.from_string(eff["state"]).render().strip()
    return out


# --------------------------------------------------------------------------
# L1/L2: the chain's labels, rendered from the shipped state machine
# --------------------------------------------------------------------------
CENTS_BASE = "28450d03fd4ae2dd3a04d16f4a85e96fe3a05837"


_MISSING = object()


def ha_bool(v, default=_MISSING):
    """HA's `bool` filter - Jinja has no builtin and the chain reads two of them.

    `bool(false)` passes a default, returned when the value does not parse."""
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "yes", "on", "enable", "1"):
            return True
        if s in ("false", "no", "off", "disable", "0", ""):
            return False
    if default is not _MISSING:
        return default
    return bool(v)


def chain_eval(text, price):
    """Render the shipped `Mining Chain State` eval at one fixed fixture.

    The fixture is the only hand-written input: every row, threshold and label
    comes out of the text passed in, so the same call serves the round's file
    and the baseline blob L2 compares against.
    """
    doc = yaml.safe_load(text)
    chain = named(doc, "Mining Chain State")["attributes"]["eval"]

    states_map = {
        "input_boolean.avalon_auto_mining": "on",
        "input_boolean.avalon_auto_heating": "on",
        "input_boolean.avalon_auto_solar": "on",
        "input_boolean.avalon_boost_now": "off",
        "sensor.amber_price_effective": price,
        "sensor.solar_power_3min_average": "1.11",
        "sensor.mining_breakeven": "22.0",
        "sensor.mining_breakeven_night": "18.0",
        "sensor.bedroom_temp_effective": "19.5",
        "binary_sensor.amber_spike_forecast_12hr": "off",
        "sensor.mining_state": "standby_cloud",
    }
    attrs_map = {
        "sensor.amber_price_effective": {"is_stale": False},
        "sensor.avalon_site_profile": {
            "read_temperature": True, "allow_heating": True,
            "price_entity": GARAGE_PRICE, "spike_entity": GARAGE_SPIKE},
        "binary_sensor.heating_conditions_met": {"heating_mode": "off"},
        "sun.sun": {"elevation": 30},
        "sensor.avalon_miner_stats": {
            "power_w": 0, "api_reachable": True, "error": "", "work_mode": 2},
    }

    env = Environment(keep_trailing_newline=True)
    env.filters["bool"] = ha_bool
    env.filters["combine"] = lambda d, other: {**d, **other}
    env.globals.update(
        states=lambda e, default="unknown": states_map.get(e, default),
        state_attr=lambda e, a, default=None: attrs_map.get(e, {}).get(a, default),
        is_state=lambda e, v: states_map.get(e) == v,
    )
    return json.loads(env.from_string(chain).render().strip())


def blob_at(sha, path):
    """The file as it shipped at `sha`, or (None, why) - never a copy."""
    out = subprocess.run(["git", "-C", ROOT, "show", "{}:{}".format(sha, path)],
                         capture_output=True, text=True)
    if out.returncode != 0:
        return None, out.stderr.strip()[-200:]
    return out.stdout.replace("\r\n", "\n"), None


def label_cases(text):
    """L1: the four cond strings at fixed prices. L2: the labels are inert."""
    cheap = chain_eval(text, "0.1664236")
    rows = {r["id"]: r for r in cheap["rows"]}
    neg = {r["id"]: r for r in chain_eval(text, "-0.02")["rows"]}

    want = {3: "16.6c \u00b7 spike: off",
            12: "16.6c vs 19.8c BE",
            13: "16.6c vs 16.2c night BE"}
    got = {i: rows[i]["cond"] for i in want}
    neg_got = neg[5]["cond"]
    door("L1", "16.6c on 3/12/13, -2.0c on 5",
         "{} | {}".format(got[3], neg_got),
         got == want and neg_got == "-2.0c < 0c",
         "price 0.1664236 -> id3 {}, id12 {}, id13 {}; price -0.02 -> id5 {}; the "
         "left side of 12/13 is in the same unit as the threshold printed beside "
         "it".format(got[3], got[12], got[13], neg_got))

    base_text, why = blob_at(CENTS_BASE, PKG)
    if base_text is None:
        ok = False
        actual = "git show {} failed".format(CENTS_BASE[:7])
        detail = ("baseline blob unreadable, so the labels are not proven inert: "
                  + why)
    else:
        base = chain_eval(base_text, "0.1664236")
        base_cond = [r["condition"] for r in base["rows"]]
        tip_cond = [r["condition"] for r in cheap["rows"]]
        same = base_cond == tip_cond
        ok = (base["firing_id"] == cheap["firing_id"]
              and base["active_state"] == cheap["active_state"] and same)
        actual = "{} / {} / {}".format(base["firing_id"], cheap["firing_id"],
                                       "rows match" if same else "rows differ")
        detail = ("baseline {} vs tip on the same fixture: firing_id {} / {}, "
                  "active_state {} / {}, {} rows with {} condition booleans; "
                  "fired rows {}".format(
                      CENTS_BASE[:7], base["firing_id"], cheap["firing_id"],
                      base["active_state"], cheap["active_state"],
                      len(base["rows"]), "identical" if same else "differing",
                      [r["id"] for r in base["rows"] if r["condition"]]))
    door("L2", "same firing_id and condition rows", actual, ok, detail)


# --------------------------------------------------------------------------
# container cases
# --------------------------------------------------------------------------
def run_cases(doc):
    probe_dir = tempfile.mkdtemp(prefix="bedroom-tariff-door-")
    cfg_path = write_probe_config(doc, probe_dir)
    print("   probe config: {}".format(cfg_path))

    docker("rm", "-f", CONTAINER, check=False)
    docker("volume", "rm", "-f", VOLUME, check=False)
    docker("volume", "create", VOLUME)
    docker("run", "--rm", "-v", "{}:/config".format(VOLUME), "-v",
           "{}:/src".format(probe_dir.replace(os.sep, "/")),
           "--entrypoint", "/bin/bash", IMAGE, "-lc",
           "cp /src/configuration.yaml /config/configuration.yaml")
    docker("run", "-d", "--name", CONTAINER, "-v", "{}:/config".format(VOLUME),
           "-p", "{}:8123".format(PORT), IMAGE)

    ha = HA()
    try:
        if not ha.wait_up():
            sys.exit("probe container never answered on port {}".format(PORT))
        ha.onboard()
        st, body = ha.login()
        if st != 200:
            sys.exit("probe login failed: {} {}".format(st, body[:300]))
        exec_sh(": > " + STOP_LOG)
        time.sleep(4)

        def stops():
            out = exec_sh("wc -l < " + STOP_LOG + " 2>/dev/null || echo 0").strip()
            return int(out.split()[0] or 0)

        def settle(t=1.8):
            time.sleep(t)

        def set_price(entity, value, attrs=None):
            ha.set_state(entity, value, attrs)
            settle()

        def set_addr(value):
            ha.set_state(ADDR, value)
            settle(2.4)

        def cached():
            return ha.state("sensor.amber_price_cached")

        def ts_of(state):
            try:
                return int(float(state.get("attributes", {}).get("last_good_ts")))
            except (TypeError, ValueError):
                return None

        print("   container up, port {}, container {}".format(PORT, CONTAINER))

        # ---- K1: unknown at boot, no address ---------------------------
        set_price(GARAGE_PRICE, "0.45")
        set_price(BEDROOM_PRICE, "0.45")
        settle(3)
        k1 = stops()
        log_txt = exec_sh("wc -c < " + HA_LOG + " 2>/dev/null || echo 0").strip()
        log_bytes = int(log_txt.split()[0]) if (log_txt.split() and log_txt.split()[0].isdigit()) else 0
        errs_txt = exec_sh("grep -c \"Error evaluating 'template' trigger\" " + HA_LOG
                           + " 2>/dev/null || echo MISSING").strip()
        errs = int(errs_txt.split()[0]) if (errs_txt.split() and errs_txt.split()[0].isdigit()) else -1
        site = ha.state("sensor.avalon_site")["state"]
        door("K1", "0 stops, 0 errors, log present", "{} stops, errs {}".format(k1, errs),
             k1 == 0 and errs == 0 and log_bytes > 0,
             "site {!r} with no address; both prices 0.45; {} = {} bytes; "
             "grep -c \"Error evaluating 'template' trigger\" = {}".format(
                 site, HA_LOG, log_bytes, errs))

        # ---- K2: garage parity + once-per-crossing ---------------------
        set_price(GARAGE_PRICE, "0.10")          # price before address
        set_addr(ADDR_GARAGE)
        base = stops()
        seq = []
        for value in ("0.35", "0.36", "0.40", "0.10", "0.31"):
            set_price(GARAGE_PRICE, value)
            seq.append((value, stops() - base))
        want = [("0.35", 1), ("0.36", 1), ("0.40", 1), ("0.10", 1), ("0.31", 2)]
        door("K2", "1,1,1,1,2 stops", "{}".format([s[1] for s in seq]),
             seq == want, "0.10->0 (pre), then {}".format(seq))

        # ---- K3: bedroom, and the garage price cannot reach it ---------
        set_price(BEDROOM_PRICE, "0.20")         # price before address
        set_addr(ADDR_BEDROOM)
        base3 = stops()
        set_price(BEDROOM_PRICE, "0.25")
        n_low = stops()
        set_price(BEDROOM_PRICE, "0.45")
        n_high = stops()
        set_price(GARAGE_PRICE, "0.10")      # drop first: 0.31 -> 0.60 is no crossing
        n_armed = stops()
        set_price(GARAGE_PRICE, "0.60")      # 0.10 -> 0.60 IS a crossing on a garage pin
        n_cross = stops()
        # Four absolute reads in one frame, differenced once. A count minus a
        # delta is not a delta: that frame mix read 2 where the log was silent.
        d_low = n_low - base3                # bedroom 0.25
        d_high = n_high - n_low              # bedroom 0.45
        d_armed = n_armed - n_high           # the drop, which must arm silently
        d_cross = n_cross - n_high           # everything after the 0.45 fire: must be 0
        c_total = n_cross - base3
        door("K3", "0,1,0 new stops", "{},{},{}".format(d_low, d_high, d_cross),
             (d_low, d_high, d_cross) == (0, 1, 0) and d_armed == 0,
             "bedroom 0.25 -> {} new; bedroom 0.45 -> {} new; garage 0.10 armed, "
             "{} new (must be 0); garage 0.10 -> 0.60 while bedroom is in force -> "
             "{} new; cumulative {}".format(
                 d_low, d_high, d_armed, d_cross, c_total))

        # ---- K4: the cache follows the bedroom entity ------------------
        set_price(BEDROOM_PRICE, "0.45")
        settle(2.5)
        s1 = cached()
        ts1 = ts_of(s1)
        set_price(BEDROOM_PRICE, "unavailable")
        settle(2.5)
        s2 = cached()
        held_state = s2["state"] == s1["state"]
        held_ts = ts_of(s2) == ts1
        time.sleep(2.2)
        set_price(BEDROOM_PRICE, "0.45")
        settle(2.5)
        s3 = cached()
        ts3 = ts_of(s3)
        door("K4", "follows, held, advances",
             "{} / {} / {}".format(s1["state"], s2["state"], s3["state"]),
             s1["state"] == "0.45" and s1.get("attributes", {}).get("source_entity") == BEDROOM_PRICE
             and held_state and held_ts and ts3 is not None and ts1 is not None and ts3 > ts1,
             "source_entity {!r}; live 0.45 ts {} -> unavailable state {!r} ts {} (held {} / {}) "
             "-> 0.45 again ts {}".format(s1.get("attributes", {}).get("source_entity"),
                                          ts1, s2["state"], ts_of(s2), held_state, held_ts, ts3))

        # ---- K4b: same price, only its attributes change ---------------
        # The VALUE must not change: a stamp taken off last_changed would
        # freeze on a same-value write, a stamp off last_updated advances.
        # 0.45 is what K4 left live.
        ts_before = ts_of(cached())
        state_before = cached()["state"]
        ha.set_state(BEDROOM_PRICE, "0.45",
                     {"unit_of_measurement": "$/kWh", "probe_marker": "attrs-only"})
        settle(2.5)
        after = cached()
        ts_after = ts_of(after)
        door("K4b", "stamp advances, cache stays 0.45",
             "{} -> {} / {}".format(ts_before, ts_after, after["state"]),
             ts_before is not None and ts_after is not None and ts_after > ts_before
             and state_before == "0.45" and after["state"] == "0.45",
             "same value 0.45 restated with changed attributes only: a last_changed "
             "stamp would freeze here, a last_updated stamp advances")

        # ---- K4d: a held value must not survive a cross-site move ------
        # Commit 2's own sentence: a held value is reused only when it came
        # from the entity now in force, so a site whose price entity has no
        # live value reads unknown, never the other house's tariff. The
        # shutdown template is already true (bedroom 0.45 since K4b), so the
        # move onto a garage priced at 0.45 is not a crossing and must not fire.
        # The probe lifts this sensor by name; a drift in the config must fail
        # this row with a line, never read as a silent None off a 404.
        eff_probe = ha.state("sensor.amber_price_effective")
        eff_present = eff_probe.get("state") != "<404>"
        if not eff_present:
            print("   K4d: sensor.amber_price_effective is not in the probe config "
                  "(ha.state returned <404>) - write_probe_config must lift it by name")
        set_price(GARAGE_PRICE, "0.45")
        before_move = stops()
        set_addr(ADDR_GARAGE)
        settle(2.5)
        at_garage = stops() - before_move
        s_g = cached()
        ts_g = ts_of(s_g)
        set_price(GARAGE_PRICE, "unavailable")
        settle(2.5)
        s_gh = cached()
        eff_gh = ha.state("sensor.amber_price_effective")
        set_price(BEDROOM_PRICE, "unavailable")   # still on the garage
        settle(2.5)
        s_bu = cached()
        eff_bu = ha.state("sensor.amber_price_effective")
        set_addr(ADDR_BEDROOM)
        settle(3)
        s_x = cached()
        eff_x = ha.state("sensor.amber_price_effective")
        ga, gha, bua, xa = (s.get("attributes", {}) for s in (s_g, s_gh, s_bu, s_x))
        # The sensor is numeric-typed (device_class, state_class, a unit), so a
        # non-numeric render lands as `unknown` whatever word the template used.
        # The property after the move is "serves no number", not a spelling.
        try:
            float(eff_x["state"])
            eff_x_numeric = True
        except (TypeError, ValueError):
            eff_x_numeric = False
        door("K4d", "held at the garage, unknown across the move",
             "{} / {} / {}".format(s_gh["state"], s_bu["state"], s_x["state"]),
             eff_present and at_garage == 0
             and s_g["state"] == "0.45" and ga.get("source_entity") == GARAGE_PRICE
             and s_gh["state"] == "0.45" and gha.get("source_entity") == GARAGE_PRICE
             and ts_of(s_gh) == ts_g
             and eff_gh["state"] == "0.45"
             and eff_gh.get("attributes", {}).get("source") == "cached"
             and s_bu["state"] == "0.45" and bua.get("source_entity") == GARAGE_PRICE
             and eff_bu["state"] == "0.45"
             and eff_bu.get("attributes", {}).get("source") == "cached"
             and s_x["state"] == "unknown" and xa.get("source_entity") == BEDROOM_PRICE
             and not eff_x_numeric,
             "garage 0.45 in force ({} new stops on the move); garage unavailable -> "
             "cache {} tagged {!r}, ts held at {}, effective {} ({!r}); bedroom "
             "unavailable while still on the garage -> cache {} tagged {!r}, effective "
             "{} ({!r}); then the move to the bedroom -> cache {} tagged {!r}, effective "
             "{} (source {!r}) - no number served, so none of the held 0.45 survives the "
             "move. K4c-gate renders the template's text as 'unavailable'; this row "
             "asserts the entity's state, which is 'unknown' because the sensor is "
             "numeric-typed. K4 is the other half of the pair: the identical 0.45 reads "
             "{} when it is tagged with the entity in force. Probe sensor present: "
             "{}.".format(
                 at_garage, s_gh["state"], gha.get("source_entity"), ts_of(s_gh),
                 eff_gh["state"], eff_gh.get("attributes", {}).get("source"),
                 s_bu["state"], bua.get("source_entity"),
                 eff_bu["state"], eff_bu.get("attributes", {}).get("source"),
                 s_x["state"], xa.get("source_entity"), eff_x["state"],
                 eff_x.get("attributes", {}).get("source"),
                 s_g["state"], eff_present))

        # ---- K4c: a frozen numeric source stops advancing the stamp ----
        set_price(BEDROOM_PRICE, "0.25")
        settle(2.5)
        ts_frozen = ts_of(cached())
        print("   K4c: holding the source frozen at 0.25 for 95 s - no source write, "
              "so the stamp must not advance")
        time.sleep(30)
        ha.set_state(ADDR, ADDR_BEDROOM)      # a write that touches no price entity
        settle(1.5)
        time.sleep(63)
        s_frozen = cached()
        ts_later = ts_of(s_frozen)
        door("K4c", "last_good_ts frozen", "{} -> {}".format(ts_frozen, ts_later),
             ts_frozen is not None and ts_later == ts_frozen,
             "no re-report across 95 s; cache state still {!r}; an intermediate write to "
             "{!r} (no price entity) did not move it".format(s_frozen["state"], ADDR))

        # The instrument: a now()-based stamp moves with the clock, a
        # reading-based stamp moves only with the source's last_updated. The
        # frozen-window assert above cannot tell those apart on its own.
        T0 = 1795000000
        prov = stamp_provenance(doc, T0)
        print("   K4c stamp provenance (shipped last_good_ts template, stubbed source):")
        print("     source ts {} clock {}     -> {}".format(T0, T0, prov["base"]))
        print("     source ts {} clock {} -> {}".format(T0, T0 + 3600, prov["clock_plus"]))
        print("     source ts {} clock {}     -> {}".format(T0 + 120, T0, prov["source_plus"]))
        door("K4c-stamp", "follows the source, not the clock",
             "{} / {} / {}".format(prov["base"], prov["clock_plus"], prov["source_plus"]),
             prov["base"] == T0 and prov["clock_plus"] == T0
             and prov["source_plus"] == T0 + 120,
             "clock +3600 leaves the stamp at {}, source +120 moves it to {}".format(
                 prov["clock_plus"], prov["source_plus"]))

        # The instrument must go red on the design it replaced: the same lifted
        # block with now() in place of the reading moves with the clock and
        # ignores the source. A needle that passes on the bad tree proves nothing.
        mut = stamp_provenance(doc, T0, mutated=True)
        print("   K4c-mutation (same block, now().timestamp() for the reading):")
        print("     frozen source ts {} clock {}     -> {}".format(T0, T0, mut["base"]))
        print("     frozen source ts {} clock {} -> {}".format(T0, T0 + 3600, mut["clock_plus"]))
        print("     source ts {} clock {}     -> {}".format(T0 + 120, T0, mut["source_plus"]))
        door("K4c-mutation", "now()-stamped block advances on the clock",
             "{} / {} / {}".format(mut["base"], mut["clock_plus"], mut["source_plus"]),
             mut["base"] == T0 and mut["clock_plus"] == T0 + 3600
             and mut["source_plus"] == T0,
             "the replaced design moves with the clock (+3600) and ignores the "
             "source (+120 changes nothing), where the shipped block does the opposite")

        rendered = gate_render(doc, time.time())
        print("   gate render proof - 15-min wait is not a door, gate unchanged by this commit")
        for label in ("now-899", "now-901"):
            print("     last_good_ts {} -> {!r}".format(label, rendered[label]))
        door("K4c-gate", "0.45 cached / unavailable",
             "{} / {}".format(rendered["now-899"], rendered["now-901"]),
             rendered["now-899"] not in ("unavailable", "")
             and rendered["now-899"].startswith("0.45")
             and rendered["now-901"] == "unavailable",
             "shipped amber_price_effective state template rendered at both ages")

        # ---- K5: the spike, at the bedroom -----------------------------
        set_price(BEDROOM_PRICE, "0.10")          # low, armed
        ha.set_state(BEDROOM_SPIKE, "off")
        settle()
        base5 = stops()
        ha.set_state(BEDROOM_SPIKE, "on")
        settle(2.5)
        one = stops() - base5
        ha.set_state(BEDROOM_SPIKE, "off")
        settle()
        ha.set_state(BEDROOM_SPIKE, "on")
        settle(2.5)
        two = stops() - base5
        door("K5", "1 then 2 stops", "{} then {}".format(one, two),
             (one, two) == (1, 2), "amber_price_spike on / off->on")

        # ---- K6: the address change arms, then fires -------------------
        # Price first in BOTH houses, spike off, then move the address.
        ha.set_state(BEDROOM_SPIKE, "off")
        set_price(GARAGE_PRICE, "0.10")
        set_price(BEDROOM_PRICE, "0.45")   # at the bedroom: this one legitimately fires
        settle(2.5)
        before_garage = stops()
        set_addr(ADDR_GARAGE)              # bedroom 0.45 -> garage 0.10: must not fire
        settle(3)
        at_garage = stops() - before_garage
        base6 = stops()
        set_addr(ADDR_BEDROOM)             # garage 0.10 -> bedroom 0.45: must fire
        settle(3)
        moved = stops() - base6
        door("K6", "0 then 1 stop", "{} then {}".format(at_garage, moved),
             at_garage == 0 and moved == 1,
             "arrival at the garage with bedroom already 0.45 -> {} new; address -> "
             "bedroom -> {} new".format(at_garage, moved))
    finally:
        docker("rm", "-f", CONTAINER, check=False)
        docker("volume", "rm", "-f", VOLUME, check=False)
        shutil.rmtree(probe_dir, ignore_errors=True)
        print("   container {}, volume {} and probe dir removed".format(CONTAINER, VOLUME))


# --------------------------------------------------------------------------
# K7: static, from the text
# --------------------------------------------------------------------------
def static_cases(text, doc):
    cache_txt = extract_block(text, "- name: \"Amber Price Cached\"")
    trig_txt = trigger_section(text)
    cache_ids = re.findall(r"(?m)^\s*entity_id:", cache_txt)
    trig_ids = re.findall(r"(?m)^\s*entity_id:", trig_txt)
    cache_hab = "amber_haberfield" in cache_txt
    trig_hab = "amber_haberfield" in trig_txt
    door("K7a", "no entity_id, no haberfield", "{} / {} / {} / {}".format(
        len(cache_ids), len(trig_ids), cache_hab, trig_hab),
        not cache_ids and not trig_ids and not cache_hab and not trig_hab,
        "cache block: {} entity_id lines, haberfield {}; shutdown trigger block: "
        "{} entity_id lines, haberfield {}".format(
            len(cache_ids), cache_hab, len(trig_ids), trig_hab))

    hits = [(i + 1, l) for i, l in enumerate(text.split("\n")) if "amber_haberfield" in l]
    prof = named(doc, "Avalon Site Profile")
    price_lines = {l.strip() for l in str(prof["attributes"]["price_entity"]).split("\n") if l.strip()}
    spike_lines = {l.strip() for l in str(prof["attributes"]["spike_entity"]).split("\n") if l.strip()}
    kinds = []
    for _, line in hits:
        s = line.strip()
        if s in price_lines:
            kinds.append("profile-price")
        elif s in spike_lines:
            kinds.append("profile-spike")
        elif "forecast" in s:
            kinds.append("forecast")
        elif "renewables" in s:
            kinds.append("renewables")
        else:
            kinds.append("OTHER:" + s[:60])
    print("   grep -n amber_haberfield {}:".format(PKG))
    for (n, line) in hits:
        print("     {}:{}".format(n, line.strip()[:100]))
    door("K7b", "count 4: profile pair, forecast, renewables",
         "count {} {}".format(len(hits), sorted(set(kinds))),
         len(hits) == 4 and sorted(kinds) == ["forecast", "profile-price",
                                              "profile-spike", "renewables"],
         "four matched by content, locators quoted from the tip - not carried")

    label_cases(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--static", action="store_true", help="K7 only, no container")
    args = ap.parse_args()

    text = pkg_text()
    doc = yaml.safe_load(text)
    print("Avalon bedroom-tariff door")
    print("  package: {}".format(PKG))
    print("  image:   {}  container: {}  port: {}".format(IMAGE, CONTAINER, PORT))
    print()

    if not args.static:
        print("A. container cases (one boot, states forced through /api/states)")
        run_cases(doc)
        print()
    print("B. static cases (from the shipped text)")
    static_cases(text, doc)
    return summary()


if __name__ == "__main__":
    sys.exit(main())
