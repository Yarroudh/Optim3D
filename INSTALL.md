# Installing Optim3D

## Docker (recommended)

Install Docker Desktop or Docker Engine with Linux containers. The
[Optim3D image](https://hub.docker.com/r/yarroudh/optim3d) packages the CLI,
Entwine, PDAL, OSMnx and GeoFlow in a single Linux amd64 image. On Apple
Silicon, enable amd64 emulation. No Docker socket mount is needed.
For large jobs on Apple Silicon, the [Python installation](#python-installation)
can reduce emulation overhead by running Entwine and PDAL natively and using
Docker only for GeoFlow.

From a directory containing your inputs, pull the image and define a session
shortcut. Keep the same data directory mounted at `/data` for all stages.

### Bash and Zsh

```bash
docker pull --platform linux/amd64 yarroudh/optim3d:latest
optim3d() {
  docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
    -v "$PWD:/data" yarroudh/optim3d:latest "$@"
}
optim3d doctor
```

### PowerShell

```powershell
docker pull --platform linux/amd64 yarroudh/optim3d:latest
function Invoke-Optim3D {
    docker run --rm --platform linux/amd64 --volume "${PWD}:/data" yarroudh/optim3d:latest @args
}
Invoke-Optim3D doctor
```

### Process a dataset

Use paths relative to the mounted folder. In PowerShell, replace `optim3d`
with `Invoke-Optim3D`. The output stays on the host.

```bash
optim3d run --footprints buildings.gpkg --pointcloud lidar/ --crs 28992 --workers 2
optim3d validate --coverage
optim3d status
```

Use a projected EPSG code in metres for your region. The example uses Dutch
RD New. After pulling the image, local reconstruction works offline. OSM
downloads and the Delft sample download require network access.

## Build from source

Use this option before the first publication of the new image or to test a
development checkout. The legacy 2023 Docker Hub image lacks `doctor`.

```bash
docker build --platform linux/amd64 -t optim3d:local .
docker run --rm --platform linux/amd64 optim3d:local doctor
bash tests/docker-smoke.sh optim3d:local
```

Skip the pull step and use `optim3d:local` in the session shortcut above.
The smoke test creates synthetic inputs and runs two buildings through the
whole pipeline with networking disabled.

## Python installation

For notebooks or local development, create a Conda environment from the
checkout. Run these commands in a new shell without the Docker shortcut.

```bash
conda env create -f environment.yml
conda activate optim3d
python -m pip install -e ".[osm]"
optim3d doctor
```

Python installations default to `geoflow-docker`. With Docker running,
`doctor`, `run` and `reconstruct` automatically fetch the official
[GeoFlow 2022.06.17 image](https://github.com/geoflow3d/geoflow-bundle/releases/tag/2022.06.17)
if missing. The first download is about 104 MB. Optim3D checks the archive's
SHA-256 and the Docker image ID. Later calls reuse the local image. No Docker
access or download occurs during pip installation, import or footprint indexing.

For offline setup, transfer the upstream `lod22-reconstruct-2022.06.17-docker.tar`
and load it with `docker load -i lod22-reconstruct-2022.06.17-docker.tar`.
If the native GeoFlow bundle and plugins are already on PATH, select
`--engine geoflow` on `doctor`, `run` and `reconstruct` or pass
`engine="geoflow"` to the corresponding Python processing methods.

## Delft example

From a checkout, fetch a 310 m × 360 m crop of
[AHN4](https://www.ahn.nl/dataroom) and matching
[Kadaster BAG polygons via PDOK](https://api.pdok.nl/kadaster/bag/ogc/v2/collections/pand).
The script selects buildings in use with a recorded use function, construction
before 2020 and space for a 10 m margin. BAG changes over time. Skip the first
command if the sample files already exist.

```bash
docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
  -v "$PWD:/data" --entrypoint python yarroudh/optim3d:latest examples/delft.py
cd output/ahn-check
optim3d run --footprints buildings.gpkg --pointcloud ahn4.las --output delft \
  --crs 28992 --id-field identificatie --max 20 --workers 2 --resume
optim3d validate --output delft --coverage
optim3d status --output delft
```

For a Python installation, replace the first command with `python examples/delft.py`.
Models appear in `delft/model/cityjson/`. The original BAG identifier is
available as `OGRLoader.identificatie` on each Building. Read the value as a
string to preserve leading zeroes.

## Docker Hub publication

The [Docker Hub workflow](.github/workflows/docker.yml) targets
`yarroudh/optim3d`. A repository maintainer must add a Docker Hub personal
access token for `yarroudh` with Read and Write permissions as the
[GitHub Actions repository secret](https://github.com/Yarroudh/Optim3D/settings/secrets/actions)
`DOCKERHUB_TOKEN`. Use a token dedicated to this workflow.

- Pull requests to `main` build and smoke-test without logging in.
- Pushes and manual runs on `main` publish `latest` and `sha-<full commit SHA>`.
- Version tags such as `v1.2.3` publish `1.2.3` and the commit tag. Version
  tags leave `latest` unchanged.
- Forks cannot publish through this workflow. The tested image is pushed directly.

The bundled [GeoFlow sources](https://github.com/geoflow3d/geoflow-bundle/tree/2022.06.17)
and upstream license notice are separate from Optim3D's BSD license. The image
contains the release notice at `/usr/local/share/geoflow/LICENSE`.
