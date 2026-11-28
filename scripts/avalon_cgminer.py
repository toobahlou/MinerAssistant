#!/usr/bin/env python3
"""
Avalon Mini 3 — CGMiner API Stats  (v3)
Queries the miner via CGMiner API and outputs JSON for HA command_line sensor.

Commands used:
  {"command":"summary"}  → hashrate (5m rolling avg), uptime, shares
  {"command":"stats"}    → chip temps, power, fan, frequency, mode, efficiency

Designed for: Canaan Avalon Mini 3, CGMiner 4.11.1, API 3.7

CONFIG: the miner address is argv[1]. The command_line sensor in
configuration.yaml passes sensor.avalon_site_profile `miner_host`, the same
table the shell_command verbs read, so the reader and the commands can never
point at different miners. No argument (site unknown) = error, no connection.

VERSION HISTORY
  v1: initial implementation. Single `online` flag tied to socket-open.
  v2: split api_reachable from online. api_reachable = daemon responds.
      online = actually hashing (MHS 5m > 1 OR GHSmm > 5).
      Paired with dashboard v18 ("stop lying about miner state") and
      YAML v6.2 restart watchdog (re-asserts softon when conditions are
      met but power is zero).
  v3: AND a power_w gate into `online`. v2's hashrate-only check failed
      on softoff because MHS 5m is a 5-minute rolling average — it stays
      above 1 TH/s for ~5 minutes after the chips actually stop. During
      that window, power_w had already dropped to ~2W (controller-board
      idle), so `online=true` was a lie. The dashboard rendered ghost
      hashrate, real power, and a meaningless efficiency derived from
      dividing them. Power is instant truth; hashrate is lagged.
"""

import json
import re
import socket
import sys
from datetime import datetime

MINER_PORT = 4028
TIMEOUT = 3

# Power threshold (watts) above which the miner is considered actively
# drawing real load. Sits comfortably above controller-board idle (~2-5W)
# and well below the lowest active-mining mode (night mode ~425W). Used
# as a gate on `online` to defeat the stale-MHS-5m problem on softoff.
ONLINE_POWER_THRESHOLD_W = 50


def query_cgminer(host, command):
    """Send a JSON command to CGMiner and return parsed JSON response."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(TIMEOUT)
        s.connect((host, MINER_PORT))
        s.sendall(json.dumps({"command": command}).encode() + b"\n")

        # Read all data (response can be large, especially stats)
        chunks = []
        while True:
            try:
                chunk = s.recv(8192)
                if not chunk:
                    break
                chunks.append(chunk)
            except socket.timeout:
                break
        s.close()

        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        # CGMiner sometimes appends a null byte
        raw = raw.rstrip("\x00")

        return json.loads(raw)
    except Exception as e:
        return {"error": str(e)}


def parse_mm_id(mm_string):
    """
    Parse the MM ID0 string from stats response.
    Format: 'Key1[value1] Key2[value2] Key3[v1 v2 v3] ...'
    Returns dict of key -> value (string).
    """
    result = {}
    # Match Key[...] patterns, handling nested spaces in values like PS[0 1213 2112 36 760 2110 817]
    for match in re.finditer(r'(\w+)\[([^\]]*)\]', mm_string):
        result[match.group(1)] = match.group(2)
    return result


def safe_float(val, default=0.0):
    try:
        # Strip non-numeric suffixes like % from "84%"
        cleaned = re.sub(r'[^0-9.\-]', '', str(val))
        return float(cleaned) if cleaned else default
    except (ValueError, TypeError):
        return default


def main():
    # argv[1] = miner address from the site table. Empty or missing = site not
    # known: report an error and open no connection.
    host = sys.argv[1].strip() if len(sys.argv) > 1 else ""

    # Query both endpoints
    no_host = {"error": "no miner host"}
    summary_resp = query_cgminer(host, "summary") if host else no_host
    stats_resp = query_cgminer(host, "stats") if host else no_host

    result = {
        "hashrate_ths": 0,
        "hashrate_5m_ths": 0,
        "chip_temp": 0,
        "inlet_temp": 0,
        "outlet_temp": 0,
        "board_temp": 0,
        "max_temp": 0,
        "target_temp": 0,
        "fan_rpm": 0,
        "fan_pct": 0,
        "power_w": 0,
        "efficiency_wth": 0,
        "frequency": 0,
        "work_mode": 0,
        "lcd_onoff": 0,
        "uptime_s": 0,
        "accepted": 0,
        "rejected": 0,
        "api_reachable": False,
        "online": False,
        "last_updated": datetime.now().isoformat(),
        "error": None,
    }

    # --- Parse summary ---
    if "error" in summary_resp:
        result["error"] = summary_resp["error"]
        print(json.dumps(result))
        return

    try:
        summary = summary_resp.get("SUMMARY", [{}])[0]
        # MHS 5m is the rolling 5-minute average in MH/s → convert to TH/s
        mhs_5m = summary.get("MHS 5m", 0)
        result["hashrate_5m_ths"] = round(mhs_5m / 1_000_000, 2)
        result["uptime_s"] = summary.get("Elapsed", 0)
        result["accepted"] = summary.get("Accepted", 0)
        result["rejected"] = summary.get("Rejected", 0)
        # Summary parsed → cgminer API daemon is responding on the network.
        # This does NOT mean the miner is actually hashing — see `online` below.
        result["api_reachable"] = True
    except Exception as e:
        result["error"] = f"Summary parse error: {e}"

    # --- Parse stats (MM ID0 string) ---
    try:
        if "error" in stats_resp:
            raise ValueError(stats_resp["error"])
        stats_list = stats_resp.get("STATS", [])
        mm_string = ""
        for stat in stats_list:
            # Find the AVALON stats entry with MM ID0
            if "MM ID0" in stat:
                mm_string = stat["MM ID0"]
                break

        if mm_string:
            mm = parse_mm_id(mm_string)

            # Hashrate from GHSmm (instantaneous, in GH/s → TH/s)
            result["hashrate_ths"] = round(safe_float(mm.get("GHSmm", 0)) / 1000, 2)

            # Temperatures
            result["chip_temp"] = int(safe_float(mm.get("TAvg", 0)))
            result["inlet_temp"] = int(safe_float(mm.get("ITemp", 0)))
            result["outlet_temp"] = int(safe_float(mm.get("OTemp", 0)))
            result["board_temp"] = int(safe_float(mm.get("HBTemp", 0)))
            result["max_temp"] = int(safe_float(mm.get("TMax", 0)))
            result["target_temp"] = int(safe_float(mm.get("TarT", 0)))

            # Fan
            result["fan_rpm"] = int(safe_float(mm.get("Fan1", 0)))
            result["fan_pct"] = int(safe_float(mm.get("FanR", 0)))

            # Power — PS array: last value appears to be total watts
            # Missing, empty or non-numeric is an error, not 0 W: a real 0 parses.
            ps_vals = mm.get("PS", "").strip().split()
            try:
                ps_total = float(ps_vals[-1])
            except (IndexError, ValueError):
                raise ValueError("MM ID0 gave no numeric PS total")
            result["power_w"] = int(ps_total)

            # Frequency
            result["frequency"] = round(safe_float(mm.get("Freq", 0)), 1)

            # Work mode: 0=Heating, 1=Mining, 2=Night
            work_mode_val = mm.get("WORKMODE", "")
            if not work_mode_val:
                # Sometimes in a different location in the string
                wm_match = re.search(r'WORKMODE\[(\d+)\]', mm_string)
                if wm_match:
                    work_mode_val = wm_match.group(1)
            result["work_mode"] = int(safe_float(work_mode_val))

            # LCD screen state: 1 = on, 0 = off. Surfaced so the dashboard can
            # show real screen state and offer a manual on/off toggle that stays
            # honest across reboots (firmware default is on). See YAML v6.11 /
            # shell_command.avalon_lcd_off|on (ascset|0,lcd,0:0 / 0:1).
            result["lcd_onoff"] = int(safe_float(mm.get("LcdOnoff", 0)))

            # Efficiency (W/TH) — calculated from power and instantaneous hashrate
            if result["hashrate_ths"] > 0 and result["power_w"] > 0:
                result["efficiency_wth"] = round(
                    result["power_w"] / result["hashrate_ths"], 2
                )
        else:
            raise ValueError("no MM ID0 in stats reply")

    except Exception as e:
        result["error"] = f"Stats parse error: {e}"

    # Format uptime as human-readable
    uptime_s = result["uptime_s"]
    days = uptime_s // 86400
    hours = (uptime_s % 86400) // 3600
    result["uptime_str"] = f"{days}d {hours}h"

    # =========================================================================
    # ONLINE = actually hashing AND drawing real power.
    #
    # A miner with a stuck hashboard, dropped pool, or thermal trip will still
    # answer ascset queries — but is producing zero hash. Require real hashrate
    # to call it online.
    #
    # Inputs:
    # - MHS 5m (summary)  : rolling 5-minute avg, stable but slow to BUILD on
    #                       fresh start, AND slow to DECAY on softoff. Use
    #                       > 1 TH/s as the primary signal.
    # - GHSmm (stats)     : instantaneous hashrate. Use > 5 TH/s as fallback
    #                       so a just-booted miner doesn't spend its first
    #                       5 minutes falsely reported as offline.
    # - power_w (stats)   : PSU draw. Instant truth — drops to controller-
    #                       board idle (~2-5W) within seconds of softoff.
    #
    # v3: power_w >= 50W is required IN ADDITION TO the hashrate check.
    # Without it, MHS 5m's slow decay caused a 5-minute window after softoff
    # where the dashboard rendered ghost hashrate at 2W power — visually
    # contradictory and misleading. Power gates the entire decision now.
    # =========================================================================
    if result["api_reachable"]:
        result["online"] = (
            result["power_w"] >= ONLINE_POWER_THRESHOLD_W
            and (
                result["hashrate_5m_ths"] > 1.0
                or result["hashrate_ths"] > 5.0
            )
        )

    print(json.dumps(result))


if __name__ == "__main__":
    main()
