<img src="https://github.com/Yarroudh/templates_cj/assets/72500344/1b523bfa-b0d4-46d6-9400-69bc1c81fe90" alt="Optim3D logo" width="200"/>

# Optim3D

[![License](https://img.shields.io/badge/License-BSD_3--Clause-blue.svg)](LICENSE)
[![PyPI version](https://img.shields.io/pypi/v/optim3d.svg)](https://pypi.org/project/optim3d/)
[![Docker pulls](https://img.shields.io/docker/pulls/yarroudh/optim3d.svg)](https://hub.docker.com/r/yarroudh/optim3d)
[![GeoScITY](https://img.shields.io/badge/GeoScITY-University_of_Liège-2ea44f)](https://www.geoscity.uliege.be/)
[![DOI](https://img.shields.io/badge/DOI-10.1007%2F978--3--031--43699--4__50-blue)](https://doi.org/10.1007/978-3-031-43699-4_50)

Optim3D reconstructs **3D building models** from building footprints and
classified airborne LiDAR. It writes one [CityJSON](https://www.cityjson.org/)
file per tile, with four levels of detail ranging from footprints to
individual roof surfaces.

[Installation](INSTALL.md) · [Docker Hub](https://hub.docker.com/r/yarroudh/optim3d) · [Tutorial](docs/source/tutorial.rst) · [Benchmark](benchmarks/README.md) · [Research paper](https://doi.org/10.1007/978-3-031-43699-4_50)

## Introducing Facet

<img src="docs/assets/facet.png" align="right" width="112" alt="Facet logo" />

**Facet** is Optim3D’s new default engine for 3D building reconstruction.
Written in Rust, it is optimized to process buildings in parallel within
and across tiles.

In the [Marseille benchmark](benchmarks/README.md), Facet reconstructed
**252 buildings in 4.01 seconds** across all four levels of detail.
The mean absolute roof height error was **17.2 cm** at LoD 2.2.

## Quick start with Docker

The [official Optim3D image](https://hub.docker.com/r/yarroudh/optim3d)
includes Facet, GeoFlow, Entwine and PDAL. Docker with support for Linux
AMD64 containers is the only installation required.

Run these commands in Bash or Zsh from the directory containing
`buildings.gpkg` and a `lidar/` folder with LAS or LAZ files.

```bash
docker pull --platform linux/amd64 yarroudh/optim3d:latest

docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
  -v "$PWD:/data" yarroudh/optim3d:latest run \
  --footprints buildings.gpkg --pointcloud lidar/ --output results
```

Optim3D writes the models to `results/model/cityjson/` in the same directory.
Open a `tile_<id>.city.json` file in a CityJSON viewer and select LoD 2.2
to inspect the roof geometry.

To use the GitHub Container Registry mirror, replace `yarroudh/optim3d:latest`
with `ghcr.io/yarroudh/optim3d:latest` in both commands.

The [installation guide](INSTALL.md) also covers [PowerShell](INSTALL.md#powershell)
and [Python](INSTALL.md#python-installation).

## Input data

| Input | Requirements |
| --- | --- |
| Building footprints | Polygons or multipolygons with a defined coordinate reference system (CRS). GeoPackage and Shapefile are supported. |
| Building identifiers | Optim3D uses the `OIDN` column when present. Use `--id-field` to select another unique identifier. Otherwise, Optim3D assigns IDs by row order. |
| Point cloud | A LAS or LAZ file, or a directory of files sharing a CRS and elevation reference. Reconstruction requires ground points (class 2) and building points (class 6). |
| Project CRS | A projected CRS in metres. For geographic footprints, Optim3D estimates a local UTM zone. Use `--crs` to specify an EPSG code. Only horizontal coordinates are transformed. |

Footprints can also come from OpenStreetMap. The `index2d --osm` command
accepts a bounding box in degrees in the order west, south, east, north.

## Reconstruction

Facet fits planes to LiDAR points and uses their intersections to locate
ridges and valleys.
Changes in elevation separate sections of a building, such as a garage
and the main house.

| Level of detail | Geometry |
| --- | --- |
| LoD 0 | Building footprint |
| LoD 1.2 | A single height for each connected footprint |
| LoD 1.3 | Flat sections at different heights |
| LoD 2.2 | Individual roof faces, walls and ground surfaces |

The [Marseille benchmark](benchmarks/README.md) compares Facet, GeoFlow
and Roofer on 252 buildings. It includes rendered views, height errors,
reconstruction times and downloadable CityJSON models.

### Engine selection

The `run`, `reconstruct` and `doctor` commands accept `--engine`. The same
engine names work with `Project.run` and `Project.reconstruct` in Python.

| Engine | CLI | Python |
| --- | --- | --- |
| Facet (default) | `--engine facet` | `engine="facet"` |
| [GeoFlow](https://github.com/geoflow3d/geoflow-bundle) in Docker | `--engine geoflow-docker` | `engine="geoflow-docker"` |
| Local GeoFlow installation | `--engine geoflow` | `engine="geoflow"` |

## Processing large areas

Optim3D partitions footprints with a quadtree. Dense neighbourhoods get
smaller tiles. Each building belongs to one tile, even when its footprint
crosses a tile boundary.

[Entwine](https://entwine.io/) indexes the point cloud once. [PDAL](https://pdal.io/)
then extracts the points around each group of buildings, including a margin
for estimating ground elevation. The default target is 3,500 buildings per
tile (`--max`) with a 10 m margin (`--buffer`). For complex footprints,
`--max-vertices` limits the number of vertices per tile.

Use `--workers` to limit the total number of workers across all tiles.

### Project files and recovery

The `tile_id` field in `results/processing_areas.gpkg` links each area to
its footprint, LiDAR and CityJSON files. The `results/logs/` directory
contains a log for each processing job.

The following commands use the [Docker shortcut](INSTALL.md#bash-and-zsh)
or an installed copy of Optim3D.

```bash
optim3d status --output results
optim3d validate --output results --coverage
```

`run` validates the models automatically. The optional `--coverage` check
also looks for building points inside each footprint.

To resume an interrupted project, repeat the original `run` command with
`--resume`. To retry only failed tiles, use `tile3d --retry-failed` or
`reconstruct --retry-failed` with the same output directory.
The [tutorial](docs/source/tutorial.rst) covers each stage separately.

## Python API

The [Python API](INSTALL.md#python-installation) and CLI share the same
project files.

```python
from optim3d import Project

project = Project("results")
project.run("buildings.gpkg", "lidar/", max_workers=4, resume=True)
project.validate(coverage=True)
```

## Research and citation

Optim3D was developed by [Anass Yarroudh](https://www.linkedin.com/in/anass-yarroudh/)
at [GeoScITY, University of Liège](https://www.geoscity.uliege.be/).

Yarroudh, A., Kharroubi, A., & Billen, R. (2024).
[Optim3D: Efficient and Scalable Generation of Large-Scale 3D Building Models](https://doi.org/10.1007/978-3-031-43699-4_50).
In *Recent Advances in 3D Geoinformation Science*, pp. 835–849. Springer.

[Software citation (BibTeX)](CITATION.bib) · [Paper citation (BibTeX)](docs/source/citation.rst)

The related [ZRect3D](https://github.com/Yarroudh/ZRect3D) project corrects
ground-floor elevations in CityJSON models using LiDAR ground points.

## License

Optim3D is distributed under the [BSD 3-Clause License](LICENSE).
See [COPYING](COPYING) for dependency notices. The bundled
[GeoFlow release](https://github.com/geoflow3d/geoflow-bundle/tree/2022.06.17)
has [separate license terms](https://github.com/geoflow3d/geoflow-bundle/blob/2022.06.17/LICENSE).
