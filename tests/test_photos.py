"""Validate public photo files and their attribution without network access."""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PHOTOS = ROOT / "photos"
CREDITS = json.loads((PHOTOS / "credits.json").read_text(encoding="utf-8"))


class PhotoTests(unittest.TestCase):
    def test_public_files_match_manifest(self):
        files = {p.name for p in PHOTOS.iterdir() if p.suffix in {".jpg", ".png"}}
        self.assertEqual(files, {entry["file"] for entry in CREDITS.values()})
        for reg, entry in CREDITS.items():
            with self.subTest(reg=reg):
                self.assertRegex(reg, r"^[A-Z0-9-]+$")
                self.assertIn(entry["file"], {reg + ".jpg", reg + ".png"})
                path = PHOTOS / entry["file"]
                self.assertFalse(path.is_symlink())
                signature = b"\xff\xd8\xff" if path.suffix == ".jpg" else b"\x89PNG"
                self.assertTrue(path.read_bytes().startswith(signature))

    def test_photo_credits(self):
        for reg, entry in CREDITS.items():
            with self.subTest(reg=reg):
                self.assertTrue(entry["photographer"].strip())
                self.assertTrue(entry["title"].strip())
                self.assertTrue(entry["source"].startswith("https://"))
                self.assertTrue(entry["license"].strip())
                self.assertTrue(entry["licenseUrl"].startswith("https://"))
                self.assertIsInstance(entry["year"], int)
                self.assertIsInstance(entry["historical"], bool)
