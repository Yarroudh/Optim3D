//! Alpha expansion for a Potts energy on roof cells. Each binary cut can
//! change a connected group of cells together, including cells with no data.
use std::collections::VecDeque;

struct Arc {
    to: usize,
    rev: usize,
    cap: f64,
}
struct Network(Vec<Vec<Arc>>);
const EPS: f64 = 1e-9;
impl Network {
    fn edge(&mut self, a: usize, b: usize, cap: f64, reverse: f64) {
        let (i, j) = (self.0[a].len(), self.0[b].len());
        self.0[a].push(Arc { to: b, rev: j, cap });
        self.0[b].push(Arc {
            to: a,
            rev: i,
            cap: reverse,
        });
    }
    fn augment(
        &mut self,
        u: usize,
        sink: usize,
        limit: f64,
        level: &[usize],
        next: &mut [usize],
    ) -> f64 {
        if u == sink {
            return limit;
        }
        while next[u] < self.0[u].len() {
            let i = next[u];
            let Arc { to, rev, cap } = self.0[u][i];
            if cap > EPS && level[to] == level[u] + 1 {
                let sent = self.augment(to, sink, limit.min(cap), level, next);
                if sent > EPS {
                    self.0[u][i].cap -= sent;
                    self.0[to][rev].cap += sent;
                    return sent;
                }
            }
            next[u] += 1;
        }
        0.
    }
    fn cut(&mut self, source: usize, sink: usize) -> Vec<usize> {
        loop {
            let mut queue = VecDeque::from([source]);
            let mut level = vec![usize::MAX; self.0.len()];
            level[source] = 0;
            while let Some(u) = queue.pop_front() {
                for e in &self.0[u] {
                    if e.cap > EPS && level[e.to] == usize::MAX {
                        level[e.to] = level[u] + 1;
                        queue.push_back(e.to);
                    }
                }
            }
            if level[sink] == usize::MAX {
                return level;
            }
            let mut next = vec![0; self.0.len()];
            while self.augment(source, sink, f64::INFINITY, &level, &mut next) > EPS {}
        }
    }
}

pub fn optimize(costs: &[Vec<f64>], edges: &[(usize, usize, f64)]) -> Vec<usize> {
    let n = costs.len();
    let mut labels = vec![0; n];
    for _ in 0..5 {
        let mut changed = false;
        for alpha in 0..costs[0].len() {
            let mut graph = Network((0..n + 2).map(|_| vec![]).collect());
            let mut delta: Vec<_> = costs
                .iter()
                .zip(&labels)
                .map(|(c, &p)| c[alpha] - c[p])
                .collect();
            for &(i, j, w) in edges {
                let (p, q) = (labels[i], labels[j]);
                if p == q {
                    if p != alpha {
                        graph.edge(i, j, w, w)
                    }
                } else if p == alpha {
                    delta[j] -= w
                } else if q == alpha {
                    delta[i] -= w
                } else {
                    // Different labels cost w unless both cells switch.
                    delta[i] -= w / 2.;
                    delta[j] -= w / 2.;
                    graph.edge(i, j, w / 2., w / 2.);
                }
            }
            for (i, d) in delta.into_iter().enumerate() {
                if d < 0. {
                    graph.edge(n, i, -d, 0.)
                } else {
                    graph.edge(i, n + 1, d, 0.)
                }
            }
            let level = graph.cut(n, n + 1);
            for (i, l) in labels.iter_mut().enumerate() {
                if level[i] != usize::MAX && *l != alpha {
                    *l = alpha;
                    changed = true
                }
            }
        }
        if !changed {
            break;
        }
    }
    labels
}

#[cfg(test)]
mod tests {
    #[test]
    fn bridge_unobserved_cell() {
        let c = [vec![3., 0.], vec![0., 0.], vec![3., 0.], vec![0., 4.]];
        assert_eq!(
            super::optimize(&c, &[(0, 1, 1.), (1, 2, 1.), (2, 3, 1.)]),
            [1, 1, 1, 0]
        );
    }
}
