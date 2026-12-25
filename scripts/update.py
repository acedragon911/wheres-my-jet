#!/usr/bin/env python3
"""Fetch live ADS-B data for every jet in jets.json and write data/status.json.

Standard library only. Two timestamps matter and are kept apart:
  observed.time  when the aircraft was last heard (from the aircraft)
  checkedAt      when this script last asked (from us)
"""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER_AGENT = "wheres-my-jet/1.0"

# 72 scheduled runs × 3 batches × at most 2 attempts = 432 adsb.lol requests/day.
BATCH_SIZE = 300
MAX_BATCHES = 3
SOURCES = [
    ("adsb.lol", "https://api.adsb.lol/v2/reg/{regs}"),
    ("adsb.fi", "https://opendata.adsb.fi/api/v2/registration/{regs}"),
]
ROUTE_URL = "https://vrs-standing-data.adsb.lol/routes/{prefix}/{callsign}.json"
REQUEST_DELAY = 1.5      # seconds between requests (adsb.fi asks for <= 1/s)
RETRY_DELAY = 5
MAX_RETRY_AFTER = 30

# Status rules
FRESH = timedelta(minutes=10)         # older than this = the jet is silent
GROUND_GAP = timedelta(hours=3)       # longer gap = it may have flown in between
TAXI_KT = 50
GROUND_KM = 6                         # on-ground position must be this close
GROUND_AGL_FT = 500
APPROACH_KM = 15                      # silent-after-approach inference
APPROACH_AGL_FT = 3500
APPROACH_KT = 230
NEAR_KM = 400                         # "near X" label limit


# ---------------------------------------------------------------- helpers
def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def number(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    return value if ok and math.isfinite(value) else None


def distance_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 12742 * math.asin(min(1.0, math.sqrt(a)))


def bearing(lat1, lon1, lat2, lon2):
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360


def load_airports(path=None):
    with open(path or os.path.join(ROOT, "data", "airports.json"), encoding="utf-8") as f:
        rows = json.load(f)["airports"]
    return [dict(zip(("iata", "icao", "name", "lat", "lon", "elev"), r)) for r in rows]


def nearest_airport(lat, lon, airports):
    best = min(airports, key=lambda a: distance_km(lat, lon, a["lat"], a["lon"]), default=None)
    if best is None:
        return None, None
    return best, distance_km(lat, lon, best["lat"], best["lon"])


def brief(airport):
    return {k: airport[k] for k in ("iata", "name")}


# ---------------------------------------------------------------- observation
def parse_observation(ac, now, source):
    """Turn one API aircraft record into an observation, or None if unusable."""
    lat, lon, age = number(ac.get("lat")), number(ac.get("lon")), number(ac.get("seen_pos"))
    if lat is None or lon is None:
        last = ac.get("lastPosition") or {}
        lat, lon, age = number(last.get("lat")), number(last.get("lon")), number(last.get("seen_pos"))
    if lat is None or lon is None:
        lat = lon = None
        age = None
    if age is None:
        age = number(ac.get("seen"))
    if age is None:
        return None
    alt_raw = ac.get("alt_baro")
    ground = alt_raw == "ground"
    alt = 0 if ground else number(alt_raw)
    if alt is None:
        alt = number(ac.get("alt_geom"))
    if alt is None and lat is None:
        return None
    vrate = number(ac.get("baro_rate"))
    if vrate is None:
        vrate = number(ac.get("geom_rate"))
    gs, track = number(ac.get("gs")), number(ac.get("track"))
    return {
        "time": iso(now - timedelta(seconds=max(0, age))),
        "lat": None if lat is None else round(lat, 4),
        "lon": None if lon is None else round(lon, 4),
        "alt_ft": None if alt is None else int(alt),
        "gs_kt": None if gs is None else int(round(gs)),
        "track": None if track is None else int(round(track)) % 360,
        "vrate": None if vrate is None else int(vrate),
        "ground": ground,
        "callsign": str(ac.get("flight") or "").strip().upper() or None,
        "source": source,
    }


def merge_observation(prev, new):
    """Keep the newer one; ignore timing jitter on an unchanged report."""
    if new is None:
        return prev
    if prev is None:
        return new
    gap = (parse_iso(new["time"]) - parse_iso(prev["time"])).total_seconds()
    same = all(prev.get(k) == new.get(k) for k in ("lat", "lon", "alt_ft", "ground", "callsign"))
    if (same and abs(gap) <= 120) or gap < 0:
        return prev
    return new


# ---------------------------------------------------------------- classification
def classify(obs, now, airports):
    """Return (state, basis, airport). Silence alone never means 'landed'."""
    if obs is None:
        return "unknown", None, None
    fresh = now - parse_iso(obs["time"]) <= FRESH
    airport, km = (None, None)
    if obs["lat"] is not None:
        airport, km = nearest_airport(obs["lat"], obs["lon"], airports)
    alt, gs = obs["alt_ft"], obs["gs_kt"]
    agl = None if alt is None or airport is None else alt - airport["elev"]

    parked = (gs is not None and gs < TAXI_KT and agl is not None
              and agl < GROUND_AGL_FT and km <= GROUND_KM)
    if obs["ground"] or parked:
        return "on_ground", "observed", airport if km is not None and km <= GROUND_KM else None
    if fresh:
        return "airborne", "observed", None

    # Silent: only a low, slow, non-climbing last report next to an airport counts.
    vrate = obs["vrate"]
    if (agl is not None and km <= APPROACH_KM and agl < APPROACH_AGL_FT
            and gs is not None and gs < APPROACH_KT
            and (vrate <= 200 if vrate is not None else gs < 180)):
        return "on_ground", "inferred", airport
    return "last_seen", "observed", None


# ---------------------------------------------------------------- routes
def fetch_json(url, opener=None):
    """GET JSON with one retry. Raises on failure; HTTP 404 is raised untouched."""
    opener = opener or urllib.request.urlopen
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with opener(req, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as err:
            if err.code == 404 or attempt == 2:
                raise
            wait = err.headers.get("Retry-After") if err.headers else None
            wait = int(wait) if wait and wait.isdigit() else RETRY_DELAY
            if wait > MAX_RETRY_AFTER:
                raise
            time.sleep(wait)
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(RETRY_DELAY)


def fetch_route(callsign):
    """List of airport dicts for a callsign, [] if unlisted, None if lookup failed."""
    time.sleep(0.3)
    try:
        data = fetch_json(ROUTE_URL.format(prefix=callsign[:2], callsign=callsign))
        by_icao = {a["icao"]: a for a in data["_airports"]}
        out = []
        for code in data["airport_codes"].split("-"):
            a = by_icao[code]
            out.append({"icao": code, "iata": a.get("iata") or code,
                        "name": a.get("location") or a.get("name"),
                        "lat": float(a["lat"]), "lon": float(a["lon"])})
        return out
    except urllib.error.HTTPError as err:
        return [] if err.code == 404 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def check_route(stops, obs):
    """(origin, destination, None) if plausible for this position, else (None, None, why)."""
    if not stops:
        return None, None, "no route listed for this callsign"
    if len(stops) != 2:
        return None, None, "callsign covers several legs"
    o, d = stops
    if obs["lat"] is None:
        return None, None, "no position to check the listed route against"
    total = distance_km(o["lat"], o["lon"], d["lat"], d["lon"])
    from_o = distance_km(o["lat"], o["lon"], obs["lat"], obs["lon"])
    to_d = distance_km(obs["lat"], obs["lon"], d["lat"], d["lon"])
    if from_o + to_d - total > max(300, 0.25 * total):
        return None, None, "listed route does not fit the position"
    if from_o > 150 and to_d > 150 and obs["track"] is not None:
        off = abs((bearing(obs["lat"], obs["lon"], d["lat"], d["lon"]) - obs["track"] + 180) % 360 - 180)
        if off > (100 if total > 4000 else 70):
            return None, None, "listed route does not fit the heading"
    return o, d, None


def estimate_arrival(obs, dest):
    """Rough arrival from distance and ground speed. An estimate, not a schedule."""
    if obs["lat"] is None or not obs["gs_kt"] or obs["gs_kt"] < 200:
        return None
    hours = distance_km(obs["lat"], obs["lon"], dest["lat"], dest["lon"]) / (obs["gs_kt"] * 1.852)
    eta = parse_iso(obs["time"]) + timedelta(hours=hours, minutes=10)  # approach allowance
    return iso(datetime.fromtimestamp(round(eta.timestamp() / 300) * 300, timezone.utc))


# ---------------------------------------------------------------- entries
def build_entry(jet, prev, result, now, airports, route_lookup):
    """result = {"ok": bool, "ac": record or None, "source": str}"""
    prev = prev or {}
    if not result["ok"]:
        # Request failed: keep what we had, and say since when.
        entry = dict(prev) if prev else {"state": "unknown", "observed": None}
        entry["error"] = prev.get("error") or {"since": iso(now)}
        return entry

    new = parse_observation(result["ac"], now, result["source"]) if result.get("ac") else None
    old = prev.get("observed")
    obs = merge_observation(old, new)
    state, basis, airport = classify(obs, now, airports)
    entry = {"state": state, "basis": basis, "observed": obs, "airport": None, "since": None,
             "near": None, "route": None, "routeNote": None, "eta": None,
             "routeCache": prev.get("routeCache"), "error": None}
    if obs is None:
        return entry

    if state == "on_ground":
        entry["airport"] = brief(airport) if airport else None
        entry["since"] = obs["time"]
        carried = (prev.get("state") == "on_ground" and prev.get("since")
                   and prev.get("airport") == entry["airport"]
                   and (basis == "inferred" or prev.get("basis") == "observed")
                   and (obs == old or parse_iso(obs["time"]) - parse_iso(old["time"]) <= GROUND_GAP))
        if carried:
            entry["since"] = prev["since"]
        return entry

    if obs["lat"] is not None:
        near, km = nearest_airport(obs["lat"], obs["lon"], airports)
        if near and km <= NEAR_KM:
            entry["near"] = dict(brief(near), km=int(round(km)))

    callsign = obs["callsign"]
    if not callsign or not callsign.isalnum():
        entry["routeNote"] = "no callsign"
        return entry
    if jet.get("icao") and not callsign.startswith(jet["icao"]):
        entry["routeNote"] = "not an airline flight callsign"
        return entry
    cache = entry["routeCache"]
    if not cache or cache.get("callsign") != callsign:
        stops = route_lookup(callsign)
        if stops is None:
            entry["routeNote"] = "route lookup unavailable"
            return entry
        cache = entry["routeCache"] = {"callsign": callsign, "stops": stops}
    origin, dest, why = check_route(cache["stops"], obs)
    if why:
        entry["routeNote"] = why
        return entry
    entry["route"] = {"origin": brief_stop(origin, airports), "destination": brief_stop(dest, airports),
                      "source": "Virtual Radar Server standing data"}
    if state == "airborne":
        entry["eta"] = estimate_arrival(obs, dest)
    return entry


def brief_stop(stop, airports):
    """Prefer our own airport names ("Itami" rather than "Osaka")."""
    known = next((a for a in airports if a["icao"] == stop["icao"]), None)
    return brief(known) if known else {"iata": stop["iata"], "name": stop["name"]}


# ---------------------------------------------------------------- fleet fetch
def has_position(ac):
    last = ac.get("lastPosition") or {}
    return number(ac.get("lat")) is not None or number(last.get("lat")) is not None


def fetch_fleet(regs, fetch=fetch_json, pause=time.sleep):
    """Ask each source for the jets still missing (or heard without a position).

    Returns (records, any_source_answered, source_status). A successful empty
    answer counts as answered; only errors on every source count as failure.
    """
    records, sources, answered = {}, {}, False
    for i, (name, url) in enumerate(SOURCES):
        missing = [r for r in regs
                   if r not in records or not has_position(records[r]["ac"])]
        if not missing:
            break
        if i:
            pause(REQUEST_DELAY)
        try:
            data = fetch(url.format(regs=",".join(missing)))
            aircraft = data["ac"] if "ac" in data else data["aircraft"]
            for ac in aircraft or []:
                reg = str(ac.get("r") or "").upper()
                if reg in missing and (reg not in records or has_position(ac)):
                    records[reg] = {"ac": ac, "source": name}
            sources[name] = "ok"
            answered = True
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
            code = getattr(err, "code", None)
            sources[name] = "error: HTTP %s" % code if code else "error: %s" % type(err).__name__
    return records, answered, sources


def build_status(jets, previous, records, answered, sources, now, airports, route_lookup):
    old = (previous or {}).get("jets") or {}
    out = {}
    for jet in jets:
        reg = jet["registration"].upper()
        hit = records.get(reg)
        result = {"ok": answered, "ac": hit and hit["ac"], "source": hit and hit["source"]}
        try:
            out[reg] = build_entry(jet, old.get(reg), result, now, airports, route_lookup)
        except (KeyError, TypeError, ValueError) as err:
            print("warning: rebuilding %s from scratch (%r)" % (reg, err), file=sys.stderr)
            out[reg] = build_entry(jet, None, result, now, airports, route_lookup)
    return {"schema": 1, "checkedAt": iso(now), "sources": sources, "jets": out}


def meaningful(status):
    """The part worth committing: everything except our own check bookkeeping."""
    return (status or {}).get("jets")


def load_previous(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and isinstance(data.get("jets"), dict) else None
    except (OSError, ValueError):
        return None


def write_status(path, status):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def refresh_fleet(jets, previous, airports, fetch=fetch_json, pause=time.sleep, route_lookup=fetch_route):
    """Keep failures scoped to their batch and rate-limit requests across batches."""
    if len(jets) > BATCH_SIZE * MAX_BATCHES:
        raise ValueError("Fleet exceeds the scheduled ADS-B request budget")
    batches = []
    for start in range(0, len(jets), BATCH_SIZE):
        if start:
            pause(REQUEST_DELAY)
        group = jets[start:start + BATCH_SIZE]
        result = fetch_fleet([j["registration"] for j in group], fetch, pause)
        batches.append((group, result))

    now = datetime.now(timezone.utc).replace(microsecond=0)
    status = {"schema": 1, "checkedAt": iso(now), "sources": {}, "jets": {}}
    for index, (group, (records, answered, sources)) in enumerate(batches, 1):
        status["sources"][str(index)] = sources
        partial = build_status(group, previous, records, answered, sources, now, airports, route_lookup)
        status["jets"].update(partial["jets"])
    return status


def main():
    with open(os.path.join(ROOT, "jets.json"), encoding="utf-8") as f:
        jets = json.load(f)
    path = os.path.join(ROOT, "data", "status.json")
    previous = load_previous(path)
    status = refresh_fleet(jets, previous, load_airports())
    changed = meaningful(status) != meaningful(previous)
    # Always written, so the deployed site shows a true "last checked".
    # The workflow commits it only when `changed` is true.
    write_status(path, status)

    for jet in jets:
        e = status["jets"][jet["registration"].upper()]
        obs, route = e.get("observed") or {}, e.get("route")
        print("%-8s %-10s %-9s %-8s %s" % (
            jet["registration"], e["state"], (e.get("airport") or {}).get("iata", ""),
            obs.get("callsign") or "",
            "%s>%s" % (route["origin"]["iata"], route["destination"]["iata"]) if route
            else e.get("routeNote") or ""))
    print("sources: %s" % status["sources"])
    print("changed: %s" % ("true" if changed else "false"))
    if any("ok" not in batch.values() for batch in status["sources"].values()):
        print("::warning::ADS-B batch failed, kept last known data")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write("changed=%s\n" % ("true" if changed else "false"))


if __name__ == "__main__":
    main()
