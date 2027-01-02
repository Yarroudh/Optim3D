"""Click bindings. Processing and persistence live in Project."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import click
import psutil
from pyproj import datadir
from rich.console import Console
from rich.table import Table

from . import Project, __version__, geoflow
from .execution import cpu_workers, workers
from .project import DEFAULT_ENGINE, ENGINES, reconstruction_executable

POSITIVE = click.IntRange(min=1)
PATH = click.Path(path_type=Path)
INPUT = click.Path(exists=True, path_type=Path)
engine_option = click.option(
    "--engine",
    type=click.Choice(ENGINES),
    default=DEFAULT_ENGINE,
    show_default=True,
    help="Choose Facet, a local GeoFlow installation or GeoFlow in Docker.",
)


class Commands(click.Group):
    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except (click.ClickException, click.Abort, click.exceptions.Exit, EOFError):
            raise
        except Exception as exc:
            raise click.ClickException(str(exc)) from exc


@click.group(cls=Commands)
@click.version_option(version=__version__)
def cli():
    """Tile building footprints and LiDAR, then reconstruct CityJSON models."""


def project_options(func):
    func = click.option(
        "--folder-structure",
        "--folder_structure",
        type=PATH,
        help="Project TOML or legacy XML relative to output.",
    )(func)
    return click.option("--output", type=PATH, default="output", show_default=True)(func)


def partition_options(func):
    func = click.option("--crs", type=POSITIVE, help="Projected EPSG code in metres.")(func)
    func = click.option(
        "--max",
        "limit",
        type=POSITIVE,
        default=3500,
        show_default=True,
        help="Building target per tile.",
    )(func)
    func = click.option(
        "--buffer",
        type=click.FloatRange(min=0),
        default=10.0,
        show_default=True,
        help="LiDAR margin in metres.",
    )(func)
    func = click.option("--max-vertices", type=POSITIVE, help="Optional vertex budget per tile.")(
        func
    )
    return click.option(
        "--id-field", help="Unique building ID column. Defaults to OIDN or generated IDs."
    )(func)


def progress(stage, completed, total):
    if sys.stderr.isatty():
        click.echo(f"\r{stage}  {completed}/{total}", err=True, nl=completed == total)


def execution_options(func):
    func = click.option(
        "--max-workers",
        "--workers",
        type=POSITIVE,
        help="Limit parallel jobs. Facet shares this budget across tiles and Rust threads.",
    )(func)
    func = click.option(
        "--retries",
        type=click.IntRange(min=0),
        default=0,
        help="Retries per failed command.",
    )(func)
    return click.option(
        "--resume", is_flag=True, help="Skip completed tiles with unchanged inputs and outputs."
    )(func)


@cli.command()
@project_options
@click.option("--footprint-tiles", "--footprint_tiles")
@click.option("--indexed-pointcloud", "--indexed_pointcloud")
@click.option("--model")
@click.option("--pointcloud-tiles", "--pointcloud_tiles")
def prepare(output, folder_structure, **folders):
    """Create the project configuration and directories."""
    click.echo(Project(output, folder_structure=folder_structure).prepare(**folders))


@cli.command()
@click.argument("footprints", type=INPUT, required=False)
@project_options
@partition_options
@click.option(
    "--osm",
    nargs=4,
    type=float,
    metavar="WEST SOUTH EAST NORTH",
    help="Download OSM buildings within WGS84 bounds.",
)
@click.option("--osm-save-path", type=PATH)
@click.option("--quadtree-fname", default="quadtree.gpkg")
@click.option("--processing-areas-fname", default="processing_areas.gpkg")
@click.option("--resume", is_flag=True)
def index2d(output, folder_structure, crs, **options):
    """Partition footprints and compute buffered processing areas."""
    click.echo(Project(output, crs, folder_structure).index_footprints(**options))


@cli.command()
@click.argument("pointcloud", type=INPUT)
@project_options
@click.option("--threads", type=POSITIVE)
@click.option("--force", is_flag=True, help="Rebuild an existing EPT index.")
@click.option("--srs", type=POSITIVE, help="Source EPSG code.")
@click.option("--reprojection", type=POSITIVE, help="Target EPSG code.")
@click.option("--maxnodesize", "maxNodeSize", type=POSITIVE)
@click.option("--minnodesize", "minNodeSize", type=POSITIVE)
@click.option("--cachesize", "cacheSize", type=POSITIVE)
@click.option("--kwargs", type=INPUT, help="JSON file of additional Entwine options.")
@click.option("--resume", is_flag=True)
def index3d(output, folder_structure, pointcloud, **options):
    """Index a point cloud file or LAS/LAZ directory with Entwine."""
    click.echo(
        Project(output, folder_structure=folder_structure).index_pointcloud(pointcloud, **options)
    )


@cli.command()
@project_options
@execution_options
@click.option("--retry-failed", is_flag=True)
@click.option(
    "--areas", type=PATH, help="Processing areas relative to the project, or an absolute path."
)
@click.option("--crs", type=POSITIVE, help="Override the EPT input EPSG code.")
@click.option("--reprojection", type=POSITIVE, help="Output EPSG code. Must match footprint CRS.")
def tile3d(output, folder_structure, **options):
    """Crop EPT data and align each LAS with the corresponding footprints."""
    click.echo(Project(output, folder_structure=folder_structure).tile(**options, report=progress))


@cli.command()
@project_options
@execution_options
@click.option("--retry-failed", is_flag=True)
@engine_option
def reconstruct(output, folder_structure, **options):
    """Reconstruct matched tiles and normalize CityObject IDs."""
    click.echo(
        Project(output, folder_structure=folder_structure).reconstruct(**options, report=progress)
    )


@cli.command()
@project_options
def post(output, folder_structure):
    """Normalize CityObject IDs in existing tile files."""
    click.echo(Project(output, folder_structure=folder_structure).post())


@cli.command()
@project_options
@click.option("--coverage", is_flag=True, help="Require class 6 points inside every footprint.")
def validate(output, folder_structure, coverage):
    """Check tile files, LAS classification, CRS and CityObject references."""
    click.echo(Project(output, folder_structure=folder_structure).validate(coverage=coverage))


@cli.command()
@project_options
@partition_options
@execution_options
@click.option("--footprints", type=INPUT, required=True)
@click.option("--pointcloud", type=INPUT, required=True)
@engine_option
@click.option("--force", is_flag=True, help="Rebuild the EPT index.")
def run(output, folder_structure, crs, **options):
    """Run all stages and validate the resulting tiles."""
    project = Project(output, crs, folder_structure)
    project.run(**options, notify=click.echo, report=progress)


@cli.command()
@project_options
def status(output, folder_structure):
    """List recorded per-tile status and errors."""
    rows = Project(output, folder_structure=folder_structure).status()
    table = Table("Tile", "LiDAR", "Points / error", "Model", "Footprints / error")
    for row in rows:
        table.add_row(*(str(value) for value in row))
    Console(markup=False).print(table)


@cli.command()
@engine_option
def doctor(engine):
    """Check required programs, PROJ and local resources."""
    click.echo(f"Optim3D {__version__} on Python {sys.version.split()[0]}")
    click.echo(
        f"Available RAM {psutil.virtual_memory().available / 2**30:.1f} GiB, free disk {shutil.disk_usage('.').free / 2**30:.1f} GiB, default tile workers {workers()}"
    )
    if engine == "facet":
        click.echo(f"Default Facet worker budget {cpu_workers()} across all tiles")
    program = reconstruction_executable(engine)
    checks = {name: shutil.which(name) for name in ("entwine", "pdal", program)}
    if geoflow.uses_docker(engine) and checks["docker"]:
        checks[geoflow.IMAGE] = geoflow.image_id()
    proj = Path(datadir.get_data_dir()) / "proj.db"
    checks["PROJ"] = str(proj) if proj.is_file() else None
    for name, value in checks.items():
        click.echo(f"{name}  {value or 'missing'}")
    if not all(checks.values()):
        raise click.ClickException("Some dependencies are missing. See INSTALL.md.")
