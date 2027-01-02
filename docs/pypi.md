# Optim3D

Optim3D reconstructs 3D buildings from footprints and classified airborne
LiDAR. It writes CityJSON models at LoD 0, 1.2, 1.3 and 2.2. The default
engine, Facet, fits roof planes and reconstructs buildings in parallel.

The [Docker image](https://hub.docker.com/r/yarroudh/optim3d) includes
Facet, GeoFlow, PDAL and Entwine. See the [quick start](https://github.com/Yarroudh/Optim3D#quick-start-with-docker)
to run the complete pipeline.

## Python installation

The Python package provides the `optim3d` command and the `Project` API.
Install PDAL, Entwine and a reconstruction engine separately. For Facet,
install Conda and Rust 1.89 or newer, then run the following in Bash.

```bash
conda create -n optim3d -c conda-forge python=3.12 pip "pdal>=2.6,<3" "entwine>=3.1,<4"
conda activate optim3d
python -m pip install optim3d
version=$(python -c 'from importlib.metadata import version; print(version("optim3d"))')
cargo install --locked --git https://github.com/Yarroudh/Optim3D --tag "v$version" optim3d-facet
optim3d doctor
```

## Example

```python
from optim3d import Project

project = Project("results")
project.run("buildings.gpkg", "lidar/", max_workers=4, resume=True)
project.validate(coverage=True)
```

[Installation and engines](https://github.com/Yarroudh/Optim3D/blob/main/INSTALL.md) ·
[Tutorial](https://github.com/Yarroudh/Optim3D/blob/main/docs/source/tutorial.rst) ·
[Benchmark](https://github.com/Yarroudh/Optim3D/tree/main/benchmarks)
