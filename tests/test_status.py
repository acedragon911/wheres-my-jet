"""Offline tests for the status logic:  python3 -m unittest discover -s tests"""
import copy
import os
import sys
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import update  # noqa: E402

AIRPORTS = update.load_airports()
NOW = datetime(2026, 12, 24, 3, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=20)
JET = {"registration": "JA819A", "icao": "ANA"}
ITM = {"icao": "RJOO", "iata": "ITM", "name": "Osaka", "lat": 34.785, "lon": 135.438}
OKA = {"icao": "ROAH", "iata": "OKA", "name": "Naha", "lat": 26.196, "lon": 127.646}
HND = {"icao": "RJTT", "iata": "HND", "name": "Tokyo", "lat": 35.552, "lon": 139.780}


def record(**kw):
    ac = {"r": "JA819A", "flight": "ANA765  ", "lat": 30.5, "lon": 131.5, "alt_baro": 38000,
          "gs": 420, "track": 232, "baro_rate": 0, "seen_pos": 2}
    ac.update(kw)
    return ac


def approach(**kw):
    """Low, slow and descending just short of Sapporo CTS."""
    base = dict(flight="ANA55", lat=42.70, lon=141.71, alt_baro=1800, gs=150,
                track=0, baro_rate=-700)
    base.update(kw)
    return record(**base)


def run(prev, ac, now=NOW, ok=True, route=lambda cs: [ITM, OKA]):
    return update.build_entry(JET, prev, {"ok": ok, "ac": ac, "source": "test"},
                              now, AIRPORTS, route)


class Airborne(unittest.TestCase):
    def test_airborne_with_route_and_estimate(self):
        e = run(None, record())
        self.assertEqual(e["state"], "airborne")
        self.assertEqual((e["route"]["origin"]["name"], e["route"]["destination"]["name"]),
                         ("Itami", "Naha"))
        self.assertGreater(update.parse_iso(e["eta"]), NOW)

    def test_route_lookup_is_cached_per_callsign(self):
        calls = []

        def lookup(cs):
            calls.append(cs)
            return [ITM, OKA]

        first = run(None, record(), route=lookup)
        run(first, record(lat=29.8, lon=130.8), now=LATER, route=lookup)
        self.assertEqual(calls, ["ANA765"])


class OnGround(unittest.TestCase):
    def test_ground_report(self):
        e = run(None, record(lat=42.7752, lon=141.6923, alt_baro="ground", gs=8))
        self.assertEqual((e["state"], e["basis"], e["airport"]["iata"]),
                         ("on_ground", "observed", "CTS"))
        self.assertEqual(e["since"], e["observed"]["time"])

    def test_since_is_first_time_seen(self):
        at_gate = dict(lat=42.7752, lon=141.6923, alt_baro="ground", gs=0)
        first = run(None, record(**at_gate))
        second = run(first, record(**at_gate), now=LATER)
        third = run(second, None, now=LATER + timedelta(hours=8))
        self.assertEqual(second["since"], first["since"])
        self.assertNotEqual(second["observed"]["time"], first["observed"]["time"])
        self.assertEqual((third["state"], third["since"]), ("on_ground", first["since"]))

    def test_long_gap_restarts_since(self):
        at_gate = dict(lat=42.7752, lon=141.6923, alt_baro="ground", gs=0)
        first = run(None, record(**at_gate))
        back = run(first, record(**at_gate), now=NOW + timedelta(hours=6))
        self.assertEqual(back["since"], back["observed"]["time"])


class Silent(unittest.TestCase):
    def test_silent_after_approach_is_inferred_on_ground(self):
        first = run(None, approach())
        self.assertEqual(first["state"], "airborne")
        e = run(first, None, now=LATER)
        self.assertEqual((e["state"], e["basis"], e["airport"]["iata"]),
                         ("on_ground", "inferred", "CTS"))
        self.assertEqual(e["since"], first["observed"]["time"])

    def test_silent_at_cruise_is_last_seen(self):
        e = run(run(None, record()), None, now=LATER)
        self.assertEqual(e["state"], "last_seen")
        self.assertIsNone(e["airport"])

    def test_high_over_an_airport_is_not_on_ground(self):
        over = record(lat=42.775, lon=141.692, alt_baro=36000)
        self.assertEqual(run(run(None, over), None, now=LATER)["state"], "last_seen")

    def test_silent_after_takeoff_is_not_on_ground(self):
        climbing = approach(baro_rate=2200, gs=190)
        self.assertEqual(run(run(None, climbing), None, now=LATER)["state"], "last_seen")

    def test_old_position_in_response_is_not_live(self):
        self.assertEqual(run(None, record(seen_pos=1500))["state"], "last_seen")


class ErrorsAndFirstRun(unittest.TestCase):
    def test_empty_first_run_is_unknown(self):
        e = run(None, None)
        self.assertEqual(e["state"], "unknown")
        self.assertIsNone(e["observed"])
        self.assertIsNone(e["error"])

    def test_api_error_keeps_old_data_and_marks_it(self):
        first = run(None, record())
        e = run(first, None, now=LATER, ok=False)
        self.assertEqual((e["state"], e["observed"]), (first["state"], first["observed"]))
        self.assertEqual(e["error"]["since"], update.iso(LATER))
        again = run(e, None, now=LATER + timedelta(minutes=20), ok=False)
        self.assertEqual(again["error"], e["error"])

    def test_success_clears_error(self):
        bad = run(run(None, record()), None, now=LATER, ok=False)
        self.assertIsNone(run(bad, None, now=LATER)["error"])

    def test_error_with_no_history(self):
        e = run(None, None, ok=False)
        self.assertEqual(e["state"], "unknown")
        self.assertIsNotNone(e["error"])

    def test_empty_answer_is_success_and_error_is_not(self):
        def empty(url):
            return {"ac": []}

        def broken(url):
            raise urllib.error.URLError("down")

        _, answered, _ = update.fetch_fleet(["JA819A"], empty, pause=lambda s: None)
        self.assertTrue(answered)
        _, answered, sources = update.fetch_fleet(["JA819A"], broken, pause=lambda s: None)
        self.assertFalse(answered)
        self.assertTrue(all(v.startswith("error") for v in sources.values()))

    def test_second_source_fills_the_gaps(self):
        asked = []

        def fetch(url):
            asked.append(url)
            return {"ac": [record()] if "adsb.fi" in url else []}

        found, _, _ = update.fetch_fleet(["JA819A", "JA609A"], fetch, pause=lambda s: None)
        self.assertEqual(found["JA819A"]["source"], "adsb.fi")
        self.assertEqual(len(asked), 2)

    def test_second_source_supplies_a_missing_position(self):
        def fetch(url):
            return {"ac": [record() if "adsb.fi" in url else record(lat=None, lon=None)]}

        found, _, _ = update.fetch_fleet(["JA819A"], fetch, pause=lambda s: None)
        self.assertEqual((found["JA819A"]["source"], found["JA819A"]["ac"]["lat"]), ("adsb.fi", 30.5))


class Routes(unittest.TestCase):
    def test_implausible_route_is_unknown(self):
        e = run(None, record(), route=lambda cs: [HND, {**HND, "icao": "RJCC", "lat": 42.775,
                                                        "lon": 141.692}])
        self.assertIsNone(e["route"])
        self.assertIsNone(e["eta"])
        self.assertIn("does not fit", e["routeNote"])

    def test_reverse_direction_is_rejected(self):
        e = run(None, record(), route=lambda cs: [OKA, ITM])
        self.assertIn("heading", e["routeNote"])

    def test_multi_leg_unlisted_and_failed(self):
        for stops in ([ITM, OKA, ITM], [], None):
            self.assertIsNone(run(None, record(), route=lambda cs: stops)["route"])

    def test_foreign_callsign_is_not_looked_up(self):
        e = run(None, record(flight="TEST01"), route=lambda cs: self.fail("looked up"))
        self.assertIsNone(e["route"])


class Changes(unittest.TestCase):
    def status(self, prev, ac, now, answered=True):
        records = {"JA819A": {"ac": ac, "source": "test"}} if ac else {}
        return update.build_status([JET], prev, records, answered, {}, now, AIRPORTS,
                                   lambda cs: [ITM, OKA])

    def test_unchanged_data_is_not_a_change(self):
        first = self.status(None, None, NOW)
        second = self.status(first, None, LATER)
        self.assertNotEqual(first["checkedAt"], second["checkedAt"])
        self.assertEqual(update.meaningful(first), update.meaningful(second))

    def test_repeated_old_report_is_not_a_change(self):
        first = self.status(None, record(seen_pos=2000), NOW)
        second = self.status(first, record(seen_pos=3201), LATER)  # 1 s jitter
        self.assertEqual(update.meaningful(first), update.meaningful(second))

    def test_silent_transition_is_a_change_once(self):
        first = self.status(None, record(), NOW)
        second = self.status(first, None, LATER)
        third = self.status(copy.deepcopy(second), None, LATER + timedelta(minutes=20))
        self.assertNotEqual(update.meaningful(first), update.meaningful(second))
        self.assertEqual(update.meaningful(second), update.meaningful(third))


if __name__ == "__main__":
    unittest.main()
