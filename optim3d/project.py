"""Project layout, stage dependencies and public Python API."""

from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import geopandas as gpd
from filelock import FileLock

from . import cityjson, facet, geoflow, pointcloud, spatial
from .execution import journal, recall, remember, run_tasks, stamp

try:
    import tomllib
except ImportError:
    import tomli as tomllib


DEFAULT_ENGINE = "facet"
ENGINES = (DEFAULT_ENGINE, *geoflow.ENGINES)

FOLDERS = ("footprint_tiles", "indexed_pointcloud", "pointcloud_tiles", "model")


def reconstruction_executable(engine):
    return facet.EXECUTABLE if engine == "facet" else geoflow.executable(engine)


def needed(*names):
    missing = [name for name in names if not shutil.which(name)]
    if missing:
        raise ValueError(f"Missing executable(s) on PATH: {', '.join(missing)}")


def input_stamps(path):
    if path.suffix.lower() == ".shp":
        return [stamp(p) for p in sorted(path.parent.glob(path.stem + ".*"))]
    return [stamp(path)]


class Project:
    def __init__(self, output="output", crs=None, folder_structure=None):
        self.root = Path(output).resolve()
        self.lock = FileLock(self.root / ".optim3d.lock", timeout=0)
        if folder_structure is None:
            folder_structure = "project.toml"
            if (
                not (self.root / folder_structure).exists()
                and (self.root / "folder_structure.xml").is_file()
            ):
                folder_structure = "folder_structure.xml"
        self.config = self.root / folder_structure
        self.crs = crs
        self.folders = {key: key for key in FOLDERS}
        if self.config.is_file():
            if self.config.suffix.lower() == ".xml":
                root = ET.parse(self.config).getroot()
                values = {key: root.findtext(key) for key in FOLDERS}
            else:
                values = tomllib.loads(self.config.read_text(encoding="utf-8"))["folders"]
            self._layout(values)
        else:
            self._layout(self.folders)
        self.logs = self.root / "logs"

    def _layout(self, values):
        for key in FOLDERS:
            if not isinstance(values.get(key), str) or not values[key].strip():
                raise ValueError(f"Expected a folder name for {key}")
            self.folders[key] = values[key]
            setattr(self, key, (self.root / values[key]).resolve())
        if len({getattr(self, key) for key in FOLDERS}) != len(FOLDERS):
            raise ValueError("Project directories must be distinct")
        self.city = self.model / "cityjson"
        self.index = self.indexed_pointcloud / "ept.json"

    def prepare(self, **folders):
        self.root.mkdir(parents=True, exist_ok=True)
        with self.lock:
            values = {**self.folders, **{k: v for k, v in folders.items() if v is not None}}
            if self.config.exists() and values != self.folders:
                raise ValueError(
                    f"Project already configured. Edit {self.config} to change folders"
                )
            self._layout(values)
            for path in (
                self.footprint_tiles,
                self.indexed_pointcloud,
                self.pointcloud_tiles,
                self.city,
                self.logs,
            ):
                path.mkdir(parents=True, exist_ok=True)
            if not self.config.exists():
                self.config.parent.mkdir(parents=True, exist_ok=True)
                if self.config.suffix.lower() == ".xml":
                    root = ET.Element("output_structure")
                    for key, value in self.folders.items():
                        ET.SubElement(root, key).text = value
                    ET.ElementTree(root).write(self.config, encoding="utf-8")
                else:
                    rows = [
                        f"{k} = {json.dumps(v, ensure_ascii=False)}"
                        for k, v in self.folders.items()
                    ]
                    self.config.write_text("[folders]\n" + "\n".join(rows) + "\n", encoding="utf-8")
        return f"Project ready at {self.root}"

    def footprint(self, i):
        path = self.footprint_tiles / f"tile_{i}.gpkg"
        legacy = path.with_suffix(".shp")
        return legacy if not path.exists() and legacy.is_file() else path

    def cloud(self, i):
        return self.pointcloud_tiles / f"tile_{i}.las"

    def model_file(self, i):
        return self.city / f"tile_{i}.city.json"

    def index_footprints(
        self,
        footprints=None,
        *,
        osm=None,
        osm_save_path=None,
        limit=3500,
        buffer=10,
        max_vertices=None,
        id_field=None,
        resume=False,
        quadtree_fname="quadtree.gpkg",
        processing_areas_fname="processing_areas.gpkg",
    ):
        if (footprints is None) == (osm is None):
            raise ValueError("Specify exactly one of FOOTPRINTS or --osm")
        self.prepare()
        grid = self.root / quadtree_fname
        areas = self.root / processing_areas_fname
        if any(p.suffix.lower() != ".gpkg" for p in (grid, areas)):
            raise ValueError("Spatial output filenames must end in .gpkg")
        path = Path(footprints).resolve() if footprints else None
        if (
            path in (grid.resolve(), areas.resolve())
            or grid.resolve() == areas.resolve()
            or any(
                p and p.parent == self.footprint_tiles and re.fullmatch(r"tile_\d+\.gpkg", p.name)
                for p in (path, grid.resolve(), areas.resolve())
            )
        ):
            raise ValueError("Input and output files must be distinct")
        args = [
            input_stamps(path) if path else list(osm),
            str(self.crs),
            limit,
            buffer,
            max_vertices,
            id_field,
            str(grid),
            str(areas),
        ]
        with self.lock, journal(self.root) as db:
            previous = recall(db, "index2d")
            if resume and previous and previous.get("args") == args:
                products = [grid, areas] + [self.footprint(i) for i in previous["ids"]]
                if all(p.is_file() for p in products) and previous["files"] == [
                    stamp(p) for p in products
                ]:
                    return "Reusing footprint index"
            data = gpd.read_file(path) if path else spatial.download_osm(osm, osm_save_path)
            data = spatial.prepare_buildings(data, self.crs, id_field)
            remember(db, "index2d", {"incomplete": True})
            ids = spatial.write_tiles(
                data,
                self.footprint_tiles,
                grid,
                areas,
                limit=limit,
                buffer=buffer,
                max_vertices=max_vertices,
            )
            products = [grid, areas] + [self.footprint(i) for i in ids]
            with db:
                db.execute("DELETE FROM jobs")
            remember(
                db,
                "index2d",
                {
                    "args": args,
                    "files": [stamp(p) for p in products],
                    "ids": ids,
                    "areas": str(areas),
                },
            )
            return f"Indexed {len(data)} buildings in {len(ids)} tiles ({data.crs.to_string()})"

    def index_pointcloud(self, pointcloud_path, *, force=False, resume=False, **options):
        self.prepare()
        files = pointcloud.sources(Path(pointcloud_path).resolve())
        config = pointcloud.entwine_options(**options)
        signature = [[stamp(p) for p in files], config]
        with self.lock, journal(self.root) as db:
            old = recall(db, "index3d")
            if old and old.get("incomplete") and not force:
                raise ValueError("An interrupted Entwine build requires --force or a fresh project")
            if self.index.exists() and not force:
                if not old or old.get("args") != signature or old.get("file") != stamp(self.index):
                    raise ValueError(
                        "Existing EPT differs from the requested build. Use --force or a fresh project"
                    )
                if resume:
                    pointcloud.read_ept(self.index)
                    return "Reusing point cloud index"
            needed("entwine")
            remember(db, "index3d", {"incomplete": True})
            info = pointcloud.build_index(
                files, self.indexed_pointcloud, config, self.logs / "index3d.log", force
            )
            with db:
                db.execute("DELETE FROM jobs")
            remember(db, "index3d", {"args": signature, "file": stamp(self.index)})
            return f"Indexed {info['points']} points"

    def _areas(self, db, path=None):
        index = recall(db, "index2d", {})
        if recall(db, "index3d", {}).get("incomplete"):
            raise ValueError("Incomplete point cloud index. Re-run index3d with --force")
        if index.get("incomplete"):
            raise ValueError("Incomplete footprint index. Re-run index2d")
        path = Path(path or index.get("areas", "processing_areas.gpkg"))
        if not path.is_absolute():
            path = self.root / path
        frame = spatial.read_areas(path)
        if index and frame.index.tolist() != index["ids"]:
            raise ValueError("Processing area IDs differ from footprint tiles")
        if index and path == Path(index["areas"]) and stamp(path) != index["files"][1]:
            raise ValueError("Processing areas changed. Re-run index2d")
        return frame

    def tile(self, *, areas=None, crs=None, reprojection=None, **execution):
        needed("pdal")
        with self.lock, journal(self.root) as db:
            frame = self._areas(db, areas)
            info = pointcloud.read_ept(self.index)
            source = pointcloud.ept_crs(info, crs)
            target = spatial.metric_crs(reprojection or frame.crs)
            if not target.equals(frame.crs):
                raise ValueError("Tile output must match footprint CRS. Set --crs during index2d")
            bounds = pointcloud.windows(frame, source)
            index = stamp(self.index)

            def signature(i):
                return [index, bounds[i], source.to_string(), target.to_string()]

            def job(i):
                return pointcloud.crop(
                    self.index,
                    self.cloud(i),
                    bounds[i],
                    source,
                    target,
                    self.logs / f"tile_{i}.log",
                )

            return run_tasks(db, "tile3d", list(bounds), job, signature, self.cloud, **execution)

    def reconstruct(self, *, engine=DEFAULT_ENGINE, **execution):
        program = reconstruction_executable(engine)
        needed(program)
        if engine == "facet":
            backend = [engine, stamp(shutil.which(program)), stamp(facet.__file__)]
            configs = []
        else:
            docker = geoflow.uses_docker(engine)
            backend = geoflow.image_id() if docker else engine
            configs = [stamp(p) for p in sorted(geoflow.CONFIG.glob("*.json"))]
        with self.lock, journal(self.root) as db:
            areas = self._areas(db)
            crs = spatial.metric_crs(areas.crs)
            current = recall(db, "index2d", {})
            expected = dict(zip(current.get("ids", []), current.get("files", [])[2:]))
            if engine == "facet":
                execution["max_workers"], threads = facet.parallelism(
                    len(areas), execution.get("max_workers")
                )

            def signature(i):
                self._check_job(db, "tile3d", i, self.cloud(i))
                if i in expected and stamp(self.footprint(i)) != expected[i]:
                    raise ValueError("Footprint tile changed. Re-run index2d")
                return [
                    input_stamps(self.footprint(i)),
                    stamp(self.cloud(i)),
                    configs,
                    backend,
                    crs.to_string(),
                ]

            def job(i):
                footprint = self.footprint(i)
                data = gpd.read_file(footprint)
                if data.empty or not crs.equals(data.crs) or "OIDN" not in data:
                    raise ValueError(
                        f"Missing identifiers, empty features or incorrect CRS in {footprint}"
                    )
                pointcloud.inspect_las(self.cloud(i), crs)
                log = self.logs / f"reconstruct_{i}.log"
                if engine == "facet":
                    facet.reconstruct(
                        i, data, self.cloud(i), self.model_file(i), log, threads=threads
                    )
                else:
                    geoflow.reconstruct(
                        i,
                        footprint,
                        self.cloud(i),
                        self.model_file(i),
                        crs,
                        log,
                        expected=len(data),
                        docker=docker,
                    )
                return f"{len(data)} footprints"

            return run_tasks(
                db,
                "reconstruct",
                areas.index.tolist(),
                job,
                signature,
                self.model_file,
                **execution,
            )

    @staticmethod
    def _check_job(db, stage, i, path):
        row = db.execute(
            "SELECT state,outputs FROM jobs WHERE stage=? AND tile=?", (stage, i)
        ).fetchone()
        managed = db.execute(
            "SELECT 1 FROM meta WHERE name IN ('index2d','index3d') LIMIT 1"
        ).fetchone()
        if (managed and not row) or (
            row and (row[0] != "complete" or json.loads(row[1]) != stamp(path))
        ):
            raise ValueError(f"Missing, changed or failed {stage} output for tile {i}")

    def post(self):
        if not self.city.is_dir():
            raise ValueError(f"No CityJSON directory at {self.city}")
        with self.lock, journal(self.root) as db:
            meta = recall(db, "index2d", {})
            if meta.get("incomplete"):
                raise ValueError("Incomplete footprint index. Re-run index2d")
            ids = meta.get("ids") or sorted(
                int(m[1])
                for p in self.city.iterdir()
                if (m := re.fullmatch(r"tile_(\d+)\.city\.json", p.name))
            )
            if not ids:
                raise ValueError("No CityJSON tiles found")
            for i in ids:
                self._check_job(db, "reconstruct", i, self.model_file(i))
                cityjson.postprocess(self.model_file(i), i)
            return f"Processed {len(ids)} CityJSON tiles"

    def validate(self, *, coverage=False):
        with self.lock, journal(self.root) as db:
            frame = self._areas(db)
            target = spatial.metric_crs(frame.crs)
            for i in frame.index.tolist():
                self._check_job(db, "tile3d", i, self.cloud(i))
                self._check_job(db, "reconstruct", i, self.model_file(i))
                if not self.footprint(i).is_file():
                    raise ValueError(f"Missing footprints for tile {i}")
                pointcloud.inspect_las(self.cloud(i), target)
                if coverage:
                    pointcloud.check_coverage(self.cloud(i), gpd.read_file(self.footprint(i)))
                expected = int(frame.loc[i, "buildings"]) if "buildings" in frame else None
                data = cityjson.load(self.model_file(i), expected=expected)
                reference = data.get("metadata", {}).get("referenceSystem")
                if reference and reference.rsplit("/", 1)[-1] != str(target.to_epsg()):
                    raise ValueError(f"CityJSON CRS differs from footprints for tile {i}")
                if any(not key.startswith(f"T{i}_") for key in data["CityObjects"]):
                    raise ValueError(f"Unprefixed CityObject IDs for tile {i}. Run post")
            return f"Validated {len(frame)} tiles"

    def status(self):
        if not (self.root / "progress.sqlite").exists():
            raise ValueError("No project progress recorded")
        with journal(self.root) as db:
            ids = recall(db, "index2d", {}).get("ids", [])
            rows = {
                (stage, i): (state, detail)
                for stage, i, state, detail in db.execute(
                    "SELECT stage,tile,state,detail FROM jobs"
                )
            }
            return [
                (
                    i,
                    *rows.get(("tile3d", i), ("pending", "")),
                    *rows.get(("reconstruct", i), ("pending", "")),
                )
                for i in sorted(set(ids) | {i for _, i in rows})
            ]

    def run(
        self,
        footprints,
        pointcloud,
        *,
        resume=False,
        force=False,
        limit=3500,
        buffer=10,
        max_vertices=None,
        id_field=None,
        notify=None,
        engine=DEFAULT_ENGINE,
        **execution,
    ):
        needed("entwine", "pdal", reconstruction_executable(engine))
        if geoflow.uses_docker(engine):
            geoflow.image_id()
        self.prepare()
        summaries = []

        def record(summary):
            summaries.append(summary)
            if notify:
                notify(summary)

        with self.lock:
            record(
                self.index_footprints(
                    footprints,
                    limit=limit,
                    buffer=buffer,
                    max_vertices=max_vertices,
                    id_field=id_field,
                    resume=resume,
                )
            )
            record(self.index_pointcloud(pointcloud, resume=resume, force=force))
            record(self.tile(resume=resume, **execution))
            record(self.reconstruct(engine=engine, resume=resume, **execution))
            record(self.validate())
        return summaries
