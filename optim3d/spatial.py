"""Partition by centroid ownership. Processing windows may overlap."""

from __future__ import annotations

import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from warnings import warn

import geopandas as gpd
import numpy as np
import shapely
from pyproj import CRS
from shapely.geometry import box


@dataclass(frozen=True)
class Leaf:
    bounds: tuple
    rows: np.ndarray


def partition(
    x, y, bounds, limit=3500, *, max_depth=24, weights=None, budget=None
) -> Iterator[Leaf]:
    """Visit leaves in a stable order. Midpoints belong to the upper/right half."""
    if limit < 1 or (budget is not None and (budget < 1 or weights is None)):
        raise ValueError("Invalid tile capacity or weight budget")
    stack = [(tuple(bounds), np.arange(len(x)), 0)]
    while stack:
        bounds, rows, depth = stack.pop()
        if len(rows) <= limit and (budget is None or weights[rows].sum() <= budget):
            yield Leaf(bounds, rows)
            continue
        left, bottom, right, top = bounds
        mx, my = (left + right) / 2, (bottom + top) / 2
        xs, ys = x[rows], y[rows]
        if (
            depth >= max_depth
            or not left < mx < right
            or not bottom < my < top
            or (np.ptp(xs) == 0 and np.ptp(ys) == 0)
        ):
            warn(
                f"Unsplittable tile exceeds capacity ({len(rows)} buildings at depth {depth})",
                stacklevel=2,
            )
            yield Leaf(bounds, rows)
            continue
        quadrant = (xs >= mx).astype(np.uint8) + 2 * (ys >= my).astype(np.uint8)
        children = [
            (left, bottom, mx, my),
            (mx, bottom, right, my),
            (left, my, mx, top),
            (mx, my, right, top),
        ]
        for q in reversed(range(4)):
            stack.append((children[q], rows[quadrant == q], depth + 1))


def metric_crs(value):
    crs = CRS.from_user_input(value)
    if not crs.is_projected or any(axis.unit_conversion_factor != 1 for axis in crs.axis_info[:2]):
        raise ValueError("Choose a projected CRS in metres with --crs")
    if not crs.to_epsg():
        raise ValueError("GeoFlow output requires a project CRS with an EPSG code")
    return crs


def download_osm(bounds, save=None):
    west, south, east, north = bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("Expected --osm WEST SOUTH EAST NORTH in degrees")
    try:
        import osmnx as ox
    except ImportError as exc:
        raise ValueError("Install optim3d[osm] to download footprints") from exc
    data = ox.features.features_from_bbox(bounds, tags={"building": True})
    data = data[data.geom_type.isin(["Polygon", "MultiPolygon"])].reset_index()
    if save:
        data.to_file(save, index=False)
    return data


def prepare_buildings(data, crs=None, id_field=None):
    if data.empty or data.crs is None:
        raise ValueError("Footprints must be nonempty and have a CRS")
    if (
        not data.geom_type.isin(["Polygon", "MultiPolygon"]).all()
        or data.is_empty.any()
        or not data.is_valid.all()
    ):
        raise ValueError("Invalid, empty or non-polygon building geometry")
    target = metric_crs(crs or (data.estimate_utm_crs() if data.crs.is_geographic else data.crs))
    data = data.to_crs(target).reset_index(drop=True)
    if not np.isfinite(data.bounds.to_numpy()).all() or not data.is_valid.all():
        raise ValueError("Footprint projection produced invalid coordinates")
    key = id_field or ("OIDN" if "OIDN" in data else None)
    if key:
        if (
            key not in data
            or data[key].isna().any()
            or data[key].astype(str).str.strip().eq("").any()
            or data[key].astype(str).duplicated().any()
        ):
            raise ValueError(f"Missing, blank or duplicate building IDs in {key}")
        data["OIDN"] = data[key]
    else:
        data["OIDN"] = np.arange(1, len(data) + 1)
    return data


def _write_layer(data, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as work:
        tmp = Path(work) / path.name
        # GeoFlow 2022 ships a GDAL reader that predates GeoPackage 1.4.
        data.to_file(tmp, driver="GPKG", index=False, dataset_options={"VERSION": "1.2"})
        tmp.replace(path)


def write_tiles(
    data,
    folder: Path,
    grid_path: Path,
    areas_path: Path,
    *,
    limit=3500,
    buffer=10,
    max_vertices=None,
):
    if not np.isfinite(buffer) or buffer < 0:
        raise ValueError("Buffer must be a nonnegative distance in metres")
    if grid_path == areas_path:
        raise ValueError("Quadtree and processing areas need distinct output paths")
    points = data.geometry.centroid
    weights = shapely.get_num_coordinates(data.geometry.array) if max_vertices else None
    leaves = partition(
        points.x.to_numpy(),
        points.y.to_numpy(),
        data.total_bounds,
        limit,
        weights=weights,
        budget=max_vertices,
    )
    grid, areas = [], []
    for tile_id, leaf in enumerate(leaves):
        grid.append(
            {"tile_id": tile_id, "buildings": len(leaf.rows), "geometry": box(*leaf.bounds)}
        )
        if not len(leaf.rows):
            continue
        group = data.iloc[leaf.rows]
        left, bottom, right, top = group.total_bounds
        area = box(left - buffer, bottom - buffer, right + buffer, top + buffer)
        areas.append({"tile_id": tile_id, "buildings": len(group), "geometry": area})
        _write_layer(group, folder / f"tile_{tile_id}.gpkg")
    for records, path in [(grid, grid_path), (areas, areas_path)]:
        _write_layer(gpd.GeoDataFrame(records, crs=data.crs), path)
    return [area["tile_id"] for area in areas]


def read_areas(path):
    frame = gpd.read_file(path)
    if frame.empty or not frame.crs or frame.is_empty.any() or not frame.is_valid.all():
        raise ValueError(f"Expected nonempty, valid processing areas with CRS in {path}")
    if "tile_id" not in frame:
        if "node" not in frame:
            raise ValueError(
                "Processing areas require tile_id (legacy node accepted). Re-run index2d."
            )
        frame = frame.rename(columns={"node": "tile_id"})
    ids = frame.tile_id
    if (
        ids.isna().any()
        or ids.duplicated().any()
        or not ids.astype(str).str.fullmatch(r"[0-9]+").all()
    ):
        raise ValueError("Processing area IDs must be unique nonnegative integers")
    frame["tile_id"] = ids.astype("int64")
    return frame.set_index("tile_id").sort_index()
