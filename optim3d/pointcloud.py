"""Entwine indexing and CRS-aware PDAL cropping."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import laspy
import numpy as np
import shapely
from pyproj import CRS, Transformer

from .execution import execute

EXTRA = {
    "tmp",
    "dataType",
    "hierarchyType",
    "span",
    "allowOriginId",
    "bounds",
    "schema",
    "trustHeader",
    "absolute",
    "scale",
    "run",
    "subset",
    "overflowDepth",
    "hierarchyStep",
    "deep",
    "hammer",
}


def entwine_options(srs=None, reprojection=None, kwargs=None, **options):
    config = {}
    if kwargs:
        config = json.loads(Path(kwargs).read_text(encoding="utf-8"))
        if not isinstance(config, dict) or not config.keys() <= EXTRA:
            raise ValueError(
                f"Entwine options must be a JSON object with keys from {sorted(EXTRA)}"
            )
    if reprojection:
        config["reprojection"] = {"out": CRS.from_user_input(reprojection).to_string()}
        if srs:
            config["reprojection"]["in"] = CRS.from_user_input(srs).to_string()
    elif srs:
        config["srs"] = CRS.from_user_input(srs).to_string()
    unknown = options.keys() - {"threads", "maxNodeSize", "minNodeSize", "cacheSize"}
    if unknown:
        raise ValueError(f"Unknown Entwine options {sorted(unknown)}")
    config.update({k: v for k, v in options.items() if v is not None})
    return config


def sources(path):
    if path.is_file():
        return [path]
    files = sorted(
        p for p in path.iterdir() if p.is_file() and p.suffix.lower() in {".las", ".laz"}
    )
    if not files:
        raise ValueError(f"No LAS or LAZ files found in {path}")
    return files


def build_index(files, folder, config, log, force):
    props = dict(config, input=[str(p) for p in files], output=str(folder), force=force)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "config.json"
        path.write_text(json.dumps(props), encoding="utf-8")
        execute(["entwine", "build", "-c", str(path)], log)
    return read_ept(folder / "ept.json")


def read_ept(path):
    info = json.loads(path.read_text(encoding="utf-8"))
    if (
        info.get("points", 0) <= 0
        or not (path.parent / "ept-data").is_dir()
        or not (path.parent / "ept-hierarchy").is_dir()
    ):
        raise ValueError(f"Empty or incomplete point cloud index at {path}")
    return info


def ept_crs(info, override=None):
    if override:
        return CRS.from_user_input(override)
    srs = info.get("srs") or {}
    if srs.get("horizontal"):
        return CRS.from_user_input(f"{srs.get('authority') or 'EPSG'}:{srs['horizontal']}")
    if srs.get("wkt"):
        return CRS.from_wkt(srs["wkt"]).to_2d()
    raise ValueError("Missing EPT coordinate system. Supply --crs to tile3d.")


def windows(areas, source):
    bounds = areas.bounds.to_numpy()
    transform = Transformer.from_crs(areas.crs, source, always_xy=True)
    return {
        int(i): transform.transform_bounds(*row, densify_pts=21, errcheck=True)
        for i, row in zip(areas.index, bounds)
    }


def pipeline(index, path, bounds, source, target):
    left, bottom, right, top = bounds
    if not np.isfinite(bounds).all() or left >= right or bottom >= top:
        raise ValueError(f"Invalid crop bounds {bounds}")
    steps = [
        {
            "type": "readers.ept",
            "filename": str(index),
            "override_srs": source.to_string(),
            "bounds": f"([{left},{right}],[{bottom},{top}])",
            "requests": 2,
        }
    ]
    if not source.equals(target):
        steps.append(
            {
                "type": "filters.reprojection",
                "in_srs": source.to_string(),
                "out_srs": target.to_string(),
            }
        )
    steps.append(
        {
            "type": "writers.las",
            "filename": str(path),
            "a_srs": target.to_string(),
            "offset_x": "auto",
            "offset_y": "auto",
            "offset_z": "auto",
            "scale_x": 0.001,
            "scale_y": 0.001,
            "scale_z": 0.001,
        }
    )
    return json.dumps({"pipeline": steps})


def inspect_las(path, target, *, classes=True):
    with laspy.open(path) as las:
        count = las.header.point_count
        crs = las.header.parse_crs()
        if not count:
            raise ValueError(f"Empty point cloud {path}")
        if crs is None or not crs.to_2d().equals(target):
            raise ValueError(f"Point cloud CRS does not match {target.to_string()} in {path}")
        if classes:
            missing = {2, 6}
            for points in las.chunk_iterator(250000):
                missing.difference_update(np.unique(points.classification))
                if not missing:
                    break
            if missing:
                raise ValueError(
                    f"Missing ground/building classifications {sorted(missing)} in {path}"
                )
        return count


def check_coverage(path, footprints):
    """Check each polygon against building-class returns without loading a whole LAS."""
    remaining = np.ones(len(footprints), dtype=bool)
    with laspy.open(path) as las:
        for chunk in las.chunk_iterator(100000):
            roofs = np.asarray(chunk.classification) == 6
            if not roofs.any():
                continue
            points = shapely.points(np.asarray(chunk.x)[roofs], np.asarray(chunk.y)[roofs])
            _, hits = footprints.sindex.query(points, predicate="intersects")
            remaining[hits] = False
            if not remaining.any():
                return
    ids = footprints.loc[remaining, "OIDN"].head(10).tolist()
    raise ValueError(
        f"{remaining.sum()} footprints without class 6 points in {path}. First IDs: {ids}"
    )


def crop(index, destination, bounds, source, target, log):
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        path = Path(work) / destination.name
        execute(
            ["pdal", "pipeline", "--stdin"],
            log,
            stdin=pipeline(index, path, bounds, source, target),
        )
        count = inspect_las(path, target)
        path.replace(destination)
        return f"{count} points"
