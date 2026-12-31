"""Fetch the pinned upstream Docker archive for the host CLI and Docker build."""

import hashlib
import json
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen

IMAGE = "geoflow3d/lod22-reconstruct:2022.06.17"
IMAGE_ID = "sha256:dcbba7db553c7fd15255e752c135f067b43171b91006c052a5b44f0d9b841ad8"
URL = (
    "https://github.com/geoflow3d/geoflow-bundle/releases/download/"
    "2022.06.17/lod22-reconstruct-2022.06.17-docker.tar"
)
SHA256 = "e4c170051d99219c67725129fbfc3813d3144bcf22eb77213dee90d082bd1109"


def download(path):
    digest = hashlib.sha256()
    with urlopen(URL, timeout=90) as response, path.open("wb") as file:
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
            file.write(chunk)
    if digest.hexdigest() != SHA256:
        raise RuntimeError("GeoFlow download failed its SHA-256 integrity check")


if __name__ == "__main__":
    # Build stage only. This pinned image contains two additive layers, no whiteouts.
    with tempfile.TemporaryDirectory() as work:
        archive = Path(work) / "geoflow.tar"
        download(archive)
        with tarfile.open(archive) as image:
            [manifest] = json.load(image.extractfile("manifest.json"))
            for name in manifest["Layers"]:
                with tarfile.open(fileobj=image.extractfile(name)) as layer:
                    layer.extractall("/geo", filter="data")
