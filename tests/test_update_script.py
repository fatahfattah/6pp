"""Unit tests for scripts/update_6pp.py, using a tiny fake BAG GeoPackage."""

import contextlib
import csv
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import update_6pp  # noqa: E402


class TestHelpers(unittest.TestCase):
    def test_rd_to_wgs84(self):
        # Reference values from pyproj (EPSG:28992 -> EPSG:4326).
        cases = [
            ((155000, 463000), (52.155172, 5.387204)),  # Amersfoort, origin of the grid
            ((121400, 487400), (52.373446, 4.893804)),  # Amsterdam, Dam
            ((233000, 582000), (53.218925, 6.554963)),  # Groningen
            ((43000, 380000), (51.398030, 3.777735)),   # Zeeuws-Vlaanderen
        ]
        for (x, y), (lat, lon) in cases:
            got_lat, got_lon = update_6pp.rd_to_wgs84(x, y)
            # 1e-5 degrees is about 1 m
            self.assertAlmostEqual(got_lat, lat, delta=1e-5)
            self.assertAlmostEqual(got_lon, lon, delta=1e-5)

    def test_format_postcode(self):
        self.assertEqual(update_6pp.format_postcode("9901AD"), "9901 AD")
        self.assertEqual(update_6pp.format_postcode("9901 ad"), "9901 AD")

    def test_fix_mojibake(self):
        self.assertEqual(update_6pp.fix_mojibake("ItaliÃ«straat"), "Italiëstraat")
        self.assertEqual(update_6pp.fix_mojibake("Italiëstraat"), "Italiëstraat")
        self.assertEqual(update_6pp.fix_mojibake("Kerkstraat"), "Kerkstraat")


def make_gpkg(path, rows):
    """Write a minimal GeoPackage-like SQLite file with address layers and spatial indexes."""
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE gpkg_geometry_columns (table_name, column_name)")
    for layer in ("verblijfsobject", "ligplaats"):
        con.execute("INSERT INTO gpkg_geometry_columns VALUES (?, 'geom')", (layer,))
        con.execute(f"""CREATE TABLE {layer} (fid INTEGER PRIMARY KEY, status, postcode,
                        openbare_ruimte_naam, woonplaats_naam, bronhouder_identificatie, geom)""")
        con.execute(f"CREATE VIRTUAL TABLE rtree_{layer}_geom USING rtree(id, minx, maxx, miny, maxy)")
    for fid, (layer, status, postcode, street, place, municipality, x, y) in enumerate(rows, 1):
        con.execute(f"""INSERT INTO {layer} (fid, status, postcode, openbare_ruimte_naam,
                        woonplaats_naam, bronhouder_identificatie) VALUES (?, ?, ?, ?, ?, ?)""",
                    (fid, status, postcode, street, place, municipality))
        con.execute(f"INSERT INTO rtree_{layer}_geom VALUES (?, ?, ?, ?, ?)", (fid, x, x, y, y))
    con.commit()
    con.close()


class TestBuild(unittest.TestCase):
    def build(self, rows, existing_csv=None):
        with tempfile.TemporaryDirectory() as tmp:
            gpkg, output = Path(tmp) / "bag.gpkg", Path(tmp) / "6pp.csv"
            make_gpkg(gpkg, rows)
            if existing_csv:
                output.write_text(existing_csv, encoding="utf-8")
            provinces = {"1979": "groningen", "0109": "drenthe", "0080": "friesland"}
            with mock.patch.object(update_6pp, "load_provinces", return_value=provinces), \
                    contextlib.redirect_stderr(io.StringIO()):
                update_6pp.main(["--gpkg", str(gpkg), "--output", str(output)])
            with open(output, newline="", encoding="utf-8") as f:
                return list(csv.reader(f))

    def test_groups_addresses_and_averages_location(self):
        rows = self.build([
            ("verblijfsobject", "Verblijfsobject in gebruik", "9901AD", "Kniestraat", "Appingedam", "1979", 254000, 594000),
            ("verblijfsobject", "Verblijfsobject in gebruik", "9901AD", "Kniestraat", "Appingedam", "1979", 254020, 594020),
        ])
        self.assertEqual(rows[0], update_6pp.HEADER)
        self.assertEqual(len(rows), 2)
        lat, lon = update_6pp.rd_to_wgs84(254010, 594010)
        self.assertEqual(rows[1], ["0", "groningen", "Appingedam", "9901 AD", "Kniestraat", f"{lat:.6f}", f"{lon:.6f}"])

    def test_skips_withdrawn_objects(self):
        rows = self.build([
            ("verblijfsobject", "Verblijfsobject in gebruik", "9901AD", "Kniestraat", "Appingedam", "1979", 254000, 594000),
            ("verblijfsobject", "Verblijfsobject ingetrokken", "9901AE", "Oudeweg", "Appingedam", "1979", 254000, 594000),
        ])
        self.assertEqual([r[3] for r in rows[1:]], ["9901 AD"])

    def test_includes_moorings_and_pads_short_municipality_codes(self):
        rows = self.build([
            ("ligplaats", "Plaats aangewezen", "8911AA", "Wâlde", "Leeuwarden", "80", 182000, 579000),
        ])
        self.assertEqual(rows[1][1:5], ["friesland", "Leeuwarden", "8911 AA", "Wâlde"])

    def test_carries_over_postbus_rows_not_in_bag(self):
        existing = (
            ",provincie,plaats,postcode,straatnaam,latitude,longitude\n"
            "0,drenthe,Coevorden,7740 AA,Postbus,52.66666700,6.75000000\n"
            "1,friesland,DamwÃ¢ld,9104 ZG,Postbus,53.28333300,6.00000000\n"
        )
        rows = self.build([
            ("verblijfsobject", "Verblijfsobject in gebruik", "7740AA", "Hoofdstraat", "Coevorden", "0109", 255000, 525000),
        ], existing_csv=existing)
        # 7740 AA now exists in the BAG, so its old Postbus row is dropped; 9104 ZG is kept and repaired.
        self.assertEqual([r[2:5] for r in rows[1:]], [
            ["Coevorden", "7740 AA", "Hoofdstraat"],
            ["Damwâld", "9104 ZG", "Postbus"],
        ])


if __name__ == "__main__":
    unittest.main()
