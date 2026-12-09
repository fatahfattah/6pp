#!/usr/bin/env python3
"""Rebuild 6pp.csv from the Dutch national address register (BAG).

Sources, both published by Kadaster through PDOK under CC0:

* BAG GeoPackage (bag-light.gpkg, ~8 GB, refreshed monthly): every address in
  the Netherlands with its postcode, street, place, municipality and location.
* BRK Bestuurlijke Gebieden: the province each municipality belongs to.

Usage:

    python3 scripts/update_6pp.py                    # download BAG if missing, rebuild 6pp.csv
    python3 scripts/update_6pp.py --redownload       # fetch this month's BAG first
    python3 scripts/update_6pp.py --gpkg ~/bag-light.gpkg

Only the Python standard library is needed.

Output keeps the original 6pp.csv layout (index, provincie, plaats, postcode,
straatnaam, latitude, longitude), one row per postcode + street. Coordinates
are the average location of all addresses in that row (WGS84).

PO box postcodes ("Postbus") are not part of the BAG, so the Postbus rows
already in the output file are carried over unchanged.
"""

import argparse
import csv
import http.client
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BAG_URL = "https://service.pdok.nl/kadaster/bag/atom/downloads/bag-light.gpkg"
MUNICIPALITIES_URL = (
    "https://api.pdok.nl/kadaster/brk-bestuurlijke-gebieden/ogc/v1"
    "/collections/gemeentegebied/items?f=json&limit=1000"
)

# BAG layers that carry addresses: buildings units, houseboat moorings, caravan pitches.
LAYERS = ("verblijfsobject", "ligplaats", "standplaats")

# Objects that no longer exist, never got built, or were registered by mistake.
EXCLUDED_STATUSES = (
    "Verblijfsobject ingetrokken",
    "Niet gerealiseerd verblijfsobject",
    "Verblijfsobject ten onrechte opgevoerd",
    "Plaats ingetrokken",
)

# Keep the province spelling used by earlier versions of 6pp.csv.
PROVINCE_NAMES = {"Fryslân": "friesland"}

HEADER = ["", "provincie", "plaats", "postcode", "straatnaam", "latitude", "longitude"]


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def download(url, dest, attempts=20):
    """Download url to dest, resuming after dropped connections.

    The PDOK server regularly drops long transfers and ignores open-ended
    ranges ("bytes=N-"), so resume with closed ranges ("bytes=N-END").
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD")) as resp:
        total = int(resp.headers["Content-Length"])
    last_report = time.monotonic()
    for _ in range(attempts):
        have = part.stat().st_size if part.exists() else 0
        if have >= total:
            break
        request = urllib.request.Request(url, headers={"Range": f"bytes={have}-{total - 1}"})
        try:
            with urllib.request.urlopen(request) as resp:
                if resp.status != 206:
                    raise RuntimeError(f"server ignored range request (HTTP {resp.status})")
                with open(part, "ab") as f:
                    while chunk := resp.read(1 << 20):
                        f.write(chunk)
                        if time.monotonic() - last_report > 10:
                            log(f"  {f.tell() / 1e9:.2f} / {total / 1e9:.2f} GB")
                            last_report = time.monotonic()
        except (OSError, http.client.HTTPException) as e:
            log(f"  connection lost ({e}), resuming")
            time.sleep(5)
    if not part.exists() or part.stat().st_size != total:
        raise RuntimeError(f"download incomplete after {attempts} attempts; rerun to resume")
    part.rename(dest)


def load_provinces():
    """Map 4-digit municipality code (e.g. '0363') to province name."""
    provinces, url = {}, MUNICIPALITIES_URL
    while url:
        with urllib.request.urlopen(url) as resp:
            page = json.load(resp)
        for feature in page["features"]:
            props = feature["properties"]
            name = props["ligt_in_provincie_naam"]
            provinces[props["code"]] = PROVINCE_NAMES.get(name, name.lower())
        url = next((l["href"] for l in page.get("links", []) if l.get("rel") == "next"), None)
    return provinces


def read_layer(con, layer):
    """Return rows of (postcode, street, place, municipality code, sum_x, sum_y, count),
    or None if the GeoPackage has no such layer.

    Locations come from the GeoPackage's spatial index (one bounding box per
    feature), which avoids parsing geometry blobs: for address points the box
    is the point itself, for moorings and pitches its centre is close enough.
    """
    geom = con.execute(
        "SELECT column_name FROM gpkg_geometry_columns WHERE table_name = ?", (layer,)
    ).fetchone()
    if geom is None:
        return None
    pk = next(row[1] for row in con.execute(f'PRAGMA table_info("{layer}")') if row[5] == 1)
    rtree = f"rtree_{layer}_{geom[0]}"
    placeholders = ",".join("?" * len(EXCLUDED_STATUSES))
    return con.execute(
        f"""
        SELECT t.postcode, t.openbare_ruimte_naam, t.woonplaats_naam, t.bronhouder_identificatie,
               SUM((r.minx + r.maxx) / 2), SUM((r.miny + r.maxy) / 2), COUNT(*)
        FROM "{layer}" t JOIN "{rtree}" r ON r.id = t."{pk}"
        WHERE t.postcode IS NOT NULL AND t.status NOT IN ({placeholders})
        GROUP BY 1, 2, 3, 4
        """,
        EXCLUDED_STATUSES,
    )


# Approximate RD New (EPSG:28992) -> WGS84 transformation, Schreutelkamp & Strang
# van Hees (2001). Within 0.3 m of pyproj across the Netherlands.
_LAT = {(0, 1): 3235.65389, (2, 0): -32.58297, (0, 2): -0.24750, (2, 1): -0.84978,
        (0, 3): -0.06550, (2, 2): -0.01709, (1, 0): -0.00738, (4, 0): 0.00530,
        (2, 3): -0.00039, (4, 1): 0.00033, (1, 1): -0.00012}
_LON = {(1, 0): 5260.52916, (1, 1): 105.94684, (1, 2): 2.45656, (3, 0): -0.81885,
        (1, 3): 0.05594, (3, 1): -0.05607, (0, 1): 0.01199, (3, 2): -0.00256,
        (1, 4): 0.00128, (0, 2): 0.00022, (2, 0): -0.00022, (5, 0): 0.00026}


def rd_to_wgs84(x, y):
    dx, dy = (x - 155000) * 1e-5, (y - 463000) * 1e-5
    lat = 52.15517440 + sum(c * dx**p * dy**q for (p, q), c in _LAT.items()) / 3600
    lon = 5.38720621 + sum(c * dx**p * dy**q for (p, q), c in _LON.items()) / 3600
    return lat, lon


def format_postcode(pc):
    pc = pc.replace(" ", "").upper()
    return f"{pc[:4]} {pc[4:]}"


def fix_mojibake(text):
    """Repair UTF-8 text that was once decoded as Latin-1 ('ItaliÃ«' -> 'Italië')."""
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def read_postbus_rows(path):
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return [{k: fix_mojibake(v) for k, v in row.items()}
                for row in csv.DictReader(f) if row["straatnaam"] == "Postbus"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--gpkg", type=Path, default=REPO / ".cache" / "bag-light.gpkg",
                        help="BAG GeoPackage to read (downloaded here if missing)")
    parser.add_argument("--redownload", action="store_true",
                        help="download a fresh copy of the BAG GeoPackage first")
    parser.add_argument("--output", type=Path, default=REPO / "6pp.csv")
    args = parser.parse_args(argv)

    if args.redownload or not args.gpkg.exists():
        log(f"Downloading BAG GeoPackage (~8 GB) to {args.gpkg}")
        if args.redownload:
            args.gpkg.unlink(missing_ok=True)
            args.gpkg.with_name(args.gpkg.name + ".part").unlink(missing_ok=True)
        download(BAG_URL, args.gpkg)

    log("Loading municipality -> province table")
    provinces = load_provinces()
    log(f"  {len(provinces)} municipalities")

    # (postcode, street, place, municipality) -> [sum_x, sum_y, count], merged across layers
    groups = {}
    con = sqlite3.connect(f"file:{args.gpkg}?mode=ro", uri=True)
    for layer in LAYERS:
        log(f"Reading {layer}")
        layer_rows = read_layer(con, layer)
        if layer_rows is None:
            log("  layer not found, skipping")
            continue
        n = 0
        for postcode, street, place, municipality, sx, sy, count in layer_rows:
            key = (format_postcode(postcode), street or "", place or "", (municipality or "").zfill(4))
            acc = groups.setdefault(key, [0.0, 0.0, 0])
            acc[0] += sx
            acc[1] += sy
            acc[2] += count
            n += count
        log(f"  {n:,} addresses")
    con.close()

    # Province per row. A municipality code missing from the BRK table (e.g. right
    # after a merger) falls back to the province other rows of that place got.
    place_province = {}
    for (_, _, place, municipality) in groups:
        if municipality in provinces:
            place_province.setdefault(place, provinces[municipality])
    rows, unresolved = {}, set()
    for (postcode, street, place, municipality), (sx, sy, count) in groups.items():
        province = provinces.get(municipality) or place_province.get(place, "")
        if not province:
            unresolved.add(municipality)
        acc = rows.setdefault((province, place, postcode, street), [0.0, 0.0, 0])
        acc[0] += sx
        acc[1] += sy
        acc[2] += count
    if unresolved:
        log(f"  warning: no province for municipality codes {sorted(unresolved)}")

    out = []
    for (province, place, postcode, street), (sx, sy, count) in rows.items():
        lat, lon = rd_to_wgs84(sx / count, sy / count)
        out.append([province, place, postcode, street, f"{lat:.6f}", f"{lon:.6f}"])

    bag_postcodes = {row[2] for row in out}
    postbus = {}  # postcode -> row; the 2021 file listed a few PO boxes twice
    for r in read_postbus_rows(args.output):
        if r["postcode"] not in bag_postcodes:
            postbus.setdefault(r["postcode"], r)
    postbus = list(postbus.values())
    out += [[r["provincie"], r["plaats"], r["postcode"], r["straatnaam"], r["latitude"], r["longitude"]]
            for r in postbus]
    out.sort()

    tmp = args.output.with_name(args.output.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows([i, *row] for i, row in enumerate(out))
    tmp.replace(args.output)

    log(f"Wrote {len(out):,} rows ({len(bag_postcodes):,} BAG postcodes, "
        f"{len(postbus):,} Postbus rows carried over) to {args.output}")


if __name__ == "__main__":
    main()
