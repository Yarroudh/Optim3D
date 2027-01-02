# Installing Optim3D

## Docker (recommended)

Install Docker Desktop or Docker Engine with support for Linux AMD64
containers. The [Optim3D image](https://hub.docker.com/r/yarroudh/optim3d)
includes the CLI, Entwine, PDAL, OSMnx, Facet and GeoFlow. Both engines
run inside the container without a Docker socket mount.

The commands below use Docker Hub. To use GitHub Container Registry,
replace `yarroudh/optim3d:latest` with `ghcr.io/yarroudh/optim3d:latest`
in the pull command and the shortcut.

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
optim3d run --footprints buildings.gpkg --pointcloud lidar/ --workers 2
optim3d validate --coverage
optim3d status
```

Facet runs by default. Local inputs work offline after the image is
installed. Downloading OpenStreetMap footprints requires network access.
Use `--crs` to select a projected EPSG code in metres for the study area.

## Build from source

Build the current checkout to use changes that have yet to reach Docker Hub.

```bash
docker build --platform linux/amd64 -t optim3d:local .
docker run --rm --platform linux/amd64 optim3d:local doctor
bash tests/docker-smoke.sh optim3d:local
```

Skip the pull step and use `optim3d:local` in the session shortcut above.
The smoke test creates synthetic inputs and runs two buildings through the
whole pipeline with networking disabled.

## Python installation

The [PyPI package](https://pypi.org/project/optim3d/) provides the Python API
and CLI. The Docker image includes the external tools. For a local
installation, use Conda for Entwine and PDAL and Rust 1.89 or newer for
Facet. Make sure Cargo's binary directory is on PATH.

To develop from a checkout, run these commands from the repository root
in a shell without the Docker shortcut.

```bash
conda env create -f environment.yml
conda activate optim3d
python -m pip install -e ".[osm]"
cargo install --locked --path engine
optim3d doctor
```

Cargo installs `optim3d-facet`. Docker builds include this executable.
A Python installation can use Facet without Docker.

## Facet

Facet is the default engine for `run`, `reconstruct` and `doctor`.
To select it explicitly, use `--engine facet` or pass `engine="facet"`
to `Project.run` or `Project.reconstruct`.

### Parallel reconstruction

Facet uses Rayon for point assignment and roof fitting. It writes
the results in footprint order to keep object IDs and vertex indices stable.
Use `--workers` on `run` or `reconstruct` to set the total worker budget.
The equivalent Python option is `max_workers`.

The default budget leaves one CPU free where possible and uses up to eight
workers. Optim3D limits simultaneous tile processes based on available RAM
and divides the budget evenly among them. For example, with eight workers
and two simultaneous tiles, each tile can use four Rust threads. A single
tile can use all eight. Each tile uses at most one thread per footprint
component. The reconstruction logs record the thread count and the time
spent assigning points and fitting roofs.

### Input and output

The engine reads class 6 building points inside each polygon and class 2
ground points within 10 metres. It tries to estimate ground within 4 metres
first. Keep the default 10 metre buffer when tiling. Each Building stores
the source attributes and a LoD 0 footprint. Each connected component
with enough data becomes one BuildingPart with three CityJSON solids.

* LoD 1.2 uses the 70th percentile of observed roof heights.
* LoD 1.3 groups adjoining roof planes into blocks. It merges neighbouring
  blocks when their representative heights differ by less than two metres.
* LoD 2.2 fits roof planes and joins them at ridges, valleys and steps.
  The solver can straighten small irregularities along interior steps by
  up to 30 cm.

View one level at a time. All levels share the same vertex table.
The engine assumes vertical walls and planar roof faces. It cannot infer
overhangs, balconies or curved roofs.

Each BuildingPart records `roof_type`, `roof_points`, `ground`, `fit_mae`
and `fallback`. The fit statistic is the mean absolute vertical difference
in metres on input points before the final edge cleanup. A fallback indicates a flat roof substituted
when the fitted solid failed construction. The separate `lod13_fallback`
flag marks parts that use the LoD 1.2 solid for LoD 1.3. Check `facet_issues` on Buildings
for components omitted due to missing observations or invalid geometry.
A tile fails if no components can be modelled. Project validation checks
counts and references, so review these attributes for completeness.

## Optional GeoFlow engines

Use `--engine geoflow-docker` on `run`, `reconstruct` or `doctor` to select
GeoFlow. The Optim3D container runs the bundled release directly. From a
Python installation, Optim3D downloads and verifies the official
[GeoFlow image](https://github.com/geoflow3d/geoflow-bundle/releases/tag/2022.06.17)
on first use. Docker must be running. For offline setup, transfer and load
the image with `docker load -i lod22-reconstruct-2022.06.17-docker.tar`.

If `geof` and its building reconstruction plugins are installed locally,
use `--engine geoflow`. The Python options are `engine="geoflow-docker"`
and `engine="geoflow"`. Switching engines replaces the CityJSON files
in a project. Use separate output folders to keep both sets of models.

## Docker image publication

The [Docker workflow](.github/workflows/docker.yml) builds and tests one
image. Pushes and manual runs on `main` publish it to both registries
using only the `latest` tag. Pull requests and forks run the tests without
logging in or publishing.

For Docker Hub, add a personal access token for `yarroudh` with Read and
Write permissions as the
[GitHub Actions repository secret](https://github.com/Yarroudh/Optim3D/settings/secrets/actions)
`DOCKERHUB_TOKEN`. Use a token dedicated to this workflow.

GitHub Container Registry uses the automatic `GITHUB_TOKEN` with
`packages: write`. After the first push, set the container package's
[visibility to public](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)
to allow anonymous pulls.

The bundled [GeoFlow sources](https://github.com/geoflow3d/geoflow-bundle/tree/2022.06.17)
and upstream license notice are separate from Optim3D's BSD license. The image
contains the release notice at `/usr/local/share/geoflow/LICENSE`.

## PyPI publication

The [PyPI workflow](.github/workflows/pypi.yml) uses
[Trusted Publishing](https://docs.pypi.org/trusted-publishers/adding-a-publisher/).
In the [Optim3D publishing settings](https://pypi.org/manage/project/optim3d/settings/publishing/),
add a GitHub publisher once with the following values.

| Field | Value |
| --- | --- |
| Owner | `Yarroudh` |
| Repository | `Optim3D` |
| Workflow filename | `pypi.yml` |
| Environment | `pypi` |

Set `project.version` in `pyproject.toml` before tagging the release.
For example, version `1.1.1` requires the tag `v1.1.1`. Publish a stable
[GitHub release](https://github.com/Yarroudh/Optim3D/releases/new) from
that commit. The workflow runs the test suite, checks both distributions
and installs the wheel before uploading to PyPI.

Editing a release or changing its tag does not trigger publication.
To publish an existing stable release, open [Actions → PyPI](https://github.com/Yarroudh/Optim3D/actions/workflows/pypi.yml),
select **Run workflow** on `main` and enter its tag, for example `v1.1.1`.
The workflow builds and tests the tagged commit. Leave the tag blank for
a dry run. Pushes, tags alone and prereleases do not publish to PyPI.
