"""Download a cropped AHN4 point cloud and BAG footprints from PDOK in Delft."""

import json
import subprocess
from pathlib import Path
from urllib.request import urlopen

import geopandas as gpd
from shapely.geometry import box

BAG = (
    "https://api.pdok.nl/kadaster/bag/ogc/v2/collections/pand/items?"
    "bbox=85050,448100,85300,448400&bbox-crs=http://www.opengis.net/def/crs/EPSG/0/28992"
    "&crs=http://www.opengis.net/def/crs/EPSG/0/28992&limit=1000&f=json"
)
AHN = "https://fsn1.your-objectstorage.com/hwh-ahn/AHN4_KM/01_LAZ/AHN4_C_085000_448000.COPC.LAZ"


def buildings(response):
    if any(link["rel"] == "next" for link in response["links"]):
        raise ValueError("The supplied BAG query exceeded one page")
    data = gpd.GeoDataFrame.from_features(response, crs=28992)
    # Use registered buildings that predate AHN4 and leave a 10 m LiDAR margin.
    selected = (
        (data.status == "Pand in gebruik")
        & (data.bouwjaar < 2020)
        & data.gebruiksdoel.notna()
        & data.within(box(85030, 448080, 85320, 448420))
    )
    return data.loc[
        selected, ["identificatie", "bouwjaar", "gebruiksdoel", "geometry"]
    ].reset_index(drop=True)


def download(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("delft.json", "buildings.gpkg", "ahn4.las"):
        if (folder / name).exists():
            raise FileExistsError(f"Refusing to overwrite {folder / name}. Use a fresh directory.")
    with urlopen(BAG, timeout=60) as response:
        payload = response.read()
    footprints = buildings(json.loads(payload))
    (folder / "delft.json").write_bytes(payload)
    footprints.to_file(folder / "buildings.gpkg", index=False)
    stages = [
        {
            "type": "readers.copc",
            "filename": AHN,
            "bounds": "([85020,85330],[448070,448430])",
            "requests": 4,
        },
        {
            "type": "writers.las",
            "filename": "ahn4.las",
            "scale_x": 0.001,
            "scale_y": 0.001,
            "scale_z": 0.001,
            "offset_x": "auto",
            "offset_y": "auto",
            "offset_z": "auto",
            "a_srs": "EPSG:28992",
        },
    ]
    subprocess.run(
        ["pdal", "pipeline", "--stdin"],
        cwd=folder,
        input=json.dumps({"pipeline": stages}),
        text=True,
        check=True,
    )
    print(f"Downloaded {len(footprints)} buildings and an AHN4 crop to {folder}")


if __name__ == "__main__":
    download(Path("output/ahn-check"))
