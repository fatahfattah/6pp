# 6pp - postcode database
Dutch 6PP database - provincie, plaats, postcode, straatnaam, latitude, longitude

This repo contains a Dutch geolocation dataset. Most importantly it contains 6PP (4 numbers, and 2 characters) zipcode data, mapped to addresses and latitude/longitude data. Data is available in csv format but feel free to contact me if you require it in any other format.

**Last updated:** December 2026, from that month's BAG release.

## Contents

[`6pp.csv`](6pp.csv) has one row per postcode + street (a postcode can span more than one street):

| column | example | |
|---|---|---|
| *(index)* | `0` | row number |
| `provincie` | `noord-holland` | province, lowercase |
| `plaats` | `Amsterdam` | place (BAG woonplaats) |
| `postcode` | `1012 JS` | 6PP postcode |
| `straatnaam` | `Dam` | street name |
| `latitude` | `52.372913` | WGS84 |
| `longitude` | `4.894109` | WGS84 |

The coordinates are the average location of all addresses on that postcode + street, so they are accurate at 6PP level.

Around 470,000 postcodes and 480,000 rows in total.

## Source and licence

Built from the Basisregistratie Adressen en Gebouwen (BAG), the official Dutch register of all addresses, published by Kadaster through [PDOK](https://service.pdok.nl/kadaster/bag/atom/bag.xml). Provinces come from Kadaster's [BRK Bestuurlijke Gebieden](https://api.pdok.nl/kadaster/brk-bestuurlijke-gebieden/ogc/v1). Both are released under [CC0](https://creativecommons.org/publicdomain/zero/1.0/), so this dataset is free to use for any purpose.

Included: every address of a building unit (verblijfsobject), houseboat mooring (ligplaats) and caravan pitch (standplaats), including new builds that have been assigned a postcode but are not yet in use.

## Known limitations

- **PO boxes ("Postbus")** are not in the BAG; they are maintained by PostNL. The ~4,900 Postbus rows in the file are carried over from the 2021 version, with their old, place-level coordinates, and may be out of date.
- Only each building unit's main address is included (the BAG GeoPackage leaves out secondary addresses), so a handful of postcodes used only as a secondary address may be missing.

## Updating the data

The BAG is refreshed monthly. To rebuild `6pp.csv` with the latest data (Python 3.9+, standard library only):

```bash
python3 scripts/update_6pp.py --redownload
```

This downloads the BAG GeoPackage (~8 GB) to `.cache/`, which takes a while; the conversion itself takes about a minute. Without `--redownload` it reuses the copy already in `.cache/`, and `--gpkg <path>` points it at a copy elsewhere.

## Automation

- **Tests** ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)) run on every pull request: they check the CSV (columns, postcode format, provinces, coordinates inside the Netherlands, no duplicates or garbled text) and unit-test the update script. Run them locally with:

  ```bash
  python3 -m unittest discover -s tests -v
  ```

- **Monthly update** ([`.github/workflows/monthly-update.yml`](.github/workflows/monthly-update.yml)) runs on the 3rd of every month: it rebuilds `6pp.csv` from the newest BAG, runs the tests, and opens a pull request if the data changed. It can also be started by hand from the Actions tab.
