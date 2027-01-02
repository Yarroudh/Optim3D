# Building reconstruction in Marseille

Facet, GeoFlow and Roofer used the same [LiDAR survey](https://lod2bench.maps.science/lidar/periurban1.laz)
and [building footprints](https://lod2bench.maps.science/footprints/periurban1.gpkg)
from the Periurban 1 area of the [IGN LoD2 benchmark](https://sites.google.com/view/lod2-building-benchmark).

## Results

Facet and GeoFlow reconstructed all 252 buildings. Their average roof height
errors differed by just 4 mm at LoD 2.2. Roofer reconstructed 238 buildings
and returned footprints for the remaining 14.

| CityJSON models | Roof height error at LoD 2.2 | Points within 30 cm | Time for all levels |
| --- | ---: | ---: | ---: |
| [Facet 0.1.0](results/facet.city.json) | 17.2 cm | 92.8% | 4.01 s |
| [GeoFlow 2022.06.17](results/geoflow.city.json) | 17.6 cm | 92.3% | 75.36 s |
| [Roofer 1.0.0](results/roofer.city.json) | 19.5 cm | 91.1% | 8.13 s |

Each time is the median of three runs. Facet and Roofer each used seven
workers. GeoFlow ran under emulation in Docker, which adds overhead.

## Roof shapes

The fourth row shows how the engines handle the right wing of `ign_60`.
Facet and GeoFlow each model it with five roof faces. Roofer uses two.

![Five buildings at LoD 2.2, with Facet on the left, GeoFlow in the middle and Roofer on the right](results/roofs.png)

To find these buildings in the models, look up the row labels in `OIDN`
for Facet and Roofer or `OGRLoader.OIDN` for GeoFlow.

## Height accuracy by level of detail

The largest difference was at LoD 1.3, where the engines split buildings
into sections of different heights. Facet used more sections and came
closer to the measured heights.

| Level of detail | Facet | GeoFlow | Roofer |
| --- | ---: | ---: | ---: |
| LoD 1.2 (single height) | 106.8 cm | 106.3 cm | 106.6 cm |
| LoD 1.3 (stepped roofs) | 73.9 cm | 90.7 cm | 91.9 cm |
| LoD 2.2 (detailed roofs) | 17.2 cm | 17.6 cm | 19.5 cm |

After reserving 20% of the building points at random for evaluation,
252 of the 316 footprints had enough data for both reconstruction and testing.

The height errors are mean absolute differences between measured and
modelled heights where all three engines produced a roof. The percentages
within 30 cm use all 160,624 evaluation points. A missing roof counts as a miss.
