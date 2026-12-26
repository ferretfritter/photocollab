#!/bin/sh
# Builds photocollab/maps.json.gz, the outlines that the small maps of places are drawn from. Needs Node.js.
#
# Countries and lakes, and the provinces of Canada, Australia and Brazil, are from Natural Earth (public domain),
# as packaged by world-atlas and sane-topojson. The states are from the U.S. Census Bureau, as packaged by us-atlas.
set -e
out=$(cd "$(dirname "$0")/../photocollab" && pwd)/maps.json.gz
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
npm init -y >/dev/null
npm install --silent mapshaper@0.8.31 world-atlas@2.0.2 us-atlas@3.0.1 sane-topojson@4.0.0

# layer FILE OBJECT FILTER NAME METRES QUANTIZATION RESULT
layer() {
  node_modules/.bin/mapshaper -i "node_modules/$1" id-field=id -target "$2" -filter "$3" -each "n = $4" -filter-fields n \
    -simplify dp interval="$5" keep-shapes -rename-layers x -o "$7.json" force format=topojson quantization="$6" target=x
}
names="({AB: 'Alberta', BC: 'British Columbia', MB: 'Manitoba', NB: 'New Brunswick', NL: 'Newfoundland and Labrador', NS: 'Nova Scotia', NT: 'Northwest Territories', NU: 'Nunavut', ON: 'Ontario', PE: 'Prince Edward Island', QC: 'Quebec', SK: 'Saskatchewan', YT: 'Yukon'})[id]"
southern="({WA: 'Western Australia', NT: 'Northern Territory', SA: 'South Australia', QL: 'Queensland', TS: 'Tasmania', VI: 'Victoria', CT: 'Australian Capital Territory', JB: 'Jervis Bay Territory', NS: 'New South Wales'})[id] || ''"
layer world-atlas/countries-10m.json countries 'id != "840"' name 900 100000 countries
layer us-atlas/states-10m.json states true name 400 50000 states
layer sane-topojson/dist/north-america_50m.json subunits 'gu == "CAN"' "$names" 400 50000 canada
layer sane-topojson/dist/world_50m.json subunits 'gu == "AUS" || gu == "BRA"' "gu == 'AUS' ? $southern : ''" 900 50000 south
layer sane-topojson/dist/world_50m.json lakes true "''" 900 50000 lakes
layer sane-topojson/dist/north-america_50m.json lakes true "''" 400 50000 nalakes
node -e '
  const fs = require("fs"), zlib = require("zlib"), all = {};
  for (const name of ["countries", "canada", "south", "states", "lakes", "nalakes"]) {
    const { arcs, transform, objects } = JSON.parse(fs.readFileSync(name + ".json"));
    all[name] = { arcs, transform, shapes: Object.values(objects)[0].geometries.filter((g) => g.type).map((g) => ({ n: g.properties?.n || "", p: g.type === "Polygon" ? [g.arcs] : g.arcs })) };
    console.log(name, all[name].shapes.length, "shapes", arcs.reduce((n, a) => n + a.length, 0), "points");
  }
  fs.writeFileSync(process.argv[1], zlib.gzipSync(JSON.stringify(all), { level: 9 }));
' "$out"
ls -l "$out"
