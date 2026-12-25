"""Offline checks for the published catalogue and its ADS-B batches."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import update  # noqa: E402

JETS = json.loads((ROOT / "jets.json").read_text(encoding="utf-8"))


class FleetTests(unittest.TestCase):
    def test_coverage_and_identifiers(self):
        regs = {j["registration"] for j in JETS}
        self.assertEqual(len(regs), len(JETS))
        self.assertEqual({j["region"] for j in JETS}, {
            "Africa", "Asia", "Europe", "North America", "Oceania", "South America"})
        self.assertLessEqual(len(regs), update.BATCH_SIZE * update.MAX_BATCHES)
        for j in JETS:
            with self.subTest(reg=j["registration"]):
                self.assertRegex(j["registration"], r"^[A-Z0-9-]+$")
                self.assertRegex(j["activity"], r"^[A-Z]{3}[0-9][A-Z0-9]*$")
                self.assertTrue(j["activity"].startswith(j["icao"]))
                for key in ["name", "country", "theme", "airline", "type"]:
                    self.assertTrue(j[key].strip())
                self.assertNotRegex(j["airline"].lower(), r"cargo|freight")
                self.assertNotRegex(j["type"], r"F$|BCF|P2F|^ATR|^DHC")
                if "photoPage" in j:
                    self.assertTrue(j["photoPage"].startswith("https://"))
        photos = json.loads((ROOT / "photos/credits.json").read_text(encoding="utf-8"))
        self.assertTrue(photos.keys() <= regs)
        self.assertFalse(any(p["historical"] for p in photos.values()))

    def test_failed_batch_does_not_mark_other_batches_unavailable(self):
        calls, pauses = [], []
        first = JETS[0]["registration"]

        def fetch(url):
            batch = url.split("/")[-1].split(",")
            calls.append(batch)
            if first in batch:
                raise OSError("offline")
            return {"ac": []}

        status = update.refresh_fleet(JETS, {}, [], fetch, pauses.append)
        self.assertEqual(set(status["jets"]), {j["registration"] for j in JETS})
        self.assertTrue(status["jets"][first]["error"])
        self.assertIsNone(status["jets"][JETS[-1]["registration"]]["error"])
        self.assertTrue(all(len(batch) <= update.BATCH_SIZE for batch in calls))
        self.assertEqual(len(pauses), len(calls) - 1)
        self.assertLessEqual(72 * 2 * update.MAX_BATCHES, 500)

    def test_over_budget_stops_before_fetch(self):
        with self.assertRaises(ValueError):
            update.refresh_fleet(JETS * 3, {}, [], fetch=lambda _: self.fail("unexpected request"))
