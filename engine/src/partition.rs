//! Partition a footprint with supported roof lines and jointly label the cells.
use crate::{
    label,
    roof::{self, Plane, Point},
    solid,
};
use geo::{
    Area, BooleanOps, BoundingRect, Coord, Intersects, Polygon,
    orient::{Direction, Orient},
};
use std::collections::BTreeMap;

pub type XY = [i64; 2];
pub fn grid(Coord { x, y }: Coord) -> XY {
    [(x * 1000.).round() as i64, (y * 1000.).round() as i64]
}
pub fn pos([x, y]: XY) -> [f64; 2] {
    [x as f64 / 1000., y as f64 / 1000.]
}
pub fn height(p: Plane, v: XY) -> f64 {
    let [x, y] = pos(v);
    p.z(x, y)
}

pub struct Layout {
    pub holes: usize,
    pub cells: Vec<Polygon>,
    pub planes: Vec<Plane>,
    pub labels: Vec<usize>,
    pub samples: Vec<Vec<Point>>,
    neighbours: Vec<Border>,
}

fn subdivide(poly: &Polygon, lines: &[Plane]) -> Vec<Polygon> {
    let mut cells = vec![poly.clone()];
    for &l in lines {
        let mut next = vec![];
        for cell in cells {
            let mut min = f64::INFINITY;
            let mut max = f64::NEG_INFINITY;
            for c in cell.exterior().coords() {
                let d = l.z(c.x, c.y);
                min = min.min(d);
                max = max.max(d);
            }
            if min >= -1e-6 || max <= 1e-6 {
                next.push(cell);
                continue;
            }
            let a = solid::clip(&cell, l);
            let b = solid::clip(&cell, Plane(-l.0, -l.1, -l.2));
            if let (Some(a), Some(b)) = (a, b) {
                next.extend(a);
                next.extend(b);
            } else {
                next.push(cell)
            }
        }
        cells = next;
        if cells.len() > 500 {
            break;
        }
    }
    cells
        .into_iter()
        .map(|p| p.orient(Direction::Default))
        .collect()
}

struct Border {
    i: usize,
    j: usize,
    a: XY,
    b: XY,
    length: f64,
}

fn adjacency(cells: &[Polygon]) -> Vec<Border> {
    let mut sides = BTreeMap::new();
    let mut edges = vec![];
    for (i, poly) in cells.iter().enumerate() {
        for edge in poly.rings().flat_map(|r| r.lines()) {
            let (a, b) = (grid(edge.start), grid(edge.end));
            if a == b {
                continue;
            }
            if let Some(j) = sides.remove(&(b, a)) {
                if i != j {
                    edges.push(Border {
                        i,
                        j,
                        a,
                        b,
                        length: edge.dx().hypot(edge.dy()),
                    })
                }
            } else {
                sides.insert((a, b), i);
            }
        }
    }
    edges
}

pub fn reconstruct(
    poly: &Polygon,
    pts: &[Point],
    ground: f64,
    heading: f64,
) -> Option<(Layout, solid::Shell)> {
    let area = poly.unsigned_area();
    let spacing = (area / pts.len() as f64).sqrt();
    let tree = roof::index(pts);
    let planes = roof::detect(pts, &tree, spacing);
    let mut best = None;
    let mut best_cost = f64::INFINITY;
    // A wing may follow a different axis from the overall footprint.
    // Test the dominant plane and the longest wall on difficult buildings.
    let mut directions = vec![heading];
    if let Some(p) = planes.iter().find(|p| p.0.hypot(p.1) > 0.1) {
        directions.push(p.1.atan2(p.0));
    }
    if let Some(e) = poly
        .exterior()
        .lines()
        .max_by(|a, b| a.dx().hypot(a.dy()).total_cmp(&b.dx().hypot(b.dy())))
    {
        directions.push(e.dy().atan2(e.dx()));
    }
    let mut used = Vec::<f64>::new();
    for axis in directions {
        if used.iter().any(|a| ((axis - a) * 2.).sin().abs() < 0.015) {
            continue;
        }
        used.push(axis);
        let lines = roof::lines(pts, &tree, &planes, axis, spacing, poly);
        let mut count = lines.len();
        loop {
            let cells = subdivide(poly, &lines[..count]);
            let layout = assign(
                cells,
                pts,
                ground,
                spacing,
                planes.clone(),
                poly.interiors().len(),
            );
            if let Some(detail) =
                solid::Shell::build(&layout, &layout.labels, &layout.planes, ground)
            {
                let cost = layout.cost(spacing, detail.roof_size());
                if cost < best_cost {
                    best_cost = cost;
                    best = Some((layout, detail));
                }
                break;
            }
            if count == 0 {
                break;
            }
            count = count * 4 / 5;
        }
        if best_cost < 0.08 * pts.len() as f64 || planes.len() == 1 {
            break;
        }
    }
    best
}

fn assign(
    cells: Vec<Polygon>,
    pts: &[Point],
    ground: f64,
    spacing: f64,
    planes: Vec<Plane>,
    holes: usize,
) -> Layout {
    let mut samples = vec![Vec::new(); cells.len()];
    let bounds: Vec<_> = cells.iter().map(|c| c.bounding_rect().unwrap()).collect();
    for &[x, y, z] in pts {
        let pt = geo::Point::new(x, y);
        if let Some(i) = bounds
            .iter()
            .enumerate()
            .position(|(i, b)| b.intersects(&pt) && cells[i].intersects(&pt))
        {
            samples[i].push([x, y, z]);
        }
    }
    let costs: Vec<Vec<f64>> = cells
        .iter()
        .zip(&samples)
        .map(|(cell, group)| {
            planes
                .iter()
                .map(|&p| {
                    if cell
                        .exterior()
                        .coords()
                        .any(|c| p.z(c.x, c.y) < ground + 0.15)
                    {
                        return 1e6;
                    }
                    group.iter().map(|&v| p.residual(v).min(2.5)).sum()
                })
                .collect()
        })
        .collect();
    let neighbours = adjacency(&cells);
    let weight = 0.105 / spacing.clamp(0.10, 0.65).powi(2);
    let weighted: Vec<_> = neighbours
        .iter()
        .map(|&Border { i, j, a, b, length }| {
            // Prefer shared ridges to artificial steps between nearly
            // intersecting planes. Require local evidence on both sides.
            let ridge = planes.iter().enumerate().any(|(l, &p)| {
                if costs[i][l].min(costs[j][l])
                    > 0.22 * samples[i].len().max(samples[j].len()) as f64
                {
                    return false;
                }
                planes[..l].iter().any(|&q| {
                    let d = p.difference(q);
                    height(d, a).abs() < 0.002 && height(d, b).abs() < 0.002
                })
            });
            (i, j, length * weight * if ridge { 0.4 } else { 1. })
        })
        .collect();
    let mut labels = label::optimize(&costs, &weighted);
    merge_islands(&cells, &samples, &costs, &neighbours, &mut labels, weight);
    Layout {
        holes,
        cells,
        planes,
        labels,
        samples,
        neighbours,
    }
}

impl Layout {
    fn cost(&self, spacing: f64, complexity: usize) -> f64 {
        let error = self
            .samples
            .iter()
            .zip(&self.labels)
            .map(|(points, &l)| {
                points
                    .iter()
                    .map(|&v| self.planes[l].residual(v).min(4.))
                    .sum::<f64>()
            })
            .sum::<f64>();
        let breaks = self
            .neighbours
            .iter()
            .filter(|e| self.labels[e.i] != self.labels[e.j])
            .map(|e| e.length)
            .sum::<f64>();
        error + (0.055 * breaks + 0.013 * complexity as f64) / spacing.clamp(0.10, 0.65).powi(2)
    }
    pub fn flat(poly: &Polygon, z: f64) -> Self {
        Self {
            holes: poly.interiors().len(),
            cells: vec![poly.orient(Direction::Default)],
            planes: vec![Plane(0., 0., z)],
            labels: vec![0],
            samples: vec![vec![]],
            neighbours: vec![],
        }
    }

    // Merge adjoining patches of similar elevation for LoD1.3, retaining
    // supported steps and replacing each connected group by a level roof.
    pub fn blocks(&self, default: f64) -> (Vec<usize>, Vec<Plane>) {
        let mut groups: Vec<_> = (0..self.cells.len()).collect();
        // Keep connected slopes together. A single short edge near the
        // intersection of two otherwise separate roofs is insufficient.
        for &Border { i, j, a, b, .. } in &self.neighbours {
            let jump = self.planes[self.labels[i]].difference(self.planes[self.labels[j]]);
            if groups[i] != groups[j] && height(jump, a).abs().max(height(jump, b).abs()) < 0.005 {
                join(&mut groups, i, j);
            }
        }
        let mut samples = vec![vec![]; groups.len()];
        for (i, &g) in groups.iter().enumerate() {
            let plane = self.planes[self.labels[i]];
            samples[g].extend(self.samples[i].iter().map(|&[x, y, _]| plane.z(x, y)));
        }
        let level = |v: &Vec<f64>| {
            Plane(
                0.,
                0.,
                if v.is_empty() {
                    default
                } else {
                    roof::quantile(v.clone(), 0.7)
                },
            )
        };
        let mut planes: Vec<_> = samples.iter().map(level).collect();
        // Recompute the representative height after every merge. This
        // prevents chains of small jumps from swallowing a tall wing.
        while let Some((i, j, _)) = self
            .neighbours
            .iter()
            .filter_map(|edge| {
                let (a, b) = (groups[edge.i], groups[edge.j]);
                let delta = (planes[a].2 - planes[b].2).abs();
                (a != b && delta < 2.).then_some((edge.i, edge.j, delta))
            })
            .min_by(|a, b| a.2.total_cmp(&b.2))
        {
            let (a, b) = (groups[i], groups[j]);
            let other = std::mem::take(&mut samples[b]);
            samples[a].extend(other);
            planes[a] = level(&samples[a]);
            join(&mut groups, i, j);
        }
        (groups, planes)
    }
}

fn join(groups: &mut [usize], i: usize, j: usize) {
    let (a, b) = (groups[i], groups[j]);
    for g in groups {
        if *g == b {
            *g = a;
        }
    }
}

// Absorb unsupported islands into a contiguous neighbour. Recompute the
// components after each merge so no real gap or detached wing is bridged.
fn merge_islands(
    cells: &[Polygon],
    samples: &[Vec<Point>],
    costs: &[Vec<f64>],
    edges: &[Border],
    labels: &mut [usize],
    weight: f64,
) {
    let mut links = vec![vec![]; cells.len()];
    for &Border {
        i, j, length: len, ..
    } in edges
    {
        links[i].push((j, len));
        links[j].push((i, len));
    }
    loop {
        let mut visited = vec![false; cells.len()];
        let mut smallest = f64::INFINITY;
        let mut merge = None;
        for start in 0..cells.len() {
            if visited[start] {
                continue;
            }
            let current = labels[start];
            let mut queue = vec![start];
            let mut region = vec![];
            let mut border = BTreeMap::<usize, f64>::new();
            let mut area = 0.;
            let mut n = 0;
            while let Some(i) = queue.pop() {
                if visited[i] {
                    continue;
                }
                visited[i] = true;
                area += cells[i].unsigned_area();
                n += samples[i].len();
                region.push(i);
                for &(j, len) in &links[i] {
                    if labels[j] == current {
                        queue.push(j)
                    } else {
                        *border.entry(labels[j]).or_default() += len;
                    }
                }
            }
            if (area >= 1.8 && n >= 10) || border.is_empty() || area >= smallest {
                continue;
            }
            let best = border
                .into_iter()
                .map(|(l, len)| {
                    let cost = region.iter().map(|&i| costs[i][l]).sum::<f64>() - weight * len;
                    (l, cost)
                })
                .min_by(|a, b| a.1.total_cmp(&b.1))
                .unwrap();
            if best.1 < 1e5 {
                smallest = area;
                merge = Some((region, best.0));
            }
        }
        let Some((region, l)) = merge else { break };
        for i in region {
            labels[i] = l
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use geo::Rect;
    use std::collections::BTreeSet;

    fn model(z: impl Fn(f64, f64) -> f64) -> (Layout, solid::Shell) {
        let footprint = Rect::new((0., 0.), (12., 10.)).to_polygon();
        let mut points = vec![];
        for i in 0..48 {
            for j in 0..40 {
                let x = (i as f64 + 0.5) / 4.;
                let y = (j as f64 + 0.5) / 4.;
                points.push([x, y, z(x, y)]);
            }
        }
        points.push([2., 2., 32.]);
        reconstruct(&footprint, &points, 0., 0.).unwrap()
    }

    #[test]
    fn gable_has_one_shared_ridge_and_no_outlier_spike() {
        let (layout, shell) = model(|x, _| 10. - (x - 6.).abs() * 0.5);
        assert_eq!(shell.roof_size(), 8);
        let (groups, _) = layout.blocks(9.);
        assert_eq!(groups.into_iter().collect::<BTreeSet<_>>().len(), 1);
    }

    #[test]
    fn stepped_roof_preserves_both_levels() {
        let (layout, shell) = model(|x, _| if x < 6. { 6. } else { 10. });
        assert_eq!(shell.roof_size(), 8);
        let (groups, planes) = layout.blocks(10.);
        let heights: BTreeSet<_> = groups.iter().map(|&g| planes[g].2 as i32).collect();
        assert_eq!(heights, BTreeSet::from([6, 10]));
        assert!(solid::Shell::build(&layout, &groups, &planes, 0.).is_some());
    }

    #[test]
    fn hips_meet_without_slivers() {
        let (_, shell) = model(|x, y| 6. + x.min(12. - x).min(y).min(10. - y) * 0.5);
        // Two triangles and two trapezoids.
        assert_eq!(shell.roof_size(), 14);
    }
}
