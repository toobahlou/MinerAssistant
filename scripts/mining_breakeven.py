#!/usr/bin/env python3
"""
Bitcoin Network Data Fetcher  (v2)
Fetches BTC/AUD price (CoinGecko) and network hashrate (mempool.space).

MODES
  (default)   Read the cache file and emit JSON. NO network calls. Fast.
              Used by the command_line sensor on every poll.
  --fetch     Hit CoinGecko + mempool.space (with short internal retries),
              update the cache file, emit JSON. Used by the daily midnight
              automation (avalon_daily_breakeven_pull) and the manual
              "Refresh Breakeven Now" button.

v2 RATIONALE
  Pre-v2 this script hit both APIs on every command_line poll — every
  5 minutes, 288×/day. Breakeven only needs to move once a day: BTC price
  and network difficulty barely shift hour to hour, and the system is not
  fine-tuning to-the-minute profitability (the miner isn't being sold off
  continuously — it's a heater that also earns). So fetching is now a
  once-daily job at midnight. The command_line sensor just mirrors the
  cache file on each poll; the automation does the single real fetch.

  --fetch does up to FETCH_RETRIES attempts per API within one invocation
  (short gaps, fits inside HA's ~60s shell_command budget). The midnight
  automation wraps this in an OUTER retry loop (re-invokes up to 10× over
  ~10 min) so a null first response doesn't leave us without data.

  last_fetch_iso is stamped ONLY when BOTH APIs succeed in the same run —
  so the health-check "last good pull" timestamp is honest. Partial
  successes still update their half of the cache but don't reset the clock.
"""

import json
import os
import sys
import time
from datetime import datetime

_DEBUG = os.environ.get("DEBUG", "").lower() in ("1", "true", "yes")


def debug(msg):
    if _DEBUG:
        sys.stderr.write(msg + "\n")


try:
    import requests
except ImportError:
    print(json.dumps({"btc_price_aud": 0, "error": "requests not installed"}))
    sys.exit(0)

COINGECKO_URL = "https://api.coingecko.com/api/v3/simple/price"
HASHRATE_URL = "https://mempool.space/api/v1/mining/hashrate/1d"
HTTP_TIMEOUT = 8
CACHE_FILE = "/config/scripts/.breakeven_cache.json"

# --fetch internal retry: attempts per API, gap between them. Kept short so
# one --fetch invocation stays inside HA's shell_command timeout (~60s).
FETCH_RETRIES = 3
FETCH_RETRY_GAP = 5


def load_cache():
    try:
        if os.path.exists(CACHE_FILE):
            with open(CACHE_FILE, "r") as f:
                return json.load(f)
    except Exception as e:
        debug(f"BREAKEVEN DEBUG cache read failed: {e}")
    return {}


def save_cache(data):
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(data, f)
    except Exception as e:
        debug(f"BREAKEVEN DEBUG cache write failed: {e}")


def fetch_btc_aud():
    """Return BTC price in AUD as float, or None after exhausting retries."""
    for attempt in range(1, FETCH_RETRIES + 1):
        try:
            debug(f"BREAKEVEN DEBUG CoinGecko attempt {attempt}/{FETCH_RETRIES}")
            resp = requests.get(
                COINGECKO_URL,
                params={"ids": "bitcoin", "vs_currencies": "aud"},
                timeout=HTTP_TIMEOUT,
            )
            resp.raise_for_status()
            val = float(resp.json()["bitcoin"]["aud"])
            if val > 0:
                debug(f"BREAKEVEN DEBUG CoinGecko OK: btc_aud={val}")
                return val
        except Exception as e:
            debug(f"BREAKEVEN DEBUG CoinGecko attempt {attempt} failed: {e}")
        if attempt < FETCH_RETRIES:
            time.sleep(FETCH_RETRY_GAP)
    return None


def fetch_network_ths():
    """Return network hashrate in TH/s as float, or None after retries."""
    for attempt in range(1, FETCH_RETRIES + 1):
        try:
            debug(f"BREAKEVEN DEBUG mempool attempt {attempt}/{FETCH_RETRIES}")
            resp = requests.get(HASHRATE_URL, timeout=HTTP_TIMEOUT)
            resp.raise_for_status()
            network_hash_hs = resp.json()["currentHashrate"]
            val = network_hash_hs / 1e12
            if val > 0:
                debug(f"BREAKEVEN DEBUG mempool OK: network_ths={val}")
                return val
        except Exception as e:
            debug(f"BREAKEVEN DEBUG mempool attempt {attempt} failed: {e}")
        if attempt < FETCH_RETRIES:
            time.sleep(FETCH_RETRY_GAP)
    return None


def do_fetch():
    """Hit both APIs, update cache, return the cache dict."""
    cache = load_cache()

    btc = fetch_btc_aud()
    ths = fetch_network_ths()

    coingecko_ok = btc is not None
    mempool_ok = ths is not None

    if coingecko_ok:
        cache["btc_aud"] = btc
    if mempool_ok:
        cache["network_ths"] = ths

    cache["coingecko_ok"] = coingecko_ok
    cache["mempool_ok"] = mempool_ok

    # Only stamp the clock on a COMPLETE pull — keeps the health-check
    # "last good pull" honest. A partial success updates its half of the
    # cache but the automation will keep retrying for a full one.
    if coingecko_ok and mempool_ok:
        cache["last_fetch_iso"] = datetime.now().isoformat(timespec="seconds")

    save_cache(cache)
    return cache


def data_age_hours(last_iso):
    """Hours since the last complete pull, or -1 if never."""
    if not last_iso:
        return -1
    try:
        then = datetime.fromisoformat(last_iso)
        return round((datetime.now() - then).total_seconds() / 3600, 1)
    except Exception:
        return -1


def emit(cache):
    """Print the JSON the HA command_line sensor consumes."""
    btc = cache.get("btc_aud")
    ths = cache.get("network_ths")
    last_iso = cache.get("last_fetch_iso")

    if btc and ths:
        result = {
            "btc_price_aud": round(btc, 0),
            "network_hashrate_eh": round(ths / 1e6, 1),
            "coingecko_ok": bool(cache.get("coingecko_ok", False)),
            "mempool_ok": bool(cache.get("mempool_ok", False)),
            "last_fetch_iso": last_iso or "never",
            "data_age_hours": data_age_hours(last_iso),
        }
    else:
        result = {
            "btc_price_aud": 0,
            "network_hashrate_eh": 0,
            "coingecko_ok": False,
            "mempool_ok": False,
            "last_fetch_iso": last_iso or "never",
            "data_age_hours": data_age_hours(last_iso),
            "error": "No data available",
        }

    debug(f"BREAKEVEN DEBUG result: {json.dumps(result)}")
    print(json.dumps(result))


def main():
    if "--fetch" in sys.argv:
        debug("BREAKEVEN DEBUG mode=fetch")
        cache = do_fetch()
    else:
        debug("BREAKEVEN DEBUG mode=read-cache")
        cache = load_cache()
    emit(cache)


if __name__ == "__main__":
    main()
