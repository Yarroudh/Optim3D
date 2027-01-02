"""Generate a small, reproducible classified LAS and footprint dataset."""

from pathlib import Path

import geopandas as gpd
import laspy
import numpy as np
from pyproj import CRS
from shapely.geometry import box


def sample(folder):
    folder.mkdir(exist_ok=True)
    data = gpd.GeoDataFrame(
        {"OIDN": [5, 8]},
        geometry=[box(100000, 100000, 100010, 100010), box(100040, 100040, 100050, 100050)],
        crs=31370,
    )
    path = folder / "two buildings.gpkg"
    data.to_file(path, index=False)
    las = laspy.create(point_format=3, file_version="1.2")
    las.header.add_crs(CRS.from_epsg(31370))
    x, y = np.meshgrid(np.arange(99995, 100055, dtype=float), np.arange(99995, 100055, dtype=float))
    roof = ((x >= 100000) & (x <= 100010) & (y >= 100000) & (y <= 100010)) | (
        (x >= 100040) & (x <= 100050) & (y >= 100040) & (y <= 100050)
    )
    las.x = x.ravel()
    las.y = y.ravel()
    las.z = np.where(roof, 40.0, 30.0).ravel()
    las.classification = np.where(roof, 6, 2).ravel().astype("uint8")
    cloud = folder / "input scan.las"
    las.write(cloud)
    return path, cloud


if __name__ == "__main__":
    print(*sample(Path("sample-data")), sep="\n")
