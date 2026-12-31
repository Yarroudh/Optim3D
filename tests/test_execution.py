import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from examples.sample import sample
from optim3d import Project, cityjson, execution, geoflow
from optim3d.cli import cli


def model():
    return {
        "type": "CityJSON",
        "version": "1.1",
        "vertices": [],
        "CityObjects": {
            "1": {"type": "Building", "children": ["2"]},
            "2": {"type": "BuildingPart", "parents": ["1"]},
        },
    }


def test_post_atomic_and_idempotent(tmp_path):
    project = Project(tmp_path)
    project.prepare()
    path = project.model_file(8)
    path.write_text(json.dumps(model()))
    junk = project.city / ".DS_Store"
    junk.write_text("unchanged")
    project.post()
    previous = path.read_bytes()
    project.post()
    assert path.read_bytes() == previous
    assert cityjson.load(path)["CityObjects"]["T8_2"]["parents"] == ["T8_1"]
    assert junk.read_text() == "unchanged"
    data = model()
    del data["CityObjects"]["2"]
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="reference"):
        project.post()
    assert path.read_text() == json.dumps(data)


def test_native_error_logging(tmp_path):
    log = tmp_path / "folder with spaces" / "failure.log"
    with pytest.raises(RuntimeError, match="code 42"):
        execution.execute([sys.executable, "-c", "print('oops');raise SystemExit(42)"], log)
    assert "oops" in log.read_text()


def test_tile_failures_and_resume(tmp_path, monkeypatch):
    attempted = []
    monkeypatch.setattr(execution, "sleep", lambda delay: None)

    def path(i):
        return tmp_path / f"tile_{i}"

    def job(i):
        attempted.append(i)
        if i == 3 and attempted.count(i) <= 2:
            raise RuntimeError("native error")
        path(i).write_text("ok")

    with execution.journal(tmp_path) as db:
        args = (db, "tile3d", [0, 3], job, lambda i: [i], path)
        with pytest.raises(RuntimeError, match="tile 3"):
            execution.run_tasks(*args, max_workers=1, retries=1)
        assert attempted == [0, 3, 3]
        assert "1 completed" in execution.run_tasks(*args, retry_failed=True)
        assert "2 skipped" in execution.run_tasks(*args, resume=True)
        path(0).write_text("bad output")
        assert "1 completed" in execution.run_tasks(*args, resume=True)
        assert attempted == [0, 3, 3, 3, 0]


def test_legacy_config(tmp_path):
    p = Project(tmp_path, folder_structure="folder_structure.xml")
    p.prepare(model="buildings", pointcloud_tiles="clouds")
    loaded = Project(tmp_path)
    assert loaded.city == tmp_path / "buildings" / "cityjson"
    assert loaded.cloud(8) == tmp_path / "clouds" / "tile_8.las"


def test_cli_errors_and_options(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.setattr("shutil.which", lambda name: None)
    for args in [
        ["index2d"],
        ["index2d", "--max", "0"],
        ["tile3d"],
        ["reconstruct"],
        ["doctor"],
        ["index3d", str(tmp_path)],
        ["validate"],
    ]:
        base = [] if args[0] == "doctor" else ["--output", str(tmp_path / "out")]
        result = runner.invoke(cli, args + base)
        assert result.exit_code != 0 and "Error" in result.output
    assert (
        runner.invoke(cli, ["prepare", "--output", str(tmp_path), "--model", "custom"]).exit_code
        == 0
    )
    assert Project(tmp_path).city == tmp_path / "custom" / "cityjson"


def test_pipeline_and_adapter(tmp_path, monkeypatch):
    """Simulate executable boundaries while exercising file and project logic."""
    footprints, cloud = sample(tmp_path)
    monkeypatch.chdir(tmp_path)
    Path("reconstruct.json").write_text("mine")
    project = Project(tmp_path / "project with spaces")
    project.prepare(model="models", pointcloud_tiles="clouds")
    monkeypatch.setattr("shutil.which", lambda name: name)
    fail = {3}

    def fake_build(files, folder, config, log, force):
        info = {"points": 3600, "srs": {"horizontal": "31370"}}
        (folder / "ept.json").write_text(json.dumps(info))
        for sub in ("ept-data", "ept-hierarchy"):
            (folder / sub).mkdir(exist_ok=True)
        return info

    def fake_crop(index, destination, *args):
        destination.write_bytes(cloud.read_bytes())

    def fake_execute(args, log, cwd):
        assert args[0] == "geof"
        assert Path(cwd) != tmp_path
        assert (Path(cwd) / "reconstruct_.json").is_file()
        path = Path(args[-1].split("=", 1)[1])
        tile = int(path.name.split("_")[1].split(".")[0])
        assert args[2] == f"--input_footprint={project.footprint(tile)}"
        assert args[3] == f"--input_pointcloud={project.cloud(tile)}"
        if tile in fail:
            raise RuntimeError("GeoFlow failed")
        path.write_text(json.dumps(model()))

    monkeypatch.setattr("optim3d.pointcloud.build_index", fake_build)
    monkeypatch.setattr("optim3d.pointcloud.crop", fake_crop)
    monkeypatch.setattr(geoflow, "execute", fake_execute)
    args = [
        "run",
        "--engine",
        "geoflow",
        "--footprints",
        str(footprints),
        "--pointcloud",
        str(cloud),
        "--output",
        str(project.root),
        "--max",
        "1",
        "--workers",
        "2",
    ]
    runner = CliRunner()
    first = runner.invoke(cli, args)
    assert first.exit_code == 1 and "tile 3: GeoFlow failed" in first.output, first.output
    assert project.status()[1][3] == "failed"
    fail.clear()
    second = runner.invoke(cli, args + ["--resume"])
    assert second.exit_code == 0, second.output
    assert "1 skipped" in second.output
    assert "Validated 2 tiles" in second.output
    assert Path("reconstruct.json").read_text() == "mine"
    assert "T3_1" in cityjson.load(project.model_file(3))["CityObjects"]
    assert "2 skipped" in project.reconstruct(engine="geoflow", resume=True)
    project.tile()
    with pytest.raises(ValueError, match="reconstruct"):
        project.validate()


def test_partial_reconstruction_rejected(tmp_path):
    path = tmp_path / "tile_5.city.json"
    path.write_text(json.dumps(model()))
    with pytest.raises(ValueError, match="Expected 2 buildings, found 1"):
        cityjson.postprocess(path, 5, expected=2)
    assert json.loads(path.read_text()) == model()


def test_docker_geoflow(tmp_path, monkeypatch):
    folder = tmp_path / "project with spaces"
    folder.mkdir()

    def execute(args, log, cwd):
        assert args[0:2] == ["docker", "run"]
        assert "--network=none" in args
        assert "--entrypoint=/usr/local/bin/geof" in args
        assert f"{folder}:/footprints:ro" in args
        assert f"{folder}:/cloud:ro" in args
        assert f"{cwd}:/job:rw" in args
        assert "--input_footprint=/footprints/tile_2.gpkg" in args
        assert "--input_pointcloud=/cloud/tile_2.las" in args
        assert args[-1] == "--output_cityjson=/job/tile_2.city.json"
        config = json.loads((Path(cwd) / "reconstruct.json").read_text())
        assert config["globals"]["output_cj_referenceSystem"][2].endswith("/28992")
        data = model()
        data["metadata"] = {"referenceDate": "", "identifier": ""}
        (Path(cwd) / "tile_2.city.json").write_text(json.dumps(data))

    from pyproj import CRS

    monkeypatch.setattr(geoflow, "execute", execute)
    result = folder / "tile_2.city.json"
    geoflow.reconstruct(
        2,
        folder / "tile_2.gpkg",
        folder / "tile_2.las",
        result,
        CRS.from_epsg(28992),
        folder / "test.log",
        docker=True,
        expected=1,
    )
    assert cityjson.load(result)["metadata"] == {}
    assert "T2_1" in cityjson.load(result)["CityObjects"]
