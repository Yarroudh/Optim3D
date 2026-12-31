import json

import geopandas as gpd
import numpy as np
import pytest
from pyproj import CRS
from shapely.geometry import box

from examples.sample import sample
from optim3d import Project, pointcloud, spatial


def test_partition_boundaries_and_budget():
    x = np.array([0.0, 1.0, 2.0, 3.0, 4.0])
    y = np.array([2.0, 2.0, 2.0, 2.0, 2.0])
    leaves = list(spatial.partition(x, y, (0, 0, 4, 4), weights=np.ones(5), budget=1))
    assert sorted(row for leaf in leaves for row in leaf.rows) == list(range(5))
    assert all(len(leaf.rows) <= 1 for leaf in leaves)
    with pytest.warns(UserWarning, match="Unsplittable"):
        identical = list(spatial.partition(y, y, (0, 0, 4, 4), 1))
    assert len(identical[0].rows) == 5


def test_sparse_tiles_and_resume(tmp_path):
    path, _ = sample(tmp_path)
    p = Project(tmp_path / "my project")
    p.index_footprints(path, limit=1)
    areas = spatial.read_areas(p.root / "processing_areas.gpkg")
    assert areas.index.tolist() == [0, 3]
    assert areas.crs.to_epsg() == 31370
    assert gpd.read_file(p.root / "quadtree.gpkg").crs == areas.crs
    assert [gpd.read_file(p.footprint(i)).OIDN.item() for i in areas.index] == [5, 8]
    assert "Reusing" in p.index_footprints(path, limit=1, resume=True)
    p.footprint(3).unlink()
    assert "Indexed" in p.index_footprints(path, limit=1, resume=True)
    assert p.footprint(3).is_file()
    assert "1 tiles" in p.index_footprints(path, resume=True)
    assert [row[0] for row in p.status()] == [0]
    with pytest.raises(ValueError, match="tile3d"):
        p.validate()


def test_crossing_footprints_have_one_owner(tmp_path):
    path = tmp_path / "source.gpkg"
    data = gpd.GeoDataFrame(
        {"key": ["a", "b", "c"]},
        geometry=[box(0, 0, 1, 1), box(4, 4, 6, 6), box(9, 9, 10, 10)],
        crs=32631,
    )
    data.to_file(path)
    p = Project(tmp_path / "output")
    p.index_footprints(path, id_field="key", limit=1)
    areas = spatial.read_areas(p.root / "processing_areas.gpkg")
    ids = []
    for i, area in areas.iterrows():
        tile = gpd.read_file(p.footprint(i))
        assert tile.within(area.geometry).all()
        ids.extend(tile.OIDN)
    assert sorted(ids) == ["a", "b", "c"]


def test_bounds_in_source_crs():
    data = gpd.GeoDataFrame(geometry=[box(4.0, 50.0, 4.01, 50.01)], crs=4326)
    projected = spatial.prepare_buildings(data)
    assert projected.crs.to_epsg() == 32631
    source = CRS.from_epsg(4326)
    bounds = pointcloud.windows(projected, source)[0]
    assert bounds == pytest.approx([4, 50, 4.01, 50.01], abs=0.001)
    stages = json.loads(pointcloud.pipeline("index", "output", bounds, source, projected.crs))[
        "pipeline"
    ]
    assert stages[1]["out_srs"] == "EPSG:32631"
    with pytest.raises(ValueError, match="Missing EPT"):
        pointcloud.ept_crs({})


def test_invalid_inputs(tmp_path):
    data = gpd.GeoDataFrame({"OIDN": [1, 1]}, geometry=[box(0, 0, 1, 1)] * 2, crs=31370)
    with pytest.raises(ValueError, match="duplicate"):
        spatial.prepare_buildings(data)
    with pytest.raises(ValueError, match="projected"):
        spatial.metric_crs(4326)
    with pytest.raises(ValueError, match="WEST"):
        spatial.download_osm((5, 51, 6, 50))
    options = tmp_path / "options.json"
    options.write_text('{"span": 64}')
    assert pointcloud.entwine_options(kwargs=options)["span"] == 64
    options.write_text('{"output":"oops"}')
    with pytest.raises(ValueError, match="JSON object"):
        pointcloud.entwine_options(kwargs=options)


def test_per_building_coverage(tmp_path):
    path, cloud = sample(tmp_path)
    data = gpd.read_file(path)
    pointcloud.check_coverage(cloud, data)
    data.loc[1, "geometry"] = box(100012, 100012, 100014, 100014)
    with pytest.raises(ValueError, match=r"1 footprints.*8"):
        pointcloud.check_coverage(cloud, data)
