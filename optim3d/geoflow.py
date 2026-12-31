"""GeoFlow adapter. Each invocation has a private working directory."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from ._geoflow_image import IMAGE, IMAGE_ID, download
from .cityjson import postprocess
from .execution import execute

CONFIG = Path(__file__).parent / "config"
DEFAULT_ENGINE = "geoflow-docker"
ENGINES = (DEFAULT_ENGINE, "geoflow")


def uses_docker(engine):
    # The all-in-one image already contains the same GeoFlow release.
    return engine == DEFAULT_ENGINE and os.environ.get("OPTIM3D_BUNDLED_GEOFLOW") != "1"


def executable(engine):
    if engine not in ENGINES:
        raise ValueError(f"Unknown reconstruction engine {engine}")
    return "docker" if uses_docker(engine) else "geof"


def _inspect():
    result = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        if any(message in result.stderr.lower() for message in ("no such image", "no such object")):
            return None
        raise RuntimeError(f"Check Docker access and start the daemon. {result.stderr.strip()}")
    if result.stdout.strip() != IMAGE_ID:
        raise RuntimeError(f"{IMAGE} does not match the official GeoFlow release")
    return IMAGE_ID


def image_id():
    """Provision the official Docker image once on the user's Docker daemon."""
    if _inspect():
        return IMAGE_ID
    print(f"Downloading {IMAGE} (104 MB) for first use...", file=sys.stderr)
    with tempfile.TemporaryDirectory() as work:
        archive = Path(work) / "geoflow.tar"
        download(archive)
        result = subprocess.run(
            ["docker", "load", "--input", str(archive)], capture_output=True, text=True, check=False
        )
        if result.returncode or not _inspect():
            raise RuntimeError(f"Could not load {IMAGE}. {result.stderr.strip()}")
    return IMAGE_ID


def docker_command(work, footprint, cloud, output):
    args = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--platform=linux/amd64",
        "--network=none",
        "--entrypoint=/usr/local/bin/geof",
        "--workdir=/job",
        "--volume",
        f"{footprint.parent}:/footprints:ro",
        "--volume",
        f"{cloud.parent}:/cloud:ro",
        "--volume",
        f"{work}:/job:rw",
    ]
    if hasattr(os, "getuid"):
        args.extend(["--user", f"{os.getuid()}:{os.getgid()}"])
    return [
        *args,
        IMAGE_ID,
        "reconstruct.json",
        f"--input_footprint=/footprints/{footprint.name}",
        f"--input_pointcloud=/cloud/{cloud.name}",
        f"--output_cityjson=/job/{output.name}",
    ]


def reconstruct(tile_id, footprint, cloud, output, crs, log, *, expected=None, docker=False):
    epsg = crs.to_epsg()
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        tmp = Path(work) / output.name
        for name in ("reconstruct.json", "reconstruct_.json"):
            config = json.loads((CONFIG / name).read_text(encoding="utf-8"))
            params = config["globals"]
            params["output_cj_referenceSystem"][2] = (
                f"https://www.opengis.net/def/crs/EPSG/0/{epsg}"
            )
            params["output_cj_referenceDate"][2] = ""
            if "output_ogr_EPSG" in params:
                params["output_ogr_EPSG"][2] = epsg
            (Path(work) / name).write_text(json.dumps(config), encoding="utf-8")
        execute(
            docker_command(work, footprint, cloud, output)
            if docker
            else [
                "geof",
                "reconstruct.json",
                f"--input_footprint={footprint}",
                f"--input_pointcloud={cloud}",
                f"--output_cityjson={tmp}",
            ],
            log,
            cwd=work,
        )
        postprocess(tmp, tile_id, expected=expected)
        tmp.replace(output)
