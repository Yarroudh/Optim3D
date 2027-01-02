#!/usr/bin/env bash
# Run from the checkout root against the same local image CI will publish.
set -euo pipefail
image=${1:-optim3d:local}
work=$(mktemp -d)
echo "Testing $image in $work"
runtime=(docker run --rm --platform linux/amd64 --network none --user "$(id -u):$(id -g)" -v "$work:/data")
"${runtime[@]}" "$image" doctor
"${runtime[@]}" --entrypoint python -v "$PWD/tests/sample.py:/sample.py:ro" "$image" /sample.py
"${runtime[@]}" "$image" run --footprints "sample-data/two buildings.gpkg" \
    --pointcloud "sample-data/input scan.las" --max 1 --workers 2 --engine geoflow-docker
"${runtime[@]}" "$image" validate --coverage
test -s "$work/output/model/cityjson/tile_0.city.json"
test -s "$work/output/model/cityjson/tile_3.city.json"
"${runtime[@]}" "$image" reconstruct
"${runtime[@]}" "$image" validate --coverage
grep -q '"fit_mae"' "$work/output/model/cityjson/tile_0.city.json"
# A single tile with both buildings should also use both Rust workers.
"${runtime[@]}" "$image" run --workers 2 --max 2 --output parallel \
    --footprints "sample-data/two buildings.gpkg" --pointcloud "sample-data/input scan.las"
grep -q 'Reconstruction threads = 2' "$work/parallel/logs/reconstruct_0.log"
