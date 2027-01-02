import io
import subprocess

import pytest
from click.testing import CliRunner

from optim3d import _geoflow_image, geoflow
from optim3d.cli import cli


def test_explicit_geoflow_provisions_image_once(monkeypatch):
    monkeypatch.delenv("OPTIM3D_BUNDLED_GEOFLOW", raising=False)
    monkeypatch.setattr("shutil.which", lambda name: name)
    downloads = []
    calls = []

    def fake_download(path):
        downloads.append(path)
        path.write_bytes(b"archive")

    def docker(command, **kwargs):
        calls.append(command[1])
        if command[1] == "load":
            assert downloads[-1].read_bytes() == b"archive"
            return subprocess.CompletedProcess(command, 0)
        assert command[1:3] == ["image", "inspect"]
        if "load" not in calls:
            return subprocess.CompletedProcess(command, 1, "", "Error: No such image")
        return subprocess.CompletedProcess(command, 0, geoflow.IMAGE_ID + "\n", "")

    monkeypatch.setattr(geoflow, "download", fake_download)
    monkeypatch.setattr(subprocess, "run", docker)
    for _ in range(2):
        result = CliRunner().invoke(cli, ["doctor", "--engine", "geoflow-docker"])
        assert result.exit_code == 0, result.output
        assert geoflow.IMAGE in result.output
    assert len(downloads) == 1 and not downloads[0].exists()
    assert calls.count("load") == 1


@pytest.mark.parametrize("command", ["run", "reconstruct", "doctor"])
def test_default_engine(command):
    result = CliRunner().invoke(cli, [command, "--help"])
    assert "geoflow-docker" in result.output
    option = next(param for param in cli.commands[command].params if param.name == "engine")
    assert option.default == "facet"


def test_facet_local_and_bundled_engines_do_not_need_docker(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: name if name != "docker" else None)
    monkeypatch.setattr(geoflow, "image_id", lambda: pytest.fail("Unexpected Docker access"))
    runner = CliRunner()
    monkeypatch.delenv("OPTIM3D_BUNDLED_GEOFLOW", raising=False)
    assert runner.invoke(cli, ["doctor", "--engine", "geoflow"]).exit_code == 0
    default = runner.invoke(cli, ["doctor"])
    assert default.exit_code == 0 and "optim3d-facet" in default.output
    monkeypatch.setenv("OPTIM3D_BUNDLED_GEOFLOW", "1")
    assert runner.invoke(cli, ["doctor", "--engine", "geoflow-docker"]).exit_code == 0
    assert geoflow.executable("geoflow-docker") == "geof"


def test_download_integrity(tmp_path, monkeypatch):
    monkeypatch.setattr(_geoflow_image, "urlopen", lambda *a, **kw: io.BytesIO(b"wrong file"))
    with pytest.raises(RuntimeError, match="integrity"):
        _geoflow_image.download(tmp_path / "image.tar")


@pytest.mark.parametrize(
    "output,error", [("wrong image", ""), ("", "Cannot connect: no such file or directory")]
)
def test_bad_tag_or_offline_daemon_never_downloads(monkeypatch, output, error):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, int(bool(error)), output, error),
    )
    monkeypatch.setattr(geoflow, "download", lambda path: pytest.fail("Unexpected download"))
    with pytest.raises(RuntimeError):
        geoflow.image_id()
