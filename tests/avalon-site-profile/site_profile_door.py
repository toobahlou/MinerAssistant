#!/usr/bin/env python3
"""Avalon site-profile door — D1-D4 (order 27/11, plus Lizy's door 3 amendment).

Two halves, both reading the SHIPPED package (never a copy):

  A. chain doors (no container): the `eval:` chain template is extracted from
     the working tree and from the pre-edit rev, rendered with stubbed
     states/state_attr/this, and compared row by row. The site profile's
     attributes are rendered from the real template in the same file, so the
     fixture cannot describe a table the package does not have.

  B. command doors (pinned image container, one boot): the seven
     shell_command entries and the two site sensors are lifted out of the
     package into a throwaway config, HA is asked to resolve each command for
     garage / bedroom / unknown, and a stub `nc` records argv + stdin. Today's
     literal commands from the pre-edit rev are run through the same stub, so
     "the garage wire bytes are unchanged" is a diff of two logs.

    python tests/avalon-site-profile/site_profile_door.py               # A + B
    python tests/avalon-site-profile/site_profile_door.py --no-container # A only
    python tests/avalon-site-profile/site_profile_door.py --pre 8bb7972

Exit 0 only when every door passes.
"""

import argparse
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime

import yaml
from jinja2 import Environment

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PKG = "packages/avalon_solar_mining.yaml"
IMAGE = "ghcr.io/home-assistant/home-assistant:2026.11.3"
CONTAINER = "avalon-siteprofile-door"
VOLUME = "avalon_siteprofile_door_cfg"
PORT = 18124
PRE_REV = "8bb7972"

START_VERBS = ["avalon_on", "avalon_mining", "avalon_night", "avalon_heating", "avalon_lcd_on"]
STOP_VERBS = ["avalon_off", "avalon_lcd_off"]
ALL_VERBS = START_VERBS + STOP_VERBS

RESULTS = []


def door(did, name, ok, detail):
    RESULTS.append((did, name, bool(ok), detail))
    return ok


def summary():
    fails = [r for r in RESULTS if not r[2]]
    print()
    print("  {:<5} {:<64} {}".format("id", "door", "result"))
    for did, name, ok, detail in RESULTS:
        print("  {:<5} {:<64} {}".format(did, name, "PASS" if ok else "FAIL"))
        print("        {}".format(detail))
    print()
    print("  {}/{} PASS".format(len(RESULTS) - len(fails), len(RESULTS)))
    if fails:
        print("  FAILED: {}".format(", ".join(r[0] for r in fails)))
    return 1 if fails else 0


# --------------------------------------------------------------------------
# package access
# --------------------------------------------------------------------------
def pkg_text(rev=None):
    if rev:
        out = subprocess.run(["git", "-C", ROOT, "show", "{}:{}".format(rev, PKG)],
                             capture_output=True)
        if out.returncode != 0:
            sys.exit("cannot read {} at {}: {}".format(PKG, rev, out.stderr.decode()[:200]))
        return out.stdout.decode("utf-8").replace("\r\n", "\n")
    return open(os.path.join(ROOT, PKG), "rb").read().decode("utf-8").replace("\r\n", "\n")


def extract_block(text, key_line, occurrence=0):
    lines = text.split("\n")
    hits = [i for i, line in enumerate(lines) if line.strip() == key_line]
    if len(hits) <= occurrence:
        raise LookupError("{} not found".format(key_line))
    start = hits[occurrence]
    key_indent = len(lines[start]) - len(lines[start].lstrip(" "))
    body = []
    for line in lines[start + 1:]:
        if line.strip() and (len(line) - len(line.lstrip(" "))) <= key_indent:
            break
        body.append(line)
    while body and not body[-1].strip():
        body.pop()
    return textwrap.dedent("\n".join(body)).rstrip() + "\n"


def doc_of(text):
    return yaml.safe_load(text)


def _sensors(doc):
    """Every sensor definition in the template list, whatever block it sits in."""
    out = []
    for block in doc["template"]:
        if isinstance(block, dict):
            out.extend(block.get("sensor") or [])
    return [s for s in out if isinstance(s, dict)]


def site_templates(doc):
    site = [t for t in _sensors(doc) if t.get("name") == "Avalon Site"][0]
    prof = [t for t in _sensors(doc) if t.get("name") == "Avalon Site Profile"][0]
    return site, prof


# --------------------------------------------------------------------------
# jinja harness for the chain
# --------------------------------------------------------------------------
class _This:
    state = "standby_night"
    attributes = {}


def _ha_bool(value, default=False):
    """HA's `bool` filter: strings are read, everything else is truthiness."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("1", "true", "yes", "on", "enable"):
            return True
        if v in ("0", "false", "no", "off", "disable", ""):
            return False
        return default
    return bool(value)


def profile_attrs(prof, site_state):
    """Render the package's OWN attribute templates for one site state."""
    env = Environment(keep_trailing_newline=True)
    env.filters["bool"] = _ha_bool
    env.globals.update(states=lambda e, default="unknown":
                       {"sensor.avalon_site": site_state}.get(e, default))
    out = {}
    for key, src in prof["attributes"].items():
        rendered = env.from_string(src).render()
        out[key] = rendered.strip()
    for key in ("read_temperature", "allow_heating"):
        out[key] = str(out[key]).strip().lower() == "true"
    return out


def make_env(states_map, attrs_map, clock):
    env = Environment(keep_trailing_newline=True)
    env.filters["combine"] = lambda d, other: dict(d, **other)
    env.filters["from_json"] = json.loads
    env.filters["bool"] = _ha_bool
    env.globals.update(
        states=lambda e, default="unknown": states_map.get(e, default),
        state_attr=lambda e, a, default=None: attrs_map.get(e, {}).get(a, default),
        is_state=lambda e, v: states_map.get(e) == v,
        now=lambda: clock,
        this=_This(),
        as_timestamp=lambda v: v,
    )
    return env


def scenario(profile, **kw):
    temp = kw.pop("temp", "24.0")
    heat_sub = kw.pop("heat_sub", "hot")
    price = kw.pop("price", "0.19")
    solar = kw.pop("solar", "0.5")
    prev = kw.pop("prev", "solar_mining")
    draw = kw.pop("draw", 250)
    auto_mining = kw.pop("auto_mining", True)
    auto_heating = kw.pop("auto_heating", True)
    auto_solar = kw.pop("auto_solar", True)
    boost_now = kw.pop("boost_now", False)
    spike = kw.pop("spike", False)
    spike_forecast = kw.pop("spike_forecast", False)
    stale = kw.pop("stale", False)
    mbe = kw.pop("mbe", "12.0")
    nbe = kw.pop("nbe", "9.81")
    elevation = kw.pop("elevation", -10)
    hour = kw.pop("clock_hour", 20)
    api_reachable = kw.pop("api_reachable", True)
    api_error = kw.pop("api_error", None)
    work_mode = kw.pop("work_mode", 1)
    on_off = lambda b: "on" if b else "off"

    states_map = {
        "input_boolean.avalon_auto_mining": on_off(auto_mining),
        "input_boolean.avalon_auto_heating": on_off(auto_heating),
        "input_boolean.avalon_auto_solar": on_off(auto_solar),
        "input_boolean.avalon_boost_now": on_off(boost_now),
        "sensor.amber_price_effective": price,
        "sensor.solar_power_3min_average": solar,
        "sensor.mining_breakeven": mbe,
        "sensor.mining_breakeven_night": nbe,
        "sensor.bedroom_temp_effective": temp,
        "binary_sensor.amber_spike_forecast_12hr": on_off(spike_forecast),
        "binary_sensor.heating_conditions_met": on_off(heat_sub in ("boost", "hold", "hot")),
        "sensor.mining_state": prev,
        "sensor.avalon_miner_stats": "online",
        "sun.sun": "above_horizon" if elevation > 0 else "below_horizon",
    }
    if profile.get("spike_entity"):
        states_map[profile["spike_entity"]] = on_off(spike)
    attrs_map = {
        "sensor.avalon_site_profile": profile,
        "sensor.amber_price_effective": {"is_stale": stale},
        "binary_sensor.heating_conditions_met": {"heating_mode": heat_sub},
        "sensor.avalon_miner_stats": {"power_w": draw, "api_reachable": api_reachable,
                                      "error": api_error, "work_mode": work_mode},
        "sun.sun": {"elevation": elevation},
        "sensor.bedroom_temp_effective": {"is_stale": False},
    }
    return states_map, attrs_map, datetime(2026, 11, 27, hour, 0, 0)


def render_chain(src, profile, **kw):
    states_map, attrs_map, clock = scenario(profile, **kw)
    env = make_env(states_map, attrs_map, clock)
    out = env.from_string(src).render()
    return json.loads(out.strip())


def rows_by_id(evaluated):
    return {int(r["id"]): r for r in evaluated["rows"]}


# --------------------------------------------------------------------------
# A. chain doors
# --------------------------------------------------------------------------
def chain_doors(pre_rev):
    post_doc = doc_of(pkg_text())
    pre_doc = doc_of(pkg_text(pre_rev))
    post_chain = extract_block(pkg_text(), "eval: >-")
    pre_chain = extract_block(pkg_text(pre_rev), "eval: >-")
    _, post_prof = site_templates(post_doc)

    garage = profile_attrs(post_prof, "garage")
    bedroom = profile_attrs(post_prof, "bedroom")
    unknown = profile_attrs(post_prof, "unknown")

    print("A. chain doors (jinja, package at {} vs working tree)".format(pre_rev))
    print("   garage  profile: {}".format(garage))
    print("   bedroom profile: {}".format(bedroom))
    print("   unknown profile: {}".format(unknown))
    print()

    # eb75757 (C7, between the pinned pre rev and 5b69a3c) scaled the price in the
    # four cond strings of rows 3, 5, 12, 13 to cents. That is the only text it
    # moved in those rows, so only their cond field is allowed to differ here.
    C7_COND_ROWS = (3, 5, 12, 13)

    # ---- D1 garage no-op -------------------------------------------------
    # Neutral input set: room not hot, so main's row 4 is already false and the
    # only permitted delta is row 4's own refusal. A hot set follows, where the
    # intended difference (no emergency_hot at a house with no thermostat) is
    # what shows up — that is door 4's subject and is stated as such.
    fixed = dict(temp="23.4", heat_sub="off", price="0.19", solar="0.5")
    pre = render_chain(pre_chain, garage, **fixed)          # main ignores the profile
    post = render_chain(post_chain, garage, **fixed)
    pre_rows, post_rows = rows_by_id(pre), rows_by_id(post)
    same, diffs = [], []
    for rid in [1, 2, 3, 5, 9, 10, 11, 12, 13, 14, 15]:
        strip = (lambda row: {k: v for k, v in row.items() if k != "cond"}
                 if rid in C7_COND_ROWS else row)
        if strip(pre_rows[rid]) == strip(post_rows[rid]):
            same.append(rid)
        else:
            diffs.append(rid)
    r4 = post_rows[4]
    d1 = (not diffs and r4["disabled"] is True and r4["condition"] is False
          and pre["firing_id"] == post["firing_id"]
          and garage["read_temperature"] is False and garage["allow_heating"] is False)
    door("D1a", "garage (23.4C, thermostat off): rows 1-3,5,9-15 byte-identical to "
                "main, row 4 refused+disabled",
         d1, "identical rows {}; differing {}; firing_id pre {} post {}; row4 disabled={} "
             "condition={}".format(same, diffs or "none", pre["firing_id"], post["firing_id"],
                                   r4["disabled"], r4["condition"]))

    hot = dict(temp="24.0", heat_sub="hot", price="0.19", solar="0.5")
    pre_hot = render_chain(pre_chain, garage, **hot)
    post_hot = render_chain(post_chain, garage, **hot)
    ph, qh = rows_by_id(pre_hot), rows_by_id(post_hot)
    moved = []
    for rid in sorted(ph):
        if rid == 4:
            continue
        for key in ("condition", "result_state", "label", "cond"):
            if key == "cond" and rid in C7_COND_ROWS:
                continue
            if ph[rid][key] != qh[rid][key]:
                moved.append((rid, key))
    door("D1b", "garage (24.0C, thermostat hot): row 4 is the only row whose decision "
                "changes; no other row's condition/label moves",
         not moved and ph[4]["fired"] is True and qh[4]["fired"] is False,
         "rows with a moved field {}; row 4 fired pre {} post {}".format(
             moved or "none", ph[4]["fired"], qh[4]["fired"]))

    door("D1c", "garage: price input is the haberfield tariff, no temperature read",
         garage["price_entity"] == "sensor.amber_haberfield_general_price"
         and garage["spike_entity"] == "binary_sensor.amber_haberfield_price_spike"
         and garage["read_temperature"] is False,
         "price_entity={} spike_entity={} read_temperature={}".format(
             garage["price_entity"], garage["spike_entity"], garage["read_temperature"]))

    # ---- D2 bedroom decisions -------------------------------------------
    pre2 = render_chain(pre_chain, bedroom, **hot)
    post2 = render_chain(post_chain, bedroom, **hot)
    pre2_rows, post2_rows = rows_by_id(pre2), rows_by_id(post2)
    mismatched = []
    for rid in sorted(pre2_rows):
        a = {k: pre2_rows[rid][k] for k in ("condition", "fired", "result_state")}
        b = {k: post2_rows[rid][k] for k in ("condition", "fired", "result_state")}
        if a != b:
            mismatched.append((rid, a, b))
    d2 = (not mismatched and pre2["firing_id"] == post2["firing_id"]
          and bedroom["price_entity"] == "sensor.amber_general_price")
    door("D2", "bedroom: every row's condition/fired/result_state + firing_id == main",
         d2, "firing_id pre {} post {}; mismatched rows {}; price_entity={}".format(
             pre2["firing_id"], post2["firing_id"], mismatched or "none",
             bedroom["price_entity"]))

    # ---- D3 (chain half): unknown resolves to standby, no start row ------
    # The price fed in is what the package's OWN amber_price_effective renders at
    # that site, not a fixture number: at `unknown` the profile names no tariff
    # entity, so the sensor resolves nothing and the chain must sit in standby.
    def price_entry(doc):
        for t in _sensors(doc):
            if t.get("name") == "Amber Price Effective":
                return t
        raise LookupError("Amber Price Effective not found")

    def render_price(doc, profile, live, cached="unavailable", cache_ts=0):
        entry = price_entry(doc)
        env = Environment(keep_trailing_newline=True)
        env.filters["bool"] = _ha_bool
        vals = dict(live)
        vals.update({"sensor.amber_price_cached": cached})
        env.globals.update(
            states=lambda e, default="unknown": vals.get(e, default),
            state_attr=lambda e, a, default=None: (
                {"last_good_ts": cache_ts} if e == "sensor.amber_price_cached" else {}
            ).get(a, default),
            now=lambda: datetime(2026, 11, 27, 20, 0, 0),
        )
        prof_states = {"sensor.avalon_site_profile": profile}
        env.globals["state_attr"] = (lambda e, a, default=None: (
            prof_states[e] if e == "sensor.avalon_site_profile" else
            ({"last_good_ts": cache_ts} if e == "sensor.amber_price_cached" else {})
        ).get(a, default))
        state = env.from_string(entry["state"]).render().strip()
        attrs = {k: env.from_string(v).render().strip() for k, v in entry["attributes"].items()}
        return state, attrs

    p_garage = render_price(post_doc, garage, {"sensor.amber_haberfield_general_price": "0.19"})
    p_bedroom = render_price(post_doc, bedroom, {"sensor.amber_general_price": "0.19"})
    p_bedroom_dead = render_price(post_doc, bedroom, {}, cached="0.15",
                                  cache_ts=datetime(2026, 11, 27, 19, 58, 0).timestamp())
    p_unknown = render_price(post_doc, unknown, {}, cached="unavailable")
    p_pre_bedroom = render_price(pre_doc, garage, {"sensor.amber_general_price": "0.19"})
    door("D2c", "price: garden/garage and bedroom resolve their own tariff entity",
         p_garage[0] == "0.19" and p_garage[1]["source"] == "live"
         and p_bedroom[0] == "0.19" and p_bedroom[1]["source"] == "live"
         and p_bedroom_dead[0] == "0.15" and p_bedroom_dead[1]["is_stale"] == "True",
         "garage {} {}; bedroom {} {}; bedroom-with-dead-feed {} {} (cache fallback)".format(
             p_garage[0], p_garage[1], p_bedroom[0], p_bedroom[1], p_bedroom_dead[0],
             p_bedroom_dead[1]))

    unknown_inputs = dict(fixed)
    unknown_inputs["price"] = p_unknown[0]
    post3 = render_chain(post_chain, unknown, **unknown_inputs)
    r3 = rows_by_id(post3)
    heating_rows_firing = [rid for rid in (4, 6, 7, 8) if r3[rid]["fired"]]
    door("D3a", "unknown: price resolves to nothing, chain holds standby, no heating row fires",
         p_unknown[0] == "unavailable" and post3["firing_id"] == 2
         and not heating_rows_firing
         and unknown["miner_host"] == "" and unknown["stop_targets"] == "192.168.1.130 192.168.22.115",
         "price {!r}; firing_id {} ({}); heating rows firing {}; miner_host={!r} "
         "stop_targets={!r}".format(p_unknown[0], post3["firing_id"], post3["active_state"],
                                    heating_rows_firing or "none", unknown["miner_host"],
                                    unknown["stop_targets"]))

    # ---- D4 no stray temperature ----------------------------------------
    post4 = render_chain(post_chain, garage, temp="unavailable", heat_sub="off",
                         price="0.19", solar="0.5", auto_heating=True)
    r4s = rows_by_id(post4)
    fired_heating = [rid for rid in (4, 6, 7, 8) if r4s[rid]["fired"]]
    row2 = r4s[2]
    door("D4", "garage: Shelly unavailable + heating toggle on -> no heating row, "
               "row 2 not fired on temperature",
         not fired_heating and post4["firing_id"] != 2
         and "temp unavailable" not in str(row2["cond"]),
         "firing_id {} ({}); heating rows firing {}; row 2 condition={} cond={!r}".format(
             post4["firing_id"], post4["active_state"], fired_heating or "none",
             row2["condition"], row2["cond"]))

    return {"garage": garage, "bedroom": bedroom, "unknown": unknown}


# --------------------------------------------------------------------------
# B. container doors
# --------------------------------------------------------------------------
def docker(*args, check=True):
    out = subprocess.run(["docker"] + list(args), capture_output=True, text=True)
    if check and out.returncode != 0:
        sys.exit("docker {} failed: {}".format(" ".join(args), out.stderr[-400:]))
    return out


def write_probe_config(doc, garage_probe):
    site, prof = site_templates(doc)
    shell = {k: v for k, v in doc["shell_command"].items() if k != "mining_breakeven_fetch"}
    # The address is driven by hand in this door (set_state). The real command would poll every
    # 60 s and overwrite it with the container's own bridge address, so park the poll.
    command_line = copy.deepcopy(doc["command_line"])
    for entry in command_line:
        entry["sensor"]["scan_interval"] = 86400
    solar_auto = [a for a in doc["automation"] if a.get("id") == "avalon_solar_follows_site"]
    cfg = {
        "homeassistant": {"name": "siteprofile-door", "time_zone": "Australia/Sydney"},
        "http": {"server_port": 8123},
        "command_line": command_line,
        "input_boolean": {"avalon_auto_solar": doc["input_boolean"]["avalon_auto_solar"]},
        "automation": solar_auto,
        "template": [{"sensor": [site, prof]}],
        "shell_command": shell,
    }
    path = os.path.join(garage_probe, "configuration.yaml")
    with open(path, "w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg, fh, sort_keys=False, allow_unicode=True, width=100000)
    return path, sorted(shell)


STUB = """#!/bin/bash
{ printf 'ARGV:'; for a in "$@"; do printf ' [%s]' "$a"; done; printf '\\n'; } >> /config/probe.log
payload="$(cat)"
printf 'STDIN: %s\\n' "$payload" >> /config/probe.log
refuse="$(cat /config/refuse_host 2>/dev/null)"
rc="$(cat /config/stub_rc 2>/dev/null || echo 0)"
for a in "$@"; do
  if [ -n "$refuse" ] && [ "$a" = "$refuse" ]; then rc=1; fi
done
printf 'RC: %s\\n' "$rc" >> /config/probe.log
exit "$rc"
"""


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

    def wait_up(self, timeout=180):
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
        client = self.base + "/"
        return self.req("POST", "/api/onboarding/users", {
            "client_id": client, "name": "Probe", "username": "probe",
            "password": "probe-probe-1234", "language": "en"}, token="")

    def state(self, entity):
        st, body = self.req("GET", "/api/states/" + entity)
        return json.loads(body) if st == 200 else {"state": "<{}>".format(st), "attributes": {}}

    def set_state(self, entity, state):
        st, _ = self.req("POST", "/api/states/" + entity, {"state": state})
        return st

    def call(self, svc):
        return self.req("POST", "/api/services/shell_command/" + svc, {})


def exec_sh(cmd):
    return docker("exec", CONTAINER, "bash", "-c", cmd).stdout


def container_doors(pre_rev):
    print()
    print("B. command doors (image {}, container {})".format(IMAGE, CONTAINER))
    post_doc = doc_of(pkg_text())
    pre_doc = doc_of(pkg_text(pre_rev))
    # Outside the repo: a door must not dirty the tree it is proving.
    probe_dir = tempfile.mkdtemp(prefix="siteprofile-door-")
    cfg_path, verbs = write_probe_config(post_doc, probe_dir)
    print("   probe config: {} ({} commands)".format(cfg_path, len(verbs)))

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
    if not ha.wait_up():
        sys.exit("probe container never answered on port {}".format(PORT))
    with open(os.path.join(probe_dir, "nc"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(STUB)
    docker("cp", os.path.join(probe_dir, "nc").replace(os.sep, "/"),
           "{}:/usr/local/bin/nc".format(CONTAINER))
    exec_sh("chmod +x /usr/local/bin/nc; : > /config/probe.log; : > /config/refuse_host; "
            "echo 0 > /config/stub_rc")

    ha.onboard()
    st, body = ha.login()
    if st != 200:
        sys.exit("probe login failed: {} {}".format(st, body[:300]))
    time.sleep(4)

    # ---- D0: the site sensor derives the site, and holds the last one -----
    def read_site():
        site = ha.state("sensor.avalon_site")
        prof = ha.state("sensor.avalon_site_profile")
        return site, prof.get("attributes", {})

    def set_addr(addr, reset=False):
        if reset:
            ha.set_state("sensor.avalon_site", "unknown")
            time.sleep(0.5)
        ha.set_state("sensor.avalon_host_addr", addr)
        time.sleep(1.5)

    readings = []
    expectations = [("192.168.1.137", "garage"), ("192.168.22.37", "bedroom"),
                    ("172.30.32.1", "unknown"), ("unavailable", "unknown")]
    for addr, expect in expectations:
        set_addr(addr, reset=True)
        site, attrs = read_site()
        readings.append((addr, site["state"], site["attributes"].get("raw_addr"),
                         attrs.get("miner_host"), attrs.get("stop_targets")))
        print("   addr {:<15} -> site {!r} (expect {!r}) raw_addr={!r} miner_host={!r} "
              "stop_targets={!r}".format(addr, site["state"], expect,
                                         site["attributes"].get("raw_addr"),
                                         attrs.get("miner_host"), attrs.get("stop_targets")))
    derived = [r[1] for r in readings] == ["garage", "bedroom", "unknown", "unknown"]
    door("D0a", "site sensor derives garage / bedroom / unknown from the address",
         derived, "reads {}".format([(r[0], r[1]) for r in readings]))

    set_addr("192.168.1.137")
    set_addr("unavailable")
    held = read_site()[0]["state"]
    door("D0b", "an unreadable address does not overwrite a known site (hold last known)",
         held == "garage", "garage, then an unreadable address -> site {!r}".format(held))

    # audit 3 (28/11): a READABLE address that is neither house is not "unreadable" -
    # it is `unknown`, and it does not keep the last site.
    set_addr("192.168.1.137")
    set_addr("172.30.32.1")
    foreign = read_site()[0]["state"]
    door("D0c", "a readable foreign address after garage gives unknown, not the held garage",
         foreign == "unknown", "garage, then 172.30.32.1 -> site {!r}".format(foreign))

    # ---- D5: the solar toggle follows the site (audit 5) ------------------
    def solar_toggle():
        time.sleep(2.5)
        return ha.state("input_boolean.avalon_auto_solar").get("state")

    set_addr("192.168.1.137")
    at_garage = solar_toggle()
    set_addr("192.168.22.37")
    at_bedroom = solar_toggle()
    set_addr("172.30.32.1")
    at_foreign = solar_toggle()
    set_addr("192.168.1.137")
    back_garage = solar_toggle()
    door("D5", "auto_solar follows the house table: garage on, bedroom off, unknown leaves it",
         (at_garage, at_bedroom, at_foreign, back_garage) == ("on", "off", "off", "on"),
         "garage {!r}, bedroom {!r}, foreign {!r}, garage again {!r}".format(
             at_garage, at_bedroom, at_foreign, back_garage))

    # ---- command resolution ---------------------------------------------
    def run_verb(svc, accept=True, refuse=""):
        before = int(exec_sh("wc -l < /config/home-assistant.log").strip() or 0)
        exec_sh(": > /config/probe.log; echo {} > /config/stub_rc; printf '%s' '{}' "
                "> /config/refuse_host".format(0 if accept else 1, refuse))
        st, body = ha.call(svc)
        time.sleep(0.4)
        wire = exec_sh("cat /config/probe.log").replace("\r\n", "\n").strip()
        new = exec_sh("tail -n +{} /config/home-assistant.log".format(before + 1))
        # HA logs "return code: N" only when N is non-zero - a clean command logs
        # nothing, so the log cannot report success. The stub writes "RC: n" on
        # every call it sees: that is the success-side signal. A stop loops over
        # both houses and exits 0 if either answered, so aggregate with min(); a
        # start that refuses for want of a host never reaches the stub (exit 3)
        # and falls back to the HA log. No line from either source stays None.
        stub_rcs = [int(n) for n in re.findall(r"(?m)^RC: (\d+)$", wire)]
        m = re.search(r"return code: (\d+)", new)
        if stub_rcs:
            rc = min(stub_rcs)
        elif m:
            rc = int(m.group(1))
        else:
            rc = None
        return {"http": st, "rc": rc, "wire": wire,
                "err": new.strip()[:200]}

    def run_pre(verb):
        script = os.path.join(probe_dir, "p0.sh")
        with open(script, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("#!/bin/bash\n" + pre_doc["shell_command"][verb] + "\n")
        docker("cp", script.replace(os.sep, "/"), "{}:/config/p0.sh".format(CONTAINER))
        exec_sh(": > /config/probe.log; echo 0 > /config/stub_rc; : > /config/refuse_host")
        out = exec_sh("bash /config/p0.sh; echo EXIT=$?")
        wire = exec_sh("cat /config/probe.log").replace("\r\n", "\n").strip()
        return wire, out

    def norm(text):
        return re.sub(r"1:\d{10}", "1:<TS>", text)

    # ---- D1d: garage wire bytes == main's literal ------------------------
    set_addr("192.168.1.137")
    parity = []
    for verb in ALL_VERBS:
        pre_wire, out = run_pre(verb)
        got = run_verb(verb)
        same = norm(pre_wire) == norm(got["wire"]) and got["rc"] == 0
        parity.append((verb, same))
        print("   {}: main {!r} | built {!r} | same {} (built rc {})".format(
            verb, norm(pre_wire), norm(got["wire"]), same, got["rc"]))
    door("D1d", "garage: all 7 commands put the same bytes on the wire as main",
         all(ok for _, ok in parity), "per verb {}".format(parity))

    # ---- D2b: bedroom targets the bedroom actuator -----------------------
    set_addr("192.168.22.37")
    bedroom_ok = []
    for verb in ALL_VERBS:
        got = run_verb(verb)
        targets = re.findall(r"\[(192\.168\.[0-9.]+)\]", got["wire"])
        bedroom_ok.append((verb, targets))
    door("D2b", "bedroom: every command targets 192.168.22.115 and nothing else",
         all(t == ["192.168.22.115"] for _, t in bedroom_ok),
         "targets {}".format(bedroom_ok))

    def render_cmd(src, profile):
        """The shipped command string, rendered for one profile - door 3's raw line."""
        env = Environment(keep_trailing_newline=True)
        env.filters["bool"] = _ha_bool
        env.globals.update(state_attr=lambda e, a, default=None: profile.get(a, default))
        return env.from_string(src).render()

    unknown_profile = {"miner_host": "", "stop_targets": "192.168.1.130 192.168.22.115"}
    rendered_starts = {v: render_cmd(post_doc["shell_command"][v], unknown_profile)
                       for v in START_VERBS}
    rendered_stop = render_cmd(post_doc["shell_command"]["avalon_off"], unknown_profile)
    for verb, line in rendered_starts.items():
        print("   unknown rendered {}: {}".format(verb, line))
    print("   unknown rendered avalon_off: {}".format(rendered_stop))

    # ---- D3b: unknown -- starts refuse, stops try both -------------------
    # reset=True models a boot with no readable address and no stored site; a
    # later unreadable read with a known site holds it (door D0b), a foreign one does not (D0c).
    set_addr("172.30.32.1", reset=True)
    starts = {}
    for verb in START_VERBS:
        starts[verb] = run_verb(verb)
        print("   unknown {}: rc {} wire {!r}".format(verb, starts[verb]["rc"],
                                                      starts[verb]["wire"]))
    no_wire = all(s["wire"] == "" for s in starts.values())
    refused = all(s["rc"] == 3 for s in starts.values())
    one = run_verb("avalon_off", accept=True, refuse="192.168.1.130")
    none = run_verb("avalon_off", accept=False)
    hits_one = re.findall(r"\[(192\.168\.[0-9.]+)\]", one["wire"])
    hits_none = re.findall(r"\[(192\.168\.[0-9.]+)\]", none["wire"])
    print("   unknown avalon_off (garage refuses, bedroom answers): rc {} targets {}".format(
        one["rc"], hits_one))
    print("   unknown avalon_off (both refuse): rc {} targets {}".format(none["rc"], hits_none))
    empty_slot = all('h=""' in line for line in rendered_starts.values())
    door("D3b", "unknown: 5 start commands render an empty host, exit 3 with nothing on "
                "the wire; stops try both houses, exit 0 if one answered and non-zero "
                "if none did",
         no_wire and refused and empty_slot
         and hits_one == ["192.168.1.130", "192.168.22.115"] and one["rc"] == 0
         and hits_none == ["192.168.1.130", "192.168.22.115"] and none["rc"] == 1,
         "start rc/wire {} ; stop one-answers rc {} targets {} ; none-answers rc {} targets {}".format(
             [(v, s["rc"], s["wire"]) for v, s in starts.items()], one["rc"], hits_one,
             none["rc"], hits_none))

    # ---- D3c: profile absent -- a stop must still reach a house ----------
    # Chad's round-1 finding: with the profile entity missing or unavailable the
    # loop ran over nothing, rc stayed 1 and neither house was reached. The
    # fallback duplicates the unknown row's host pair on purpose: it is the only
    # place a stop can find a host when the table itself is gone.
    absent_stop = render_cmd(post_doc["shell_command"]["avalon_off"], {})
    absent_lcd = render_cmd(post_doc["shell_command"]["avalon_lcd_off"], {})
    for verb, line in (("avalon_off", absent_stop), ("avalon_lcd_off", absent_lcd)):
        print("   absent rendered {}: {}".format(verb, line))
    ha.req("POST", "/api/states/sensor.avalon_site_profile",
           {"state": "unavailable", "attributes": {}})
    time.sleep(0.8)
    gone = ha.state("sensor.avalon_site_profile")
    one_gone = run_verb("avalon_off", accept=True, refuse="192.168.1.130")
    none_gone = run_verb("avalon_lcd_off", accept=False)
    hits_one_gone = re.findall(r"\[(192\.168\.[0-9.]+)\]", one_gone["wire"])
    hits_none_gone = re.findall(r"\[(192\.168\.[0-9.]+)\]", none_gone["wire"])
    still_gone = ha.state("sensor.avalon_site_profile")["state"]
    print("   absent profile state {!r} stop_targets {!r}".format(
        gone["state"], gone["attributes"].get("stop_targets")))
    print("   absent avalon_off (garage refuses, bedroom answers): rc {} targets {}".format(
        one_gone["rc"], hits_one_gone))
    print("   absent avalon_lcd_off (both refuse): rc {} targets {}".format(
        none_gone["rc"], hits_none_gone))
    pair = "192.168.1.130 192.168.22.115"
    in_both = absent_stop.count(pair) == 1 and absent_lcd.count(pair) == 1
    door("D3c", "profile absent: both stop verbs still try both houses, exit 0 if one "
                "answered and non-zero if none did",
         in_both and gone["state"] == "unavailable" and still_gone == "unavailable"
         and hits_one_gone == ["192.168.1.130", "192.168.22.115"] and one_gone["rc"] == 0
         and hits_none_gone == ["192.168.1.130", "192.168.22.115"] and none_gone["rc"] == 1,
         "fallback rendered in both verbs {}; profile read {!r} then {!r}; stop one-answers "
         "rc {} targets {}; lcd_off both-refuse rc {} targets {}".format(
             in_both, gone["state"], still_gone, one_gone["rc"], hits_one_gone,
             none_gone["rc"], hits_none_gone))

    docker("rm", "-f", CONTAINER, check=False)
    docker("volume", "rm", "-f", VOLUME, check=False)
    shutil.rmtree(probe_dir, ignore_errors=True)
    print("   container {}, volume {} and probe dir removed".format(CONTAINER, VOLUME))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pre", default=PRE_REV)
    ap.add_argument("--no-container", action="store_true")
    args = ap.parse_args()

    print("Avalon site-profile door")
    print("  package: {}".format(PKG))
    print()
    chain_doors(args.pre)
    if not args.no_container:
        container_doors(args.pre)
    return summary()


if __name__ == "__main__":
    sys.exit(main())
