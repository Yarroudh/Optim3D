"""Exercise the actual command-line tools when installed."""

import shutil

import laspy
import numpy as np
import pytest
from click.testing import CliRunner

from optim3d import Project
from optim3d.cli import cli
from tests.sample import sample


@pytest.mark.skipif(
    not all(map(shutil.which, ["pdal", "entwine", "optim3d-facet"])),
    reason="Requires PDAL, Entwine and Facet",
)
def test_facet_run_workers(tmp_path):
    footprints, cloud = sample(tmp_path)
    project = Project(tmp_path / "parallel")
    result = CliRunner().invoke(
        cli,
        [
            "run",
            "--workers",
            "2",
            "--footprints",
            str(footprints),
            "--pointcloud",
            str(cloud),
            "--output",
            str(project.root),
        ],
    )
    assert result.exit_code == 0, result.output
    log = project.logs / "reconstruct_0.log"
    assert "Reconstruction threads = 2" in log.read_text()
    before = project.model_file(0).read_bytes()
    project.reconstruct(max_workers=1)
    assert "Reconstruction threads = 1" in log.read_text()
    assert project.model_file(0).read_bytes() == before


@pytest.mark.skipif(
    not all(map(shutil.which, ["pdal", "entwine"])), reason="Requires PDAL and Entwine"
)
@pytest.mark.parametrize("reprojection", [None, 32631])
def test_pipeline(tmp_path, reprojection):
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
    if shutil.which("optim3d-facet"):
        assert "2 completed" in project.reconstruct(engine="facet", max_workers=1, resume=True)
        assert "2 skipped" in project.reconstruct(max_workers=4, resume=True)
        project.validate(coverage=True)
