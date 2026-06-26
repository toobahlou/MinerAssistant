# Avalon Mini 3 — Solar Mining + Bedroom Heating Controller

A [Home Assistant](https://www.home-assistant.io/) control system that runs a **Canaan Avalon Mini 3** Bitcoin miner as a price-aware, solar-aware **bedroom heater**. The miner is an ~810 W space heater that happens to earn sats; Home Assistant decides *when* and *how hard* to run it based on bedroom temperature, wholesale electricity price, solar export, and mining breakeven — then keeps the bedroom warm overnight without lighting up the room or burning money during price spikes.

---

## Contents

- [What this is](#what-this-is)
- [How it works](#how-it-works)
- [Hardware](#hardware)
- [Repository layout](#repository-layout)
- [The decision engine](#the-decision-engine)
- [Operating states](#operating-states)
- [Features](#features)
- [Dashboard](#dashboard)
- [Setup &amp; deployment](#setup--deployment)
- [Configuration reference](#configuration-reference)
- [CGMiner API notes](#cgminer-api-notes-hard-won)
- [Safety](#safety)
- [Versioning](#versioning)
- [Provenance](#provenance)

---

## What this is

A single-miner heat-and-mine controller. The Avalon Mini 3 has three firmware work modes — **Heating (0)**, **Mining/810 W (1)**, and **Night/425 W (2)** — and Home Assistant drives it between them (and on/off) according to a single-source-of-truth state machine.

The design goal: **warm bedroom overnight, lowest possible running cost, zero recurring software cost, fully self-hosted.** No cloud dependency beyond the wholesale price feed and two read-only public APIs for breakeven.

## How it works

The whole system hangs off one entity: **`sensor.mining_state`**, a first-match-wins priority chain. It is the *single source of truth*. Everything else — the physical miner commands, the dashboard, the watchdogs — reads from it rather than re-deciding anything.

```
inputs (temp, price, solar, breakeven, toggles)
        │
        ▼
sensor.mining_state   ◄── the SSOT priority chain
        │
        ├──► binary_sensor.mining_conditions_met   (is the state "active"?)
        ├──► sensor.mining_target_mode             (which work mode to set)
        │
        ▼
automations  ──►  shell_command (ascset over netcat)  ──►  Avalon Mini 3
        │
        ▼
React dashboard (renders the live chain; never re-derives state)
```

## Hardware

| Component | Detail |
|---|---|
| **Miner** | Canaan Avalon Mini 3 · CGMiner 4.11.1 · API 3.7 · firmware `Mini3-25022401` |
| **Miner network** | `192.168.22.115` · CGMiner API TCP `4028` |
| **Controller** | Home Assistant Green (HAOS) · `192.168.22.118` |
| **Solar** | 6.9 kW Enphase (Envoy) — optional, toggleable per site |
| **Battery** | Tesla Powerwall 3 |
| **Tariff** | Amber Electric (30-minute wholesale spot, with spike forecast) |
| **Heated space** | Single bedroom; temperature sensor + setpoint |

> The miner power figures (≈810 W boost / ≈425 W night) and thermal output assume the Mini 3. Other Avalon models in the same firmware family (Nano 3s, Q) share most of the API but **not** all commands — see [CGMiner API notes](#cgminer-api-notes-hard-won).

## Repository layout

```
.
├── README.md
├── configuration.yaml                  # HA: command_line sensors + recorder (relevant excerpt)
├── packages/
│   └── avalon_solar_mining.yaml         # the system — state machine, helpers, automations (v6.11)
├── scripts/
│   ├── avalon_cgminer.py               # CGMiner API → JSON for the HA command_line sensor (v3)
│   └── mining_breakeven.py             # BTC price + network hashrate fetcher, file-cached (v2)
└── www/
    └── mining-dashboard/
        ├── dashboard-v32.html          # the React dashboard (versioned source)
        └── index.html                  # deployed copy of the current dashboard
```

The bulk of the logic lives in **`packages/avalon_solar_mining.yaml`**. `configuration.yaml` is intentionally thin — it only wires up the two `command_line` sensors and the recorder include list; everything else is in the package.

## The decision engine

`sensor.mining_state` evaluates a priority chain top-to-bottom and stops at the first match. Precedence, highest first:

1. **All master toggles off** → `standby`
2. **Inputs unavailable** (stale/missing temp or price) → `standby` *(fail safe, never mine blind)*
3. **Price spike now, or price ≥ hard ceiling** (30c live / 25c if the price feed is stale) → `emergency`
4. **Room too hot** (≥ overheat ceiling) → `emergency_hot` *(also cancels an active boost)*
5. **Negative price** → `negative_mining` *(paid to consume)*
6. **Manual heat boost** (`auto_heating` on + `boost_now` pressed) → `heating_boost` (810 W)
7. **Automatic heating** (thermostat + within window + under heat price cap) → `heating_boost` / `heating_hold`
8. **Solar mining** (excess solar export) → `solar_mining` / `solar_spike_guard` / `solar_night`
9. **Grid mining** (profitable vs breakeven) → `grid_mining` / `night_grid_mining`
10. Otherwise → `standby`

Two ceilings exist and are easy to confuse:

- **Hard spike ceiling (~30c)** — a top-level refusal that blocks *everything*, including a manual boost.
- **Heat price cap (`heating_price_ceiling_c`, ~24c)** — gates only the *automatic* heating tiers. A deliberate **manual boost ignores it** (that is the point of a manual override); the boost is still subject to the 30c hard ceiling.

The package publishes pre-evaluated JSON so the dashboard renders the chain directly rather than re-computing it — keeping the two halves of the system honest about what's actually happening.

## Operating states

| Dashboard label | State | Work mode | Notes |
|---|---|---|---|
| Emergency | `emergency` | off | price spike / hard ceiling |
| Room Hot | `emergency_hot` | off | overheat cut-out, cancels boost |
| Negative $ | `negative_mining` | 810 W | negative wholesale price |
| Heat Boost | `heating_boost` | 810 W | manual or thermostat boost |
| Heat Hold | `heating_hold` | 425 W | thermostat maintenance |
| Solar Mining / Guard / Night | `solar_*` | 810/425 W | runs on excess solar |
| Grid Mining / Night | `grid_mining`, `night_grid_mining` | 810/425 W | profitable vs breakeven |
| Standby (Cloud / Night) | `standby_*` | off | nothing to do |

## Features

- **Three master toggles** — `auto_mining`, `auto_heating`, `auto_solar`. The solar toggle lets the Enphase integration stay installed but dormant at non-solar sites (no reinstall churn on a location move).
- **Manual heat boost** — a 45-minute one-tap boost to 810 W from the dashboard. Powers the miner on **immediately** (no anti-flap wait) when pressed, while still respecting the hard price ceiling and overheat cut-out.
- **Display (LCD) control** — the Mini's front screen is bright in a dark bedroom. A "Display" preference blanks it and an automation **re-applies the preference on every wake-from-standby** (the firmware resets the screen to on each time it wakes), so it stays dark without a nightly tap.
- **Breakeven** — daily pull of BTC/AUD (CoinGecko) and network hashrate (mempool.space), file-cached so the per-poll sensor never hits the network.
- **Live-or-cached SSOTs** — bedroom temp and Amber price each resolve live-vs-cached once and expose staleness metadata, so no downstream layer does its own fallback.
- **Watchdogs** — restart watchdog (re-asserts `softon` if power reads zero while conditions are met), safety-net shutdown, loss-prevention check on raw numbers, and a boot-time state check.
- **Self-reporting versions** — both the package (`yaml_version`) and the dashboard (`DASHBOARD_VERSION`) surface their version in the header, so you can see at a glance which halves are actually deployed.

## Dashboard

A single-file React app (in-browser Babel, no build step) served from HA's `www/`. Dark thermal-gradient theme. Shows live hashrate / power / efficiency, Amber price, mining-hours donut, bedroom temperature with setpoint, and a 24-hour solar/price/breakeven/power overlay with a state band that colours each interval by the mining decision that was active.

- **Main page:** the at-a-glance numbers, the chart, and **Heat Boost** (the one day-to-day action).
- **Settings tab:** the three master toggles, the **Display** toggle, and the tunable thresholds (sliders backed by `input_number` helpers).
- **System Health:** API reachability, data freshness, and SSOT sanity checks.

## Setup &amp; deployment

**Prerequisites:** Home Assistant with `packages` enabled, the SSH/Terminal add-on, `python3` + `requests` available to the `command_line` sensors, and `nc` (netcat) for the shell commands. An Amber Electric integration (or equivalent price sensor) and, optionally, an Enphase integration.

**Deploy order matters** — backend before dashboard, so the dashboard has data and services to call:

1. `scripts/avalon_cgminer.py` → `/config/scripts/`
2. `scripts/mining_breakeven.py` → `/config/scripts/`
3. `configuration.yaml` → merge the `command_line` + `recorder` blocks into `/config/configuration.yaml`
4. `packages/avalon_solar_mining.yaml` → `/config/packages/`
5. **Restart Home Assistant** (`command_line` and config changes need a full restart)
6. `www/mining-dashboard/*` → `/config/www/mining-dashboard/`, then hard-refresh the browser

**Before first run, set these for your environment:**

- **Miner IP** — `MINER_IP` in `avalon_cgminer.py` *and* the matching `nc … 192.168.22.115 4028` targets in the package's `shell_command` block. They must agree.
- **Dashboard token** — the dashboard authenticates to HA with a long-lived access token. **Treat it as a secret.** Generate your own (Profile → Security → Long-lived access tokens) and **do not commit it.** See the `.gitignore` note below.
- **Entity IDs** — solar/price/temp sensor names (e.g. the Envoy production sensor, Amber price entities) match this deployment; rename to yours.

**Recommended `.gitignore`:**

```gitignore
# runtime cache — regenerated by the breakeven script
scripts/.breakeven_cache.json
breakeven_cache.json

# never commit secrets — the dashboard embeds a long-lived HA token
# keep a tokenless template in git and inject the token at deploy time
www/mining-dashboard/index.html
```

> If the dashboard with its embedded token has already been committed, rotate that token in HA — a committed token is a live credential.

## Configuration reference

**Command-line sensors** (`configuration.yaml`)

| Sensor | Source | Poll |
|---|---|---|
| `sensor.avalon_miner_stats` | `avalon_cgminer.py` (CGMiner API) | 10 s |
| `sensor.bitcoin_network` | `mining_breakeven.py` (reads cache) | 30 min |

**Key helpers**

| Entity | Purpose |
|---|---|
| `input_boolean.avalon_auto_mining` / `_heating` / `_solar` | master toggles |
| `input_boolean.avalon_boost_now` | manual heat boost (45-min timer) |
| `input_boolean.avalon_lcd` | Display on/off preference (re-applied on wake) |
| `input_number.heating_target` | bedroom setpoint |
| `input_number.heating_price_ceiling_c` | auto-heat price cap (≈24c) |
| `sensor.mining_state` | **the SSOT priority chain** |
| `binary_sensor.mining_conditions_met` | "is the state active?" — start/stop trigger |
| `sensor.mining_target_mode` | which work mode to apply |

**Tunables** are exposed as sliders in the dashboard Settings tab and persist as `input_number` helpers — no YAML edit needed to retune thresholds.

## CGMiner API notes (hard-won)

The Avalon API is sent as line-delimited commands to TCP `4028`. A few things that cost real debugging time:

**Reading stats — hold the socket open.** A plain `echo … | nc` closes on EOF before the miner replies. Use:

```bash
(echo '{"command":"stats"}'; sleep 3) | nc 192.168.22.115 4028
```

**Setting values** is fire-and-forget and works with a bare `echo … | nc -w 3`.

| Action | Command |
|---|---|
| Work mode | `ascset\|0,workmode,set,N` — `0`=heat, `1`=mine (810 W), `2`=night (425 W) |
| Power on | `ascset\|0,softon,1:<unix_epoch>` |
| Power off | `ascset\|0,softoff,1:<unix_epoch>` |
| **Screen off** | `ascset\|0,lcd,0:0` |
| **Screen on** | `ascset\|0,lcd,0:1` |

**LCD gotchas (Mini 3 specifically):**

- The value is `modularid:state` (colon form, like `softon`/`softoff`). A bare `lcd,0` or `lcd,set,0` returns **`No value passed to lcd`**.
- `ledset` is the **Nano 3s** RGB command and is **rejected by the Mini** (`Unknown option: ledset`). The Mini has an LCD, not an RGB strip.
- The screen off state holds while the miner is *awake* but **resets to on when it wakes from standby** — which is why the controller re-applies the preference on every wake rather than setting it once.

**`online` is computed, not reported.** The system treats the miner as online only when it is drawing real power **and** hashing (`power_w ≥ 50 W` AND `MHS 5m > 1` or `GHSmm > 5`). Power is instant truth; the 5-minute hashrate average lags by ~5 minutes on shutdown, so power gates the decision.

## Safety

- **Overheat cut-out** — above the room ceiling, the miner is forced off (`emergency_hot`) and any active boost is cancelled.
- **Price spike guard** — a hard ceiling refuses all mining/heating during spikes, with a tighter fallback ceiling when the price feed is stale.
- **Watchdogs** — independent checks catch a stuck-on state, a miner that died while "conditions met", and a failed power-on, rather than trusting a single signal.

This controls a ~810 W appliance in a bedroom. Treat thermal and electrical safety as your responsibility; the software guards are belt-and-braces, not a substitute for sensible hardware setup.

## Versioning

Components version independently and announce themselves:

| Component | Version |
|---|---|
| `avalon_solar_mining.yaml` | **v6.11** |
| `dashboard-v32.html` | **v32** |
| `avalon_cgminer.py` | v3 |
| `mining_breakeven.py` | v2 |

Each file carries a changelog header documenting *why* it is shaped the way it is — the reasoning, not just the diff. Keep that habit; this system's behaviour is subtle and the comments are the map.

## Provenance

This project was built iteratively over many AI-assisted sessions (Claude, Grok) across multiple devices, with hardware-in-the-loop testing against the live miner. The Forgejo repository is the consolidation point: one canonical home for code that previously lived scattered across chat logs and downloads.

---

*Self-hosted. No recurring cost. Your keys, your node, your heat.*
