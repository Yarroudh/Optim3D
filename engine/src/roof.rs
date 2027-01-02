//! All coordinates are in metres, relative to a local XY origin.
pub type Point = [f64; 3];

#[derive(Clone, Copy, Debug)]
pub struct Plane(pub f64, pub f64, pub f64);

impl Plane {
    pub fn z(self, x: f64, y: f64) -> f64 {
        self.0 * x + self.1 * y + self.2
    }
    pub fn residual(self, [x, y, z]: Point) -> f64 {
        (self.z(x, y) - z).abs()
    }
    fn plausible(self) -> bool {
        self.0.hypot(self.1) <= 2.0 && self.2.is_finite()
    }
    pub fn difference(self, other: Plane) -> Plane {
        Plane(self.0 - other.0, self.1 - other.1, self.2 - other.2)
    }
}

pub fn quantile(mut data: Vec<f64>, q: f64) -> f64 {
    let n = ((data.len() - 1) as f64 * q).round() as usize;
    *data.select_nth_unstable_by(n, f64::total_cmp).1
}

// Centred least squares, rejecting lines and nearly vertical planes.
pub fn fit(points: &[Point]) -> Option<Plane> {
    if points.len() < 3 {
        return None;
    }
    let mut mean = [0.; 3];
    for p in points {
        for k in 0..3 {
            mean[k] += p[k]
        }
    }
    let [x, y, z] = mean.map(|v| v / points.len() as f64);
    let (mut xx, mut xy, mut yy, mut xz, mut yz) = (0., 0., 0., 0., 0.);
    for [u, v, w] in points {
        let (a, b, c) = (u - x, v - y, w - z);
        xx += a * a;
        xy += a * b;
        yy += b * b;
        xz += a * c;
        yz += b * c;
    }
    let det = xx * yy - xy * xy;
    if det <= 1e-9 * (xx + yy).powi(2) {
        return None;
    }
    let a = (xz * yy - yz * xy) / det;
    let b = (yz * xx - xz * xy) / det;
    let p = Plane(a, b, z - a * x - b * y);
    p.plausible().then_some(p)
}

use rstar::{RTree, primitives::GeomWithData};
use std::collections::BTreeMap;

pub type Index = RTree<GeomWithData<[f64; 2], usize>>;

pub fn index(points: &[Point]) -> Index {
    RTree::bulk_load(
        points
            .iter()
            .enumerate()
            .map(|(i, p)| GeomWithData::new([p[0], p[1]], i))
            .collect(),
    )
}

pub fn flat(points: &[Point]) -> Plane {
    Plane(0., 0., quantile(points.iter().map(|p| p[2]).collect(), 0.5))
}

pub fn closest(planes: &[Plane], p: Point) -> (usize, f64) {
    planes
        .iter()
        .enumerate()
        .map(|(i, q)| (i, q.residual(p)))
        .min_by(|a, b| a.1.total_cmp(&b.1))
        .unwrap()
}

// Grow a horizontal or sloping patch from a locally smooth neighbourhood.
// Reject a long narrow strip if the candidate is only supported along a line.
pub fn detect(points: &[Point], tree: &Index, spacing: f64) -> Vec<Plane> {
    let tol = (0.065 + 0.12 * spacing).clamp(0.08, 0.18);
    let mut seeds = Vec::new();
    for &[x, y, _] in points.iter().step_by(points.len().div_ceil(650)) {
        let local: Vec<_> = tree
            .nearest_neighbor_iter(&[x, y])
            .take(18)
            .map(|p| points[p.data])
            .collect();
        for n in [18, 10] {
            let group = &local[..local.len().min(n)];
            if let Some(model) = fit(group)
                && group.iter().filter(|&&p| model.residual(p) < tol).count() * 5 >= group.len() * 4
            {
                seeds.push(model);
                break;
            }
        }
    }
    let mut remaining = points.to_vec();
    let mut planes = vec![];
    let min_count = (points.len() / 600).clamp(10, 24);
    while !seeds.is_empty() && remaining.len() >= min_count && planes.len() < 32 {
        let mut best = 0;
        let mut cost = 0.;
        for (i, p) in seeds.iter().enumerate() {
            let support = remaining
                .iter()
                .map(|&v| (1. - (p.residual(v) / tol).powi(2)).max(0.))
                .sum::<f64>();
            if support > cost {
                cost = support;
                best = i
            }
        }
        if cost < min_count as f64 * 0.65 {
            break;
        }
        let mut plane = seeds.swap_remove(best);
        for _ in 0..4 {
            let inliers: Vec<_> = remaining
                .iter()
                .copied()
                .filter(|&p| plane.residual(p) < tol)
                .collect();
            if let Some(p) = fit(&inliers) {
                plane = p
            }
        }
        let inliers: Vec<_> = remaining
            .iter()
            .copied()
            .filter(|&p| plane.residual(p) < tol)
            .collect();
        if inliers.len() < min_count {
            continue;
        }
        if plane.0.hypot(plane.1) < 0.012 {
            plane = flat(&inliers);
        }
        planes.push(plane);
        remaining.retain(|&p| plane.residual(p) > tol);
        seeds.retain(|p| {
            (p.0 - plane.0).hypot(p.1 - plane.1) > 0.025 || (p.2 - plane.2).abs() > tol
        });
    }
    if planes.is_empty() {
        planes.push(flat(points))
    }
    planes
}

impl Plane {
    fn normalized(self) -> Self {
        let d = self.0.hypot(self.1);
        Self(self.0 / d, self.1 / d, self.2 / d)
    }
    fn similar(self, other: Self) -> bool {
        let dot = self.0 * other.0 + self.1 * other.1;
        dot.abs() > 0.998 && (self.2 - dot.signum() * other.2).abs() < 0.22
    }
}

// Midpoints of neighbours assigned to distinct planes vote for break lines.
// A ridge is constrained by the fitted planes. A step is inferred from its
// horizontal position, with a preference for the dominant building axes.
pub fn lines(
    points: &[Point],
    tree: &Index,
    planes: &[Plane],
    heading: f64,
    spacing: f64,
    footprint: &geo::Polygon,
) -> Vec<Plane> {
    let ids: Vec<_> = points.iter().map(|&p| closest(planes, p)).collect();
    let mut borders = BTreeMap::new();
    let mut jumps = Vec::new();
    let radius = (spacing * 3.2).clamp(0.50, 1.5);
    for (i, &[x, y, _]) in points.iter().enumerate() {
        let (u, d) = ids[i];
        if d > 0.17 {
            continue;
        }
        for q in tree.nearest_neighbor_iter(&[x, y]).skip(1).take(12) {
            let j = q.data;
            let (v, e) = ids[j];
            if j <= i || e > 0.17 || u == v {
                continue;
            }
            let [a, b, _] = points[j];
            if (a - x).hypot(b - y) > radius {
                continue;
            }
            if (points[j][2] - points[i][2]).abs() > 0.55 + (x - a).hypot(y - b) * 0.75 {
                jumps.push([(x + a) * 0.5, (y + b) * 0.5]);
            }
            let samples: &mut Vec<[f64; 2]> = borders.entry((u.min(v), u.max(v))).or_default();
            samples.push([(x + a) * 0.5, (y + b) * 0.5]);
        }
    }
    let mut ranked = vec![];
    // Extend walls through concave corners to support the continuation
    // of wings. Use only internal cuts and suppress near duplicates.
    for e in footprint.exterior().lines() {
        let length = e.dx().hypot(e.dy());
        if length < 0.7 {
            continue;
        }
        let (a, b) = (-e.dy() / length, e.dx() / length);
        let l = Plane(a, b, -a * e.start.x - b * e.start.y);
        let mut range = (0.0_f64, 0.0_f64);
        for p in footprint.exterior().coords() {
            let v = l.z(p.x, p.y);
            range = (range.0.min(v), range.1.max(v));
        }
        if range.0 < -0.3 && range.1 > 0.3 {
            ranked.push((17. + length * 2., l));
        }
    }
    for k in 0..2 {
        let (b, a) = (heading + std::f64::consts::FRAC_PI_2 * k as f64).sin_cos();
        let mut votes: Vec<_> = jumps.iter().map(|[x, y]| a * x + b * y).collect();
        votes.sort_unstable_by(f64::total_cmp);
        for _ in 0..12 {
            let mut start = 0;
            let mut best = 0;
            let mut offset = 0.;
            for (end, &d) in votes.iter().enumerate() {
                while d - votes[start] > 0.31 {
                    start += 1
                }
                let n = end - start + 1;
                if n > best {
                    best = n;
                    offset = votes[start + n / 2];
                }
            }
            if best < 12 {
                break;
            }
            ranked.push((best as f64 * 1.6, Plane(a, b, -offset)));
            votes.retain(|d| (d - offset).abs() > 0.38);
        }
    }
    for ((i, j), mut xy) in borders {
        if xy.len() < 5 {
            continue;
        }
        let delta = planes[i].difference(planes[j]);
        if delta.0.hypot(delta.1) > 0.09 {
            let ridge = delta.normalized();
            let support = xy
                .iter()
                .filter(|&&[x, y]| ridge.z(x, y).abs() < (spacing * 0.9).max(0.45))
                .count();
            if support >= 5 {
                ranked.push((support as f64 * 1.6, ridge));
                xy.retain(|&[x, y]| ridge.z(x, y).abs() > (spacing * 0.9).max(0.45));
            }
        }
        for _ in 0..4 {
            if xy.len() < 5 {
                break;
            }
            let mut best = 0.;
            let mut line = None;
            for k in 0..36 {
                let (b, a) = (heading + std::f64::consts::PI * k as f64 / 36.).sin_cos();
                let mut coords: Vec<_> = xy.iter().map(|[x, y]| a * x + b * y).collect();
                coords.sort_unstable_by(f64::total_cmp);
                let mut start = 0;
                for stop in 0..coords.len() {
                    while coords[stop] - coords[start] > 0.38 {
                        start += 1;
                    }
                    let n = stop - start + 1;
                    let score = n as f64 * if k % 18 == 0 { 1.85 } else { 1. };
                    if n >= 5 && score > best {
                        best = score;
                        line = Some(Plane(a, b, -coords[start + n / 2]));
                    }
                }
            }
            let Some(l) = line else { break };
            if best > 12. {
                ranked.push((best, l));
            }
            xy.retain(|&[x, y]| l.z(x, y).abs() > 0.36);
        }
    }
    ranked.sort_by(|a, b| b.0.total_cmp(&a.0));
    let mut result = vec![];
    for (_, line) in ranked {
        if result.iter().all(|&l| !line.similar(l)) {
            result.push(line)
        }
        if result.len() >= 36 {
            break;
        }
    }
    result
}
