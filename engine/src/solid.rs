//! Clip fitted planes to the footprint and stitch oriented CityJSON solids.
use std::collections::{BTreeMap, BTreeSet};

use crate::{
    partition::{Layout, XY, grid, height},
    roof::Plane,
};
use geo::{
    BooleanOps, BoundingRect, Distance, Euclidean, Intersects, Line, Point, Polygon, Triangle,
};
use serde_json::{Value, json};

type Vertex = [i64; 3];
// All levels share one vertex table. Keep millimetre ordinates small even
// for projected CRSs with northings of several million metres.
#[derive(Default)]
pub struct Vertices {
    pub coordinates: Vec<Vertex>,
    indices: BTreeMap<Vertex, usize>,
}
impl Vertices {
    pub fn index(&mut self, vertex: Vertex) -> usize {
        *self.indices.entry(vertex).or_insert_with(|| {
            self.coordinates.push(vertex);
            self.coordinates.len() - 1
        })
    }
}
type Face = Vec<Vec<Vertex>>;
pub struct Shell(Vec<(usize, Face)>);

pub fn clip(poly: &Polygon, cut: Plane) -> Option<geo::MultiPolygon> {
    let bbox = poly.bounding_rect()?;
    let (a, b) = (bbox.min(), bbox.max());
    let rect = [
        (a.x - 1., a.y - 1.),
        (b.x + 1., a.y - 1.),
        (b.x + 1., b.y + 1.),
        (a.x - 1., b.y + 1.),
    ];
    let mut ring = vec![];
    for (i, &(x, y)) in rect.iter().enumerate() {
        let (u, v) = rect[(i + 1) % 4];
        let s = cut.z(x, y);
        let t = cut.z(u, v);
        if s <= 0. {
            ring.push((x, y))
        }
        if (s <= 0.) != (t <= 0.) {
            let f = s / (s - t);
            ring.push((x + f * (u - x), y + f * (v - y)));
        }
    }
    if ring.len() < 3 {
        return None;
    }
    Some(poly.intersection(&Polygon::new(ring.into(), vec![])))
}

fn edges<T>(r: &[T]) -> impl Iterator<Item = (&T, &T)> {
    r.iter().zip(r.iter().cycle().skip(1))
}

type Sides = BTreeMap<(XY, XY), usize>;

// Cancel edges between cells with the same label. The remaining directed
// edges describe both exterior contours and holes, including courtyards.
fn contours(layout: &Layout, labels: &[usize]) -> Option<Sides> {
    let mut sides = Sides::new();
    for (cell, &label) in layout.cells.iter().zip(labels) {
        for line in cell.rings().flat_map(|r| r.lines()) {
            let (a, b) = (grid(line.start), grid(line.end));
            if a == b {
                continue;
            }
            if sides.get(&(b, a)) == Some(&label) {
                sides.remove(&(b, a));
            } else if sides.insert((a, b), label).is_some() {
                return None;
            }
        }
    }
    // Remove redundant intersections on straight lines. Keep vertices
    // wherever a third surface meets either side of the edge.
    let mut neighbours: BTreeMap<XY, BTreeSet<XY>> = BTreeMap::new();
    for &(a, b) in sides.keys() {
        neighbours.entry(a).or_default().insert(b);
        neighbours.entry(b).or_default().insert(a);
    }
    for p in neighbours.keys().copied().collect::<Vec<_>>() {
        if neighbours[&p].len() != 2 {
            continue;
        }
        let mut it = neighbours[&p].iter();
        let (a, b) = (*it.next()?, *it.next()?);
        let dx = (b[0] - a[0]) as f64;
        let dy = (b[1] - a[1]) as f64;
        let cross = dx * (p[1] - a[1]) as f64 - dy * (p[0] - a[0]) as f64;
        if cross.abs() > 0.0015 * 1000. * dx.hypot(dy)
            || sides.contains_key(&(a, b))
            || sides.contains_key(&(b, a))
        {
            continue;
        }
        let mut ok = true;
        for (u, v) in [(a, b), (b, a)] {
            ok &= sides.get(&(u, p)) == sides.get(&(p, v));
        }
        if !ok {
            continue;
        }
        for (u, v) in [(a, b), (b, a)] {
            if let Some(l) = sides.remove(&(u, p)) {
                sides.remove(&(p, v));
                sides.insert((u, v), l);
            }
            neighbours.get_mut(&u)?.remove(&p);
            neighbours.get_mut(&u)?.insert(v);
        }
    }
    Some(sides)
}

// A noisy height boundary can follow a staircase through the arrangement.
// Simplify both sides together. Only move interior seams, never a footprint,
// courtyard, junction or the end of a shared ridge.
fn straighten(sides: &mut Sides, planes: &[Plane]) {
    let point = |[x, y]: XY| Point::new(x as f64, y as f64);
    let key = |a: XY, b: XY| (a.min(b), a.max(b));
    let mut removed = BTreeMap::<_, Vec<XY>>::new();
    let mut links: BTreeMap<XY, BTreeSet<XY>> = BTreeMap::new();
    for &(a, b) in sides.keys() {
        links.entry(a).or_default().insert(b);
        links.entry(b).or_default().insert(a);
    }
    let mut pending = links.keys().copied().collect::<BTreeSet<_>>();
    while let Some(p) = pending.pop_first() {
        let mut it = links[&p].iter().copied();
        let (Some(a), Some(b), None) = (it.next(), it.next(), it.next()) else {
            continue;
        };
        let (Some(&i), Some(&j)) = (sides.get(&(a, p)), sides.get(&(p, a))) else {
            continue;
        };
        if sides.get(&(p, b)) != Some(&i)
            || sides.get(&(b, p)) != Some(&j)
            || links[&a].contains(&b)
        {
            continue;
        }
        let delta = planes[i].difference(planes[j]);
        if height(delta, p).abs() <= 0.004
            && (height(delta, a).abs() <= 0.004 || height(delta, b).abs() <= 0.004)
        {
            continue;
        }
        // Bound displacement of the entire original chain to 30 cm.
        let line = Line::new(point(a), point(b));
        if [key(a, p), key(p, b)]
            .iter()
            .filter_map(|k| removed.get(k))
            .flatten()
            .copied()
            .chain([p])
            .any(|q| Euclidean.distance(&line, &point(q)) > 300.)
        {
            continue;
        }
        // For a planar subdivision, sweeping over any other vertex could
        // change topology, including swallowing an island or a hole.
        let sweep = Triangle::new(point(a).0, point(p).0, point(b).0);
        if links
            .keys()
            .any(|&v| v != a && v != b && v != p && sweep.intersects(&point(v)))
        {
            continue;
        }
        let mut chain = vec![p];
        for (u, v, l) in [(a, b, i), (b, a, j)] {
            chain.extend(removed.remove(&key(u, p)).unwrap_or_default());
            sides.remove(&(u, p));
            sides.remove(&(p, v));
            sides.insert((u, v), l);
            let ns = links.get_mut(&u).unwrap();
            ns.remove(&p);
            ns.insert(v);
            pending.insert(u);
        }
        removed.insert(key(a, b), chain);
        links.remove(&p);
    }
}

fn split_crossings(sides: &mut Sides, planes: &[Plane]) {
    let mut splits = vec![];
    for (&(a, b), &i) in sides.iter() {
        if a >= b {
            continue;
        }
        if let Some(&j) = sides.get(&(b, a)) {
            let delta = planes[i].difference(planes[j]);
            let (s, t) = (height(delta, a), height(delta, b));
            if s * t < 0. && s.abs().min(t.abs()) > 0.003 {
                let p = [0, 1].map(|k| a[k] + ((b[k] - a[k]) as f64 * s / (s - t)).round() as i64);
                if p != a && p != b {
                    splits.push((a, b, p, i, j))
                }
            }
        }
    }
    for (a, b, p, i, j) in splits {
        for (u, v, l) in [(a, b, i), (b, a, j)] {
            sides.remove(&(u, v));
            sides.insert((u, p), l);
            sides.insert((p, v), l);
        }
    }
}

fn faces(
    out: &mut Vec<(usize, Face)>,
    label: usize,
    mut paths: BTreeMap<(Vertex, Vertex), ()>,
) -> Option<()> {
    let mut outer = vec![];
    let mut holes = vec![];
    while let Some((&(a, b), _)) = paths.first_key_value() {
        let mut ring = vec![a];
        paths.remove(&(a, b));
        let mut p = b;
        while p != a {
            ring.push(p);
            let (&(u, v), _) = paths.range((p, [i64::MIN; 3])..).next()?;
            if u != p {
                return None;
            }
            paths.remove(&(p, v));
            p = v;
        }
        if ring.len() < 3 || ring.iter().collect::<BTreeSet<_>>().len() != ring.len() {
            return None;
        }
        let xy: geo::LineString = ring.iter().map(|p| (p[0] as f64, p[1] as f64)).collect();
        let poly = Polygon::new(xy, vec![]);
        use geo::{Area, Validation};
        if !poly.is_valid() {
            return None;
        }
        if poly.signed_area() > 0. {
            outer.push((poly, vec![ring]));
        } else {
            holes.push((poly, ring));
        }
    }
    for (poly, hole) in holes {
        use geo::{Area, Contains};
        let (_, shell) = outer
            .iter_mut()
            .filter(|(p, _)| p.contains(&poly))
            .min_by(|a, b| a.0.unsigned_area().total_cmp(&b.0.unsigned_area()))?;
        shell.push(hole);
    }
    for (_, mut face) in outer {
        if label == 0 {
            for ring in &mut face {
                ring.reverse();
            }
        }
        out.push((label, face));
    }
    Some(())
}

impl Shell {
    pub fn build(layout: &Layout, labels: &[usize], planes: &[Plane], ground: f64) -> Option<Self> {
        let floor = (ground * 1000.).round() as i64;
        let mut sides = contours(layout, labels)?;
        straighten(&mut sides, planes);
        split_crossings(&mut sides, planes);
        let mut levels: BTreeMap<XY, BTreeSet<i64>> = BTreeMap::new();
        let mut nodes = BTreeMap::new();
        for (&(a, b), &l) in &sides {
            for p in [a, b] {
                let z = (height(planes[l], p) * 1000.).round() as i64;
                if z <= floor + 10 {
                    return None;
                }
                let values = levels.entry(p).or_default();
                let z = values.range(z - 4..=z + 4).next().copied().unwrap_or(z);
                values.insert(z);
                nodes.insert((p, l), [p[0], p[1], z]);
            }
        }
        let mut result = vec![];
        let mut top = BTreeMap::<usize, BTreeMap<_, _>>::new();
        let mut base = BTreeMap::new();
        for (&(a, b), &label) in &sides {
            let (p, q) = (nodes[&(a, label)], nodes[&(b, label)]);
            top.entry(label).or_default().insert((p, q), ());
            let (lo_a, lo_b) = if let Some(&other) = sides.get(&(b, a)) {
                let (s, t) = (nodes[&(a, other)][2], nodes[&(b, other)][2]);
                if p[2] <= s && q[2] <= t {
                    continue;
                }
                if p[2] < s || q[2] < t {
                    return None;
                }
                (s, t)
            } else {
                base.insert(([a[0], a[1], floor], [b[0], b[1], floor]), ());
                (floor, floor)
            };
            let mut wall = vec![q, p];
            for &z in levels[&a].range(lo_a..p[2]).rev() {
                wall.push([a[0], a[1], z])
            }
            if lo_a == floor {
                wall.push([a[0], a[1], floor]);
                wall.push([b[0], b[1], floor]);
            }
            for &z in levels[&b].range(lo_b..q[2]) {
                wall.push([b[0], b[1], z])
            }
            result.push((2, vec![wall]));
        }
        if base.is_empty() {
            return None;
        }
        faces(&mut result, 0, base)?;
        for (_, paths) in top {
            faces(&mut result, 1, paths)?;
        }
        let shell = Self(result);
        shell.closed(layout.holes).then_some(shell)
    }
    pub fn roof_size(&self) -> usize {
        self.0
            .iter()
            .filter(|(l, _)| *l == 1)
            .flat_map(|(_, face)| face.iter())
            .map(Vec::len)
            .sum()
    }
    // Reverse edge pairs alone cannot detect an unintended shaft through
    // the roof or two closed components touching at a single vertex.
    fn closed(&self, holes: usize) -> bool {
        let mut bases = self.0.iter().filter(|(label, _)| *label == 0);
        if bases.next().is_none_or(|(_, face)| face.len() != holes + 1) || bases.next().is_some() {
            return false;
        }
        let mut sides = BTreeMap::new();
        let mut links = BTreeMap::<Vertex, BTreeMap<Vertex, Vertex>>::new();
        let mut faces = 0_isize;
        for (i, (_, face)) in self.0.iter().enumerate() {
            faces += 2 - face.len() as isize;
            for ring in face {
                if ring.len() < 3 {
                    return false;
                }
                for (j, (&a, &b)) in edges(ring).enumerate() {
                    if a == b || sides.insert((a, b), i).is_some() {
                        return false;
                    }
                    links
                        .entry(b)
                        .or_default()
                        .insert(a, ring[(j + 2) % ring.len()]);
                }
            }
        }
        if links.len() as isize - sides.len() as isize / 2 + faces != 2 - 2 * holes as isize {
            return false;
        }
        // Every edge has two opposite incidences and every vertex has
        // exactly one cycle of incident faces.
        let mut adj = vec![vec![]; self.0.len()];
        for (&(a, b), &i) in &sides {
            let Some(&j) = sides.get(&(b, a)) else {
                return false;
            };
            adj[i].push(j);
        }
        for cycle in links.values_mut() {
            let mut v = *cycle.first_key_value().unwrap().0;
            while let Some(next) = cycle.remove(&v) {
                v = next;
            }
            if !cycle.is_empty() {
                return false;
            }
        }
        let mut seen = vec![false; self.0.len()];
        let mut queue = vec![0];
        while let Some(i) = queue.pop() {
            if !seen[i] {
                seen[i] = true;
                queue.append(&mut adj[i]);
            }
        }
        seen.into_iter().all(|v| v)
    }

    pub fn cityjson(&self, vertices: &mut Vertices, offset: [i64; 2], lod: &str) -> Value {
        let mut labels = vec![];
        let mut faces = vec![];
        for (label, face) in &self.0 {
            labels.push(*label);
            let mut rings = vec![];
            for ring in face {
                let mut ids = vec![];
                for &[x, y, z] in ring {
                    let v = [x + offset[0], y + offset[1], z];
                    ids.push(vertices.index(v));
                }
                rings.push(ids);
            }
            faces.push(rings);
        }
        json!({"type":"Solid","lod":lod,"boundaries":[faces],
               "semantics":{"surfaces":[{"type":"GroundSurface"},{"type":"RoofSurface"},{"type":"WallSurface"}],"values":[labels]}})
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use geo::LineString;

    #[test]
    fn courtyard_is_open_through_roof_and_floor() {
        let footprint = Polygon::new(
            LineString::from(vec![(0., 0.), (10., 0.), (10., 10.), (0., 10.)]),
            vec![LineString::from(vec![
                (2., 2.),
                (2., 8.),
                (8., 8.),
                (8., 2.),
            ])],
        );
        let layout = Layout::flat(&footprint, 8.);
        let shell = Shell::build(&layout, &layout.labels, &layout.planes, 0.).unwrap();
        assert_eq!(shell.0.len(), 10);
        assert!(shell.closed(1));
        assert!(!shell.closed(0), "reject holes absent from the source");
        assert!(
            shell
                .0
                .iter()
                .all(|(label, rings)| rings.len() == if *label == 2 { 1 } else { 2 })
        );
    }

    fn seam(p: XY) -> Sides {
        let mut sides = Sides::new();
        for (u, v) in [([0, 0], p), (p, [4000, 0])] {
            sides.insert((u, v), 0);
            sides.insert((v, u), 1);
        }
        sides
    }

    #[test]
    fn remove_jog_on_both_faces_but_keep_junctions_and_corners() {
        let planes = [Plane(0., 0., 5.), Plane(0., 0., 8.)];
        let p = [2000, 180];
        let mut sides = seam(p);
        straighten(&mut sides, &planes);
        assert_eq!(
            sides,
            Sides::from([(([0, 0], [4000, 0]), 0), (([4000, 0], [0, 0]), 1)])
        );
        let mut branch = seam(p);
        branch.insert((p, [2000, 2000]), 2);
        let mut island = seam(p);
        island.insert(([2000, 100], [2001, 101]), 2);
        for original in [seam([2000, 1000]), branch, island] {
            let mut sides = original.clone();
            straighten(&mut sides, &planes);
            assert_eq!(sides, original);
        }
    }
}
