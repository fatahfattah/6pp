"""Sanity checks on 6pp.csv, run on every pull request."""

import csv
import re
import unittest
from pathlib import Path

CSV_PATH = Path(__file__).resolve().parent.parent / "6pp.csv"

HEADER = ["", "provincie", "plaats", "postcode", "straatnaam", "latitude", "longitude"]
PROVINCES = {
    "drenthe", "flevoland", "friesland", "gelderland", "groningen", "limburg",
    "noord-brabant", "noord-holland", "overijssel", "utrecht", "zeeland", "zuid-holland",
}
POSTCODE = re.compile(r"[1-9][0-9]{3} [A-Z]{2}")
# Generous bounding box around the European Netherlands.
LAT_RANGE = (50.7, 53.7)
LON_RANGE = (3.3, 7.3)
# Guards against a truncated or half-built file; the full file has ~479k rows.
MIN_ROWS = 400_000


class TestDataset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            cls.header = next(reader)
            cls.rows = list(reader)

    def test_header(self):
        self.assertEqual(self.header, HEADER)

    def test_row_count(self):
        self.assertGreaterEqual(len(self.rows), MIN_ROWS)

    def test_rows_have_all_columns(self):
        bad = [i for i, row in enumerate(self.rows) if len(row) != len(HEADER)]
        self.assertEqual(bad[:10], [])

    def test_index_is_sequential(self):
        bad = [row for i, row in enumerate(self.rows) if row[0] != str(i)]
        self.assertEqual(bad[:5], [])

    def test_provinces(self):
        self.assertEqual({row[1] for row in self.rows}, PROVINCES)

    def test_postcode_format(self):
        bad = [row[3] for row in self.rows if not POSTCODE.fullmatch(row[3])]
        self.assertEqual(bad[:10], [])

    def test_no_empty_place_or_street(self):
        bad = [row for row in self.rows if not row[2].strip() or not row[4].strip()]
        self.assertEqual(bad[:5], [])

    def test_coordinates_in_netherlands(self):
        bad = []
        for row in self.rows:
            try:
                lat, lon = float(row[5]), float(row[6])
            except ValueError:
                bad.append(row)
                continue
            if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
                bad.append(row)
        self.assertEqual(bad[:5], [])

    def test_no_duplicate_rows(self):
        seen, dupes = set(), []
        for row in self.rows:
            key = (row[2], row[3], row[4])  # place, postcode, street
            if key in seen:
                dupes.append(key)
            seen.add(key)
        self.assertEqual(dupes[:5], [])

    def test_no_garbled_text(self):
        # UTF-8 text decoded as Latin-1 shows up as 'Ã' followed by another character.
        bad = [row for row in self.rows if "Ã" in row[2] or "Ã" in row[4]]
        self.assertEqual(bad[:5], [])


if __name__ == "__main__":
    unittest.main()
