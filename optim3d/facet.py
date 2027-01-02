"""Adapter for the Facet reconstruction engine."""

import json
import tempfile
from pathlib import Path
from warnings import warn

import shapely

from . import cityjson
from .execution import cpu_workers, execute, workers

EXECUTABLE = "optim3d-facet"


def parallelism(tiles, max_workers=None):
    """Split one CPU budget across tile processes that each load a LAS file."""
    budget = cpu_workers() if max_workers is None else max_workers
    if not isinstance(budget, int) or budget < 1:
        raise ValueError("Workers must be a positive integer")
    processes = min(max(tiles, 1), workers(), budget)
    return processes, budget // processes


def reconstruct(tile_id, data, cloud, output, log, *, threads=None):
    """Pass only polygon rings and attributes to Rust. The engine reads LAS directly."""
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        request = Path(work) / "footprints.json"
        tmp = Path(work) / output.name
        features = []
        # Node footprint edges on the same millimetre grid as the output.
        snapped = shapely.set_precision(shapely.force_2d(data.geometry.array), 0.001)
        if shapely.is_empty(snapped).any():
            raise ValueError("Footprint collapsed at millimetre precision")
        frame = data.set_geometry(snapped)
        for feature in frame.iterfeatures(drop_id=True):
            geometry = feature["geometry"]
            polygons = geometry["coordinates"]
            if geometry["type"] == "Polygon":
                polygons = [polygons]
            elif geometry["type"] != "MultiPolygon":
                raise ValueError("Expected polygon footprints")
            features.append({"attributes": feature["properties"], "polygons": polygons})
        payload = {
            "epsg": data.crs.to_epsg(),
            "features": features,
            "threads": cpu_workers() if threads is None else threads,
        }
        request.write_text(json.dumps(payload, allow_nan=False, default=str), encoding="utf-8")
        execute([EXECUTABLE, str(request), str(cloud), str(tmp)], log)
        cityjson.postprocess(tmp, tile_id, expected=len(data))
        objects = cityjson.load(tmp)["CityObjects"]
        missing = sum(bool(o.get("attributes", {}).get("facet_issues")) for o in objects.values())
        if missing:
            warn(f"Tile {tile_id}: {missing} buildings have missing geometry. See facet_issues.")
        tmp.replace(output)
