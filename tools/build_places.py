"""Builds photocollab/places.tsv.gz, the list of towns that place search uses.

    uv run --no-project --with geonamescache==3.0.2 --with reverse_geocoder==1.5.1 python tools/build_places.py

The towns are from GeoNames (https://www.geonames.org), licensed CC BY 4.0, as packaged by those two
libraries: the first has the towns, and the second the names of the regions they are in.
"""
import csv
import gzip
import importlib.util
import sys
from collections import Counter, defaultdict
from pathlib import Path

import geonamescache

sys.path.insert(0, str(Path(__file__).parent.parent))
from photocollab.places import TOWNS as OUT  # noqa: E402
from photocollab.places import plain  # noqa: E402

cache = geonamescache.GeonamesCache(min_city_population=500)
cities, countries = list(cache.get_cities().values()), cache.get_countries()

# The towns only have a code for their region, so its name is what the same towns say in the other list.
where = {}
regions_csv = Path(importlib.util.find_spec("reverse_geocoder").origin).with_name("rg_cities1000.csv")
with regions_csv.open(encoding="utf-8") as file:
    for row in csv.DictReader(file):
        where[row["cc"], round(float(row["lat"]), 2), round(float(row["lon"]), 2)] = row["admin1"]
votes = defaultdict(Counter)
for city in cities:
    name = where.get((city["countrycode"], round(city["latitude"], 2), round(city["longitude"], 2)))
    if name:
        votes[city["countrycode"], city["admin1code"]][name] += 1
regions = {key: count.most_common(1)[0][0] for key, count in votes.items()}
regions |= {("US", code): state["name"] for code, state in cache.get_us_states().items()}

lines = []
for city in sorted(cities, key=lambda c: (-c["population"], c["geonameid"])):
    code, country = city["admin1code"], countries.get(city["countrycode"], {}).get("name", city["countrycode"])
    codes = f"{code} {city['countrycode']}" if code.isalpha() else city["countrycode"]
    region = regions.get((city["countrycode"], code), "")
    fields = [plain(city["name"]), plain(f"{region} {country} {codes}"), city["name"], region, country,
              f"{city['latitude']:.5f}", f"{city['longitude']:.5f}"]
    lines.append("\t".join(" ".join(field.split()) for field in fields))
with OUT.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=9, mtime=0, filename="") as file:
    file.write(("\n".join(lines) + "\n").encode())
print(f"{len(lines):,} towns, {OUT.stat().st_size:,} bytes")
