"""Integration checks using the Rust executable and real LAS records."""

import json
import shutil
from collections import Counter

import geopandas as gpd
import laspy
import numpy as np
import pytest
from click.testing import CliRunner
from shapely.geometry import MultiPolygon, Polygon, box

from optim3d import facet
from optim3d.cli import cli
from tests.sample import sample

requires_rust = pytest.mark.skipif(
    not shutil.which(facet.EXECUTABLE), reason="Build optim3d-facet first"
)


def test_facet_cli():
    for command in ["reconstruct", "doctor", "run"]:
        result = CliRunner().invoke(cli, [command, "--help"])
        assert result.exit_code == 0 and "facet" in result.output


def test_facet_worker_budget(monkeypatch):
    monkeypatch.setattr(facet, "cpu_workers", lambda: 7)
    monkeypatch.setattr(facet, "workers", lambda: 3)
    assert facet.parallelism(1) == (1, 7)
    assert facet.parallelism(2, 8) == (2, 4)
    assert facet.parallelism(20, 1) == (1, 1)
    assert facet.parallelism(20) == (3, 2)
    with pytest.raises(ValueError, match="positive"):
        facet.parallelism(2, 0)


@requires_rust
def test_gable_and_precision(tmp_path):
    footprints, cloud = sample(tmp_path)
    data = gpd.read_file(footprints)
    data["OIDN"] = ["005", "008"]
    data.loc[0, "geometry"] = Polygon(
        [
            (100000, 100000),
            (100000.0002, 100000),
            (100010, 100000),
            (100010, 100010),
            (100000, 100010),
        ]
    )
    las = laspy.read(cloud)
    las.z = np.where(
        las.classification == 6,
        np.where(las.x < 100020, 45.0 - abs(np.asarray(las.x) - 100005), 40.0),
        30.0,
    )
    las.write(cloud)
    path = tmp_path / "model.json"
    log = tmp_path / "facet.log"
    facet.reconstruct(7, data, cloud, path, log, threads=1)
    model = json.loads(path.read_text())
    objects = model["CityObjects"]
    assert objects["T7_B0"]["attributes"]["OIDN"] == "005"
    part = objects["T7_P0_0"]
    assert part["attributes"]["roof_type"] == "ridge"
    assert part["attributes"]["fit_mae"] < 0.01
    assert objects["T7_B0"]["geometry"][0]["lod"] == "0"
    assert len(objects["T7_B0"]["children"]) == 1
    levels = {g["lod"]: g for g in part["geometry"]}
    assert set(levels) == {"1.2", "1.3", "2.2"}
    for lod in ["1.2", "1.3"]:
        assert levels[lod]["semantics"]["values"][0].count(1) == 1
    assert len({tuple(v) for v in model["vertices"]}) == len(model["vertices"])
    geometry = levels["2.2"]
    assert geometry["lod"] == "2.2" and geometry["type"] == "Solid"
    assert geometry["semantics"]["values"][0].count(1) == 2
    edges = Counter()
    for face in geometry["boundaries"][0]:
        for ring in face:
            edges.update(zip(ring, ring[1:] + ring[:1]))
    assert all(n == 1 and edges[b, a] == 1 for (a, b), n in edges.items())
    roof = [
        face[0]
        for face, kind in zip(geometry["boundaries"][0], geometry["semantics"]["values"][0])
        if kind == 1
    ]
    ridge = set(roof[0]) & set(roof[1])
    assert len(ridge) == 2
    assert all(model["vertices"][i][2] == 45000 for i in ridge)
    assert max(v[2] for v in model["vertices"]) == 45000
    first = path.read_bytes()
    facet.reconstruct(7, data, cloud, path, log, threads=2)
    assert "Reconstruction threads = 1" in log.read_text()
    assert "Reconstruction threads = 2" in log.read_text()
    assert path.read_bytes() == first


@requires_rust
def test_multibatch_assignment(tmp_path):
    footprints, cloud = sample(tmp_path)
    data = gpd.read_file(footprints)
    las = laspy.read(cloud)
    # Put the second roof after a full batch of ground returns.
    ground = np.flatnonzero(las.classification == 2)[0]
    ids = np.r_[
        np.flatnonzero(las.x < 100020), np.full(65536, ground), np.flatnonzero(las.x >= 100020)
    ]
    las.points = las.points[ids]
    las.write(cloud)
    path = tmp_path / "facet.json"
    facet.reconstruct(0, data, cloud, path, tmp_path / "facet.log", threads=2)
    objects = json.loads(path.read_text())["CityObjects"]
    for i in range(2):
        assert objects[f"T0_P{i}_0"]["attributes"]["roof_points"] == 121


@requires_rust
def test_multipart_and_sparse(tmp_path):
    footprints, cloud = sample(tmp_path)
    data = gpd.read_file(footprints)
    data.loc[0, "geometry"] = MultiPolygon(data.geometry.tolist())
    data.loc[1, "geometry"] = box(100018, 100018, 100022, 100022)
    path = tmp_path / "model.json"
    with pytest.warns(UserWarning, match="missing geometry"):
        facet.reconstruct(0, data, cloud, path, tmp_path / "facet.log")
    objects = json.loads(path.read_text())["CityObjects"]
    assert len(objects["T0_B0"]["children"]) == 2
    assert objects["T0_B1"]["attributes"]["facet_issues"] == ["insufficient_roof_points"]
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match="exited"):
        facet.reconstruct(0, data.iloc[1:], cloud, path, tmp_path / "facet.log")
    assert path.read_bytes() == before


def check_flat_roofs(model, building_id, expected):
    transform = model["transform"]
    vertices = np.asarray(model["vertices"]) * transform["scale"] + transform["translate"]
    objects = model["CityObjects"]
    (child,) = objects[building_id]["children"]
    geometries = objects[child]["geometry"]
    assert {g["lod"] for g in geometries} == {"1.2", "1.3", "2.2"}
    for geom in geometries:
        assert geom["type"] == "Solid"
        (shell,) = geom["boundaries"]
        (labels,) = geom["semantics"]["values"]
        assert len(labels) == len(shell)
        (roof,) = [
            face
            for face, label in zip(shell, labels)
            if geom["semantics"]["surfaces"][label]["type"] == "RoofSurface"
        ]
        assert all(np.allclose(vertices[r, 2], 40.0) for r in roof)
        poly = Polygon(vertices[roof[0], :2], [vertices[h, :2] for h in roof[1:]])
        assert poly.is_valid and poly.equals(expected)


@requires_rust
def test_flat_roof_coverage(tmp_path):

    footprints, cloud = sample(tmp_path)
    data = gpd.read_file(footprints)
    data["OIDN"] = ["ign_0", "ign_1"]
    facet.reconstruct(0, data, cloud, tmp_path / "facet.json", tmp_path / "facet.log")
    model = json.loads((tmp_path / "facet.json").read_text())
    for i, shape in enumerate(data.geometry):
        check_flat_roofs(model, f"T0_B{i}", shape)


@requires_rust
def test_courtyard_and_large_northing(tmp_path):

    footprints, cloud = sample(tmp_path)
    data = gpd.read_file(footprints).iloc[:1].copy()
    data["OIDN"] = ["ign_0"]
    data.geometry = data.geometry.difference(box(100003, 100003, 100007, 100007)).translate(
        yoff=6000000
    )
    las = laspy.read(cloud)
    las.y = np.array(las.y) + 6000000
    las.write(cloud)
    path = tmp_path / "facet.json"
    facet.reconstruct(0, data, cloud, path, tmp_path / "facet.log")
    model = json.loads(path.read_text())
    assert np.abs(model["vertices"]).max() < 100000
    assert model["transform"]["translate"][1] >= 6100000
    check_flat_roofs(model, "T0_B0", data.geometry.iloc[0])
