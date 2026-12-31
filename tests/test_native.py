"""Exercise the actual command-line tools when installed."""

import shutil

import laspy
import numpy as np
import pytest

from examples.sample import sample
from optim3d import Project


@pytest.mark.skipif(
    not all(map(shutil.which, ["pdal", "entwine"])), reason="Requires PDAL and Entwine"
)
@pytest.mark.parametrize("reprojection", [None, 32631])
def test_native(tmp_path, reprojection):
    footprints, cloud = sample(tmp_path)
    project = Project(tmp_path / "my project")
    project.index_footprints(footprints, limit=1)
    project.index_pointcloud(cloud, threads=2, reprojection=reprojection)
    assert "2 completed" in project.tile(max_workers=2)
    for i in [0, 3]:
        points = laspy.read(project.cloud(i))
        assert set(points.classification) == {2, 6}
        assert points.header.parse_crs().to_epsg() == 31370
        assert np.min(points.x) >= 99990 + i * 10
    assert "2 skipped" in project.tile(resume=True)
    if shutil.which("geof"):
        project.reconstruct(engine="geoflow")
        project.validate()
