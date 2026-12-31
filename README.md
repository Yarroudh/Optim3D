<img src="https://github.com/Yarroudh/templates_cj/assets/72500344/1b523bfa-b0d4-46d6-9400-69bc1c81fe90" alt="Optim3D logo" width="200"/>

# Optim3D

[![License](https://img.shields.io/badge/License-BSD_3--Clause-blue.svg)](LICENSE)
[![GeoScITY](https://img.shields.io/badge/GeoScITY-University_of_Liège-2ea44f)](https://www.geoscity.uliege.be/)
[![DOI](https://img.shields.io/badge/DOI-10.1007%2F978--3--031--43699--4__50-blue)](https://doi.org/10.1007/978-3-031-43699-4_50)

Optim3D reconstructs 3D buildings from **2D building footprints and classified airborne LiDAR**.
It produces tiled [CityJSON](https://www.cityjson.org/) models at levels of detail
(LoD) 1.2, 1.3 and 2.2.

For large study areas, Optim3D divides the work into tiles based on the distribution
of buildings. Each tile can be processed, inspected and retried independently.
The command-line interface and Python API use the same project files.

[Installation](INSTALL.md) · [Docker Hub](https://hub.docker.com/r/yarroudh/optim3d) · [Tutorial](docs/source/tutorial.rst) · [Research paper](https://doi.org/10.1007/978-3-031-43699-4_50)

## How it works

<img src="https://user-images.githubusercontent.com/72500344/212364590-b7fd444d-ec26-4a8b-bda9-fd4e1669bc6e.png" alt="Optim3D workflow from building footprints and LiDAR to tiled 3D building models" width="500"/>

1. **Partition the footprints.** A quadtree divides dense neighborhoods into smaller
   cells. Each building belongs to one cell based on its centroid, even when its
   footprint crosses a cell boundary.
2. **Index the point cloud.** [Entwine](https://entwine.io/) builds a spatial
   index so each reconstruction job can read the points it needs.
3. **Extract matching LiDAR tiles.** [PDAL](https://pdal.io/) crops the point cloud
   around the full extent of each group of footprints. A buffer includes nearby
   ground points for elevation estimates. These areas can overlap without
   duplicating buildings.
4. **Reconstruct and validate.** [GeoFlow](https://github.com/geoflow3d/geoflow-bundle)
   reconstructs the tiles in parallel. Optim3D assigns tile-specific CityObject IDs
   and checks building counts, object references and coordinate systems.

## Quick start with Docker

Docker is the recommended way to run Optim3D. The image includes Python, Entwine,
PDAL, GeoFlow and OpenStreetMap support. It targets Linux AMD64 and runs on Apple
Silicon through AMD64 emulation.

The following example builds the image from the repository root and reconstructs
two synthetic buildings using the [sample data generator](examples/sample.py).

```bash
docker build --platform linux/amd64 -t optim3d:local .

docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
  -v "$PWD:/data" --entrypoint python optim3d:local examples/sample.py

docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
  -v "$PWD:/data" optim3d:local run \
  --footprints "sample-data/two buildings.gpkg" \
  --pointcloud "sample-data/input scan.las" \
  --max 1 --output results
```

The two buildings occupy opposite quadrants of the study area. The resulting
models are `results/model/cityjson/tile_0.city.json` and
`results/model/cityjson/tile_3.city.json`. The two empty quadrants produce no
model files.

The [installation guide](INSTALL.md) covers Docker Hub images, PowerShell and
Python installations. The [Delft example](INSTALL.md#delft-example) demonstrates
the workflow with AHN4 LiDAR and cadastral building footprints from PDOK.

## Input data

| Input | Requirements |
| --- | --- |
| Building footprints | Valid polygons or multipolygons with a defined coordinate reference system (CRS). GeoPackage and Shapefile are supported. |
| Building IDs | An existing unique `OIDN` field or a column selected with `--id-field`. Otherwise, Optim3D generates IDs from row order. |
| Point cloud | A LAS or LAZ file, or a directory of files sharing a CRS and compatible elevations. Each processing tile needs ground points (class 2) and building points (class 6). |
| Project CRS | A projected CRS in metres. Optim3D estimates a local UTM zone for geographic footprints unless `--crs` specifies a target EPSG code. Only horizontal coordinates are transformed. |

OpenStreetMap can also supply footprints through `optim3d index2d --osm WEST SOUTH EAST NORTH`.
The bounding box uses longitude and latitude in degrees.

## Running a project

The `run` command executes the complete pipeline. The CLI examples use the
[Docker shortcut](INSTALL.md#bash-and-zsh) or an installed Python package.

```bash
optim3d run --footprints buildings.gpkg --pointcloud lidar/ --output results --workers 4
optim3d status --output results
optim3d validate --output results --coverage
```

The optional coverage check looks for at least one building-class LiDAR point
inside every footprint. It helps identify gaps in the survey or misalignment
between datasets. Geometric accuracy requires separate assessment.

### Individual stages

Each stage also runs independently, which allows the same point cloud index
to serve multiple footprint partitions.

| Command | Purpose |
| --- | --- |
| `prepare` | Create the project layout. Indexing also creates it automatically. |
| `index2d` | Partition footprints and generate buffered processing areas. |
| `index3d` | Build an Entwine Point Tile (EPT) index. |
| `tile3d` | Write one LAS file per occupied tile in the footprint CRS. |
| `reconstruct` | Generate CityJSON models and normalize CityObject IDs. |
| `post` | Normalize IDs in existing CityJSON tiles. |
| `validate` | Check the consistency of the project outputs. |

By default, the quadtree targets up to 3,500 buildings per tile (`--max`) and
adds a 10 m margin (`--buffer`). An optional vertex budget (`--max-vertices`)
allows groups of complex footprints to split earlier. The default worker count
depends on available CPU and memory.

### Outputs and recovery

The project directory contains the models, intermediate datasets, logs and
processing history. The `tile_id` field in `processing_areas.gpkg` links each
occupied tile to its footprint, point cloud and model files.

```text
results/
├── project.toml
├── progress.sqlite
├── quadtree.gpkg
├── processing_areas.gpkg
├── footprint_tiles/tile_<id>.gpkg
├── indexed_pointcloud/ept.json
├── pointcloud_tiles/tile_<id>.las
├── model/cityjson/tile_<id>.city.json
└── logs/
```

- **Resume an interrupted run** by repeating the original command with `--resume`.
  Optim3D checks recorded parameters, file paths, sizes and modification times.
- **Retry failed tiles** with `tile3d --retry-failed` or `reconstruct --retry-failed`
  and the same `--output` directory. Per-tile logs record errors.
- **Rebuild the point cloud index** with `index3d --force` when the source files
  or index settings change. Separate project directories keep unrelated datasets
  and their outputs isolated.

## Python API

The [Python package](INSTALL.md#python-installation) exposes the full pipeline
and individual stages through `Project`.

```python
from optim3d import Project

project = Project("results")
project.run("buildings.gpkg", "lidar/", max_workers=4, resume=True)
project.validate(coverage=True)
```

The default engine, `geoflow-docker`, uses the GeoFlow release bundled in the
Optim3D container. A Python installation downloads and verifies the GeoFlow
Docker image on first use. A native GeoFlow installation can be selected with
`engine="geoflow"` in Python or `--engine geoflow` on the command line.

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
