//! Read a tile of LAS points once, assigning observations to nearby footprints.
mod label;
mod partition;
mod roof;
mod solid;

use geo::{
    Area, BoundingRect, Distance, Euclidean, Intersects, LineString, MapCoords, Point, Polygon,
    Validation,
};
use las::point::Classification;
use rayon::prelude::*;
use rstar::{
    AABB, RTree,
    primitives::{GeomWithData, Rectangle},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    error::Error,
    fs::File,
    io::{BufReader, BufWriter, Write},
    num::NonZeroUsize,
    time::Instant,
};

#[derive(Deserialize)]
struct Feature {
    attributes: Value,
    polygons: Vec<Vec<Vec<[f64; 2]>>>,
}
#[derive(Deserialize)]
struct Tile {
    epsg: u32,
    threads: Option<NonZeroUsize>,
    features: Vec<Feature>,
}

struct Part {
    polygon: Polygon,
    ground: Vec<(f64, f64)>,
    points: Vec<roof::Point>,
}

// Fitting is independent for each component. Only the ordered writer
// assigns indices in the vertex table shared across the tile.
struct Model {
    attrs: Value,
    offset: [i64; 2],
    basic: solid::Shell,
    detailed: Option<solid::Shell>,
    stepped: Option<solid::Shell>,
}

impl Model {
    fn geometry(&self, vertices: &mut solid::Vertices) -> Value {
        let detailed = self.detailed.as_ref().unwrap_or(&self.basic);
        let stepped = self.stepped.as_ref().unwrap_or(&self.basic);
        json!([
            detailed.cityjson(vertices, self.offset, "2.2"),
            self.basic.cityjson(vertices, self.offset, "1.2"),
            stepped.cityjson(vertices, self.offset, "1.3")
        ])
    }
}

impl Part {
    fn build(&self) -> Result<Model, &'static str> {
        if self.points.len() < 3 {
            return Err("insufficient_roof_points");
        }
        if self.ground.is_empty() {
            return Err("missing_ground");
        }
        let nearby = self.ground.iter().filter(|(dist, _)| *dist <= 4.).count();
        let base = roof::quantile(
            self.ground
                .iter()
                .filter(|(dist, _)| nearby < 5 || *dist <= 4.)
                .map(|(_, z)| *z)
                .collect(),
            0.1,
        );
        let centre = self.polygon.bounding_rect().unwrap().center();
        let (x, y) = (centre.x.round(), centre.y.round());
        let local = self.polygon.map_coords(|v| geo::coord! {x:v.x-x,y:v.y-y});
        let points: Vec<_> = self
            .points
            .iter()
            .map(|p| [p[0] - x, p[1] - y, p[2]])
            .collect();
        let mut axes = [0., 0.];
        for line in local.exterior().lines() {
            let (sin, cos) = (4. * line.dy().atan2(line.dx())).sin_cos();
            let len = line.dx().hypot(line.dy());
            axes[0] += len * cos;
            axes[1] += len * sin;
        }
        let heading = axes[1].atan2(axes[0]) / 4.;
        let level = roof::quantile(points.iter().map(|p| p[2]).collect(), 0.7);
        let flat = partition::Layout::flat(&local, level);
        let basic =
            solid::Shell::build(&flat, &flat.labels, &flat.planes, base).ok_or("invalid_solid")?;
        let (layout, detailed) = partition::reconstruct(&local, &points, base, heading).unzip();
        let fallback = detailed.is_none();
        let layout = layout.as_ref().unwrap_or(&flat);
        let (groups, levels) = layout.blocks(level);
        let stepped = solid::Shell::build(layout, &groups, &levels, base);
        let active: std::collections::BTreeSet<_> = layout.labels.iter().copied().collect();
        let kind = if fallback {
            "flat"
        } else if active.len() == 1 {
            let p = layout.planes[layout.labels[0]];
            if p.0.hypot(p.1) < 0.012 {
                "flat"
            } else {
                "shed"
            }
        } else if active.len() == 2 {
            let delta = layout.planes[*active.first().unwrap()]
                .difference(layout.planes[*active.last().unwrap()]);
            if delta.0.hypot(delta.1) < 0.05 {
                "step"
            } else {
                "ridge"
            }
        } else {
            "complex"
        };
        let error = if fallback {
            points
                .iter()
                .map(|&p| flat.planes[0].residual(p))
                .sum::<f64>()
                / points.len() as f64
        } else {
            layout
                .samples
                .iter()
                .zip(&layout.labels)
                .flat_map(|(group, &l)| {
                    let plane = layout.planes[l];
                    group.iter().map(move |&p| plane.residual(p))
                })
                .sum::<f64>()
                / points.len() as f64
        };
        let attrs = json!({"status":"ok","roof_type":kind,"fallback":fallback,
            "lod13_fallback":stepped.is_none(),"roof_points":points.len(),"fit_mae":error,"ground":base});
        let offset = [(x * 1000.) as i64, (y * 1000.) as i64];
        Ok(Model {
            attrs,
            offset,
            basic,
            detailed,
            stepped,
        })
    }
}

type FootprintIndex = RTree<GeomWithData<Rectangle<[f64; 2]>, usize>>;

enum Observation {
    Roof(roof::Point),
    Ground(f64, f64),
}

// Bound temporary storage and preserve LAS order within every part. The
// order matters because local plane candidates are sampled by position.
fn assign_batch(parts: &mut [Part], tree: &FootprintIndex, batch: &[(roof::Point, bool)]) {
    let chunks: Vec<_> = batch
        .par_chunks(2048)
        .map(|chunk| {
            let mut hits = vec![];
            for &([x, y, z], is_roof) in chunk {
                let pt = Point::new(x, y);
                for b in tree.locate_in_envelope_intersecting(&AABB::from_point([x, y])) {
                    let poly = &parts[b.data].polygon;
                    if is_roof {
                        if poly.intersects(&pt) {
                            hits.push((b.data, Observation::Roof([x, y, z])));
                        }
                    } else {
                        let distance = Euclidean.distance(&pt, poly);
                        if distance <= 10. {
                            hits.push((b.data, Observation::Ground(distance, z)));
                        }
                    }
                }
            }
            hits
        })
        .collect();
    for (i, hit) in chunks.into_iter().flatten() {
        match hit {
            Observation::Roof(p) => parts[i].points.push(p),
            Observation::Ground(d, z) => parts[i].ground.push((d, z)),
        }
    }
}

fn read_points(
    path: &std::ffi::OsStr,
    parts: &mut [Part],
    tree: &FootprintIndex,
) -> Result<(), las::Error> {
    let mut reader = las::Reader::from_path(path)?;
    const BATCH_SIZE: usize = 65_536;
    let mut batch = Vec::with_capacity(BATCH_SIZE);
    for p in reader.points() {
        let p = p?;
        if p.is_withheld {
            continue;
        }
        let roof = match p.classification {
            Classification::Building => true,
            Classification::Ground => false,
            _ => continue,
        };
        batch.push(([p.x, p.y, p.z], roof));
        if batch.len() == BATCH_SIZE {
            assign_batch(parts, tree, &batch);
            batch.clear();
        }
    }
    assign_batch(parts, tree, &batch);
    Ok(())
}

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if args.len() != 3 {
        return Err("Usage: optim3d-facet footprints.json tile.las model.city.json".into());
    }
    let tile: Tile = serde_json::from_reader(BufReader::new(File::open(&args[0])?))?;
    let mut parts = vec![];
    let mut boxes = vec![];
    let mut parents = vec![];
    for feature in tile.features {
        let start = parts.len();
        for rings in feature.polygons {
            let mut rings = rings.into_iter().map(LineString::from);
            let polygon = Polygon::new(rings.next().ok_or("empty polygon")?, rings.collect());
            if !polygon.is_valid() || polygon.unsigned_area() <= 0. {
                return Err("Invalid footprint".into());
            }
            let bbox = polygon.bounding_rect().unwrap();
            let rect = Rectangle::from_corners(
                [bbox.min().x - 10., bbox.min().y - 10.],
                [bbox.max().x + 10., bbox.max().y + 10.],
            );
            boxes.push(GeomWithData::new(rect, parts.len()));
            parts.push(Part {
                polygon,
                points: vec![],
                ground: vec![],
            });
        }
        if start == parts.len() {
            return Err("Empty footprint".into());
        }
        parents.push((feature.attributes, parts.len() - start));
    }
    let count = parts.len();
    let mut pool = rayon::ThreadPoolBuilder::new();
    if let Some(threads) = tile.threads {
        pool = pool.num_threads(threads.get().min(count.max(1)));
    }
    pool.build_global()?;
    eprintln!("Reconstruction threads = {}", rayon::current_num_threads());
    let start = Instant::now();
    read_points(&args[1], &mut parts, &RTree::bulk_load(boxes))?;
    let fit_start = Instant::now();
    // Indexed collection preserves input order even when complex roofs
    // finish later. Drop each part's observations once fitting completes.
    let models: Vec<_> = parts
        .into_par_iter()
        .map(|part| {
            let result = part.build();
            (part.polygon, result)
        })
        .collect();
    let mut models = models.into_iter().enumerate();
    eprintln!(
        "Point assignment {:.3}s, roof reconstruction {:.3}s",
        fit_start.duration_since(start).as_secs_f64(),
        fit_start.elapsed().as_secs_f64()
    );
    let mut objects = BTreeMap::new();
    let mut vertices = solid::Vertices::default();
    let mut failed = 0;
    for (i, (mut attrs, part_count)) in parents.into_iter().enumerate() {
        let id = format!("B{i}");
        let mut children = vec![];
        let mut issues = vec![];
        let mut footprints = vec![];
        for (j, (polygon, model)) in models.by_ref().take(part_count) {
            use geo::{
                BooleanOps,
                orient::{Direction, Orient},
            };
            let mut rings = vec![];
            for ring in polygon.orient(Direction::Default).rings() {
                let mut ids = vec![];
                for c in ring.coords().skip(1) {
                    let [x, y] = partition::grid(*c);
                    ids.push(vertices.index([x, y, 0]));
                }
                rings.push(ids);
            }
            footprints.push(rings);
            match model {
                Ok(model) => {
                    let geometry = model.geometry(&mut vertices);
                    let attributes = model.attrs;
                    let child = format!("P{j}_0");
                    objects.insert(child.clone(),json!({"type":"BuildingPart","parents":[id],"attributes":attributes,"geometry":geometry}));
                    children.push(child);
                }
                Err(reason) => {
                    issues.push(reason);
                    failed += 1;
                }
            }
        }
        let mut building = json!({"type":"Building","geometry":[{"type":"MultiSurface","lod":"0","boundaries":footprints}]});
        if !children.is_empty() {
            building["children"] = json!(children);
        }
        if !issues.is_empty() {
            attrs["facet_issues"] = json!(issues);
        }
        building["attributes"] = attrs;
        objects.insert(id, building);
    }
    eprintln!("{} parts, {} without geometry", count, failed);
    if failed == count {
        return Err("No reconstructable parts in tile".into());
    }
    let mut vertices = vertices.coordinates;
    let [x, y, _] = vertices[0];
    let origin = [x / 1000, y / 1000, 0];
    for v in &mut vertices {
        for k in 0..2 {
            v[k] -= origin[k] * 1000;
        }
    }
    let mut out = BufWriter::new(File::create(&args[2])?);
    serde_json::to_writer(
        &mut out,
        &json!({
            "type":"CityJSON","version":"1.1","CityObjects":objects,"vertices":vertices,
            "transform":{"scale":[0.001,0.001,0.001],"translate":origin},
            "metadata":{"referenceSystem":format!("https://www.opengis.net/def/crs/EPSG/0/{}",tile.epsg)}
        }),
    )?;
    out.flush()?;
    Ok(())
}
