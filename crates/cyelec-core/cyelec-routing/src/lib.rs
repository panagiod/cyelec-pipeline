//! Pure-Rust CSR Dijkstra router, radial/ring Kirchhoff network solver, and exact 3-phase BnB balancer.
//!
//! All numeric rounding uses IEEE-754 banker's rounding (`f64::round_ties_even`) for exact Python 3 parity.

use std::cmp::Ordering;
use std::collections::{BinaryHeap, HashMap};

const PERMS_3: [[usize; 3]; 6] = [
    [0, 1, 2],
    [0, 2, 1],
    [1, 0, 2],
    [1, 2, 0],
    [2, 0, 1],
    [2, 1, 0],
];

#[inline]
fn round_ndp(val: f64, factor: f64) -> f64 {
    let r = (val * factor).round_ties_even() / factor;
    if r == 0.0 {
        0.0
    } else {
        r
    }
}

#[inline]
fn round_i64(val: f64) -> i64 {
    val.round_ties_even() as i64
}

// ============================================================================
// 1. Exact Pruned 3-Phase Load Balancer (Branch-and-Bound, n <= 16)
// ============================================================================

fn lpt_deterministic_fallback(
    currents_a: &[f64],
    fixed_phases: &[i8],
    base_current_a: f64,
) -> (Vec<usize>, f64) {
    let n = currents_a.len();
    let mut chosen = vec![0usize; n];
    let mut totals = [base_current_a; 3];
    let mut free_indices: Vec<usize> = Vec::with_capacity(n);

    for i in 0..n {
        let fp = fixed_phases.get(i).copied().unwrap_or(-1);
        if (0..=2).contains(&fp) {
            let p = fp as usize;
            chosen[i] = p;
            totals[p] += currents_a[i];
        } else {
            free_indices.push(i);
        }
    }

    free_indices.sort_by(|&a, &b| {
        currents_a[b]
            .total_cmp(&currents_a[a])
            .then_with(|| a.cmp(&b))
    });

    for &i in &free_indices {
        let mut best_p = 0usize;
        for p in 1..3 {
            if totals[p] < totals[best_p] {
                best_p = p;
            }
        }
        chosen[i] = best_p;
        totals[best_p] += currents_a[i];
    }

    // Deterministic 1-move and 2-swap local search matching balancer.py
    let mut improved = true;
    while improved {
        improved = false;
        let mut cur_spread = totals[0].max(totals[1]).max(totals[2])
            - totals[0].min(totals[1]).min(totals[2]);

        'one_move: for &i in &free_indices {
            let cur_p = chosen[i];
            let cur_i = currents_a[i];
            for cand_p in 0..3 {
                if cand_p == cur_p {
                    continue;
                }
                totals[cur_p] -= cur_i;
                totals[cand_p] += cur_i;
                let new_spread = totals[0].max(totals[1]).max(totals[2])
                    - totals[0].min(totals[1]).min(totals[2]);
                if new_spread < cur_spread - 1e-9 {
                    chosen[i] = cand_p;
                    cur_spread = new_spread;
                    improved = true;
                    break 'one_move;
                }
                totals[cand_p] -= cur_i;
                totals[cur_p] += cur_i;
            }
        }
        if improved {
            continue;
        }

        let m = free_indices.len();
        'two_swap: for a_idx in 0..m {
            let i = free_indices[a_idx];
            let pi = chosen[i];
            let ci = currents_a[i];
            for &j in &free_indices[(a_idx + 1)..m] {
                let pj = chosen[j];
                if pi == pj {
                    continue;
                }
                let cj = currents_a[j];
                totals[pi] += cj - ci;
                totals[pj] += ci - cj;
                let new_spread = totals[0].max(totals[1]).max(totals[2])
                    - totals[0].min(totals[1]).min(totals[2]);
                if new_spread < cur_spread - 1e-9 {
                    chosen[i] = pj;
                    chosen[j] = pi;
                    improved = true;
                    break 'two_swap;
                }
                totals[pi] += ci - cj;
                totals[pj] += cj - ci;
            }
        }
    }

    let spread = totals[0].max(totals[1]).max(totals[2])
        - totals[0].min(totals[1]).min(totals[2]);
    (chosen, spread)
}

fn canonicalize_phase_labels(
    chosen: &[usize],
    weights: &[f64],
    has_fixed: bool,
    eq_groups: &[Vec<usize>],
    tol: f64,
) -> Vec<usize> {
    if has_fixed {
        let mut out = chosen.to_vec();
        for idxs in eq_groups {
            let mut ps: Vec<usize> = idxs.iter().map(|&i| out[i]).collect();
            ps.sort_unstable_by(|a, b| b.cmp(a));
            for (&idx, p) in idxs.iter().zip(ps) {
                out[idx] = p;
            }
        }
        return out;
    }

    let mut totals = [0.0_f64; 3];
    for (i, &p) in chosen.iter().enumerate() {
        totals[p] += weights[i];
    }

    let mut best_tie: u64 = u64::MAX;
    let mut best_mapped: Option<Vec<usize>> = None;

    if eq_groups.is_empty() {
        let mut weight_idx = [0u64; 3];
        for (i, &p) in chosen.iter().enumerate() {
            weight_idx[p] += (i + 1) as u64;
        }
        for perm in &PERMS_3 {
            let nt0 = totals[perm[0]];
            let nt1 = totals[perm[1]];
            let nt2 = totals[perm[2]];
            if nt0 + tol < nt1 || nt1 + tol < nt2 {
                continue;
            }
            let tie = weight_idx[perm[0]] + 2 * weight_idx[perm[1]] + 3 * weight_idx[perm[2]];
            if tie > best_tie {
                continue;
            }
            let mut inv = [0usize; 3];
            inv[perm[0]] = 0;
            inv[perm[1]] = 1;
            inv[perm[2]] = 2;
            let mapped: Vec<usize> = chosen.iter().map(|&p| inv[p]).collect();
            let better = match &best_mapped {
                None => true,
                Some(bm) => tie < best_tie || mapped < *bm,
            };
            if better {
                best_tie = tie;
                best_mapped = Some(mapped);
            }
        }
    } else {
        for perm in &PERMS_3 {
            let nt0 = totals[perm[0]];
            let nt1 = totals[perm[1]];
            let nt2 = totals[perm[2]];
            if nt0 + tol < nt1 || nt1 + tol < nt2 {
                continue;
            }
            let mut inv = [0usize; 3];
            inv[perm[0]] = 0;
            inv[perm[1]] = 1;
            inv[perm[2]] = 2;
            let mut mapped: Vec<usize> = chosen.iter().map(|&p| inv[p]).collect();
            for idxs in eq_groups {
                let mut ps: Vec<usize> = idxs.iter().map(|&i| mapped[i]).collect();
                ps.sort_unstable_by(|a, b| b.cmp(a));
                for (&idx, p) in idxs.iter().zip(ps) {
                    mapped[idx] = p;
                }
            }
            let tie: u64 = mapped
                .iter()
                .enumerate()
                .map(|(i, &p)| ((i + 1) * (p + 1)) as u64)
                .sum();
            let better = match &best_mapped {
                None => true,
                Some(bm) => tie < best_tie || (tie == best_tie && mapped < *bm),
            };
            if better {
                best_tie = tie;
                best_mapped = Some(mapped);
            }
        }
    }

    best_mapped.unwrap_or_else(|| chosen.to_vec())
}

#[inline]
fn relative_spread(chosen: &[usize], weights: &[f64]) -> f64 {
    let mut t0 = 0.0_f64;
    let mut t1 = 0.0_f64;
    let mut t2 = 0.0_f64;
    for (i, &p) in chosen.iter().enumerate() {
        match p {
            0 => t0 += weights[i],
            1 => t1 += weights[i],
            _ => t2 += weights[i],
        }
    }
    let mx = t0.max(t1).max(t2);
    let mn = t0.min(t1).min(t2);
    mx - mn
}

#[allow(clippy::too_many_arguments)]
#[inline]
fn cardinality_bound_feasible(
    depth: usize,
    m: usize,
    pref: &[f64],
    rem: &[f64],
    avg_t: f64,
    t0: f64,
    t1: f64,
    t2: f64,
    limit_safe: f64,
) -> bool {
    let k = m - depth;
    let pd = pref[depth];
    let two_third = (2.0 / 3.0) * limit_safe;
    let hi_cap = avg_t + two_third;
    let lo_floor = avg_t - two_third;

    let count_range = |ti: f64| -> (usize, usize) {
        let mut c_lo = 0usize;
        while c_lo <= k && ti + (pref[depth + c_lo] - pd) < lo_floor {
            c_lo += 1;
        }
        let mut c_hi = k;
        while c_hi >= c_lo && ti + rem[m - c_hi] > hi_cap {
            if c_hi == 0 {
                return (1, 0);
            }
            c_hi -= 1;
        }
        (c_lo, c_hi)
    };

    let (c0_lo, c0_hi) = count_range(t0);
    if c0_lo > c0_hi {
        return false;
    }
    let (c1_lo, c1_hi) = count_range(t1);
    if c1_lo > c1_hi {
        return false;
    }
    let (c2_lo, c2_hi) = count_range(t2);
    if c2_lo > c2_hi {
        return false;
    }
    if c0_lo + c1_lo + c2_lo > k || c0_hi + c1_hi + c2_hi < k {
        return false;
    }

    for c0 in c0_lo..=c0_hi {
        let l0 = t0 + rem[m - c0];
        let h0 = t0 + (pref[depth + c0] - pd);
        let rem0 = k - c0;
        let lo1 = c1_lo.max(rem0.saturating_sub(c2_hi));
        let hi1 = c1_hi.min(rem0.saturating_sub(c2_lo));
        if lo1 > hi1 {
            continue;
        }
        for c1 in lo1..=hi1 {
            if c1 > rem0 {
                break;
            }
            let c2 = rem0 - c1;
            if c2 < c2_lo || c2 > c2_hi {
                continue;
            }
            let l1 = t1 + rem[m - c1];
            let h1 = t1 + (pref[depth + c1] - pd);
            let l2 = t2 + rem[m - c2];
            let h2 = t2 + (pref[depth + c2] - pd);
            let mx_lo = l0.max(l1).max(l2);
            let mn_hi = h0.min(h1).min(h2);
            if mx_lo - mn_hi <= limit_safe {
                return true;
            }
        }
    }
    false
}

struct BnbCtx<'a> {
    weights: &'a [f64],
    has_fixed: bool,
    eq_groups: &'a [Vec<usize>],
    free_idx: &'a [usize],
    fw: &'a [f64],
    pref: &'a [f64],
    rem: &'a [f64],
    same_prev: &'a [bool],
    tight_tail: &'a [bool],
    half_total: f64,
    avg_t: f64,
    tol: f64,
    slack: f64,
    min_spread: f64,
    frontier: Vec<(f64, u64, Vec<usize>)>,
    cur: Vec<usize>,
}

impl<'a> BnbCtx<'a> {
    fn update_frontier(&mut self, sp_c: f64, ct: u64, cand: Vec<usize>) {
        if sp_c < self.min_spread {
            self.min_spread = sp_c;
            let cutoff = self.min_spread + self.tol;
            self.frontier.retain(|e| e.0 <= cutoff);
        }
        if sp_c <= self.min_spread + self.tol {
            for (es, et, ec) in &self.frontier {
                if *es <= sp_c && (*et < ct || (*et == ct && *ec <= cand)) {
                    return;
                }
            }
            self.frontier.retain(|e| {
                !(sp_c <= e.0 && (ct < e.1 || (ct == e.1 && cand <= e.2)))
            });
            self.frontier.push((sp_c, ct, cand));
        }
    }

    fn dfs(&mut self, d: usize, t0: f64, t1: f64, t2: f64, used_bins: usize, prev_p: usize) {
        let m = self.fw.len();
        let mx = t0.max(t1).max(t2);
        let mn = t0.min(t1).min(t2);
        let hi_lim = self.min_spread + self.tol + self.slack;
        if mx - mn - self.rem[d] > hi_lim || 1.5 * mx - self.half_total > hi_lim {
            return;
        }
        let w = self.fw[d];
        if self.tight_tail[d]
            && hi_lim > 0.25 * w
            && !cardinality_bound_feasible(
                d,
                m,
                self.pref,
                self.rem,
                self.avg_t,
                t0,
                t1,
                t2,
                hi_lim + self.slack,
            )
        {
            return;
        }

        let start_p = if self.same_prev[d] { prev_p } else { 0 };
        let limit_p = if self.has_fixed {
            3
        } else {
            3.min(used_bins + 1)
        };
        let orig_i = self.free_idx[d];

        if d == m - 1 {
            for p in start_p..limit_p {
                let nt0 = if p == 0 { t0 + w } else { t0 };
                let nt1 = if p == 1 { t1 + w } else { t1 };
                let nt2 = if p == 2 { t2 + w } else { t2 };
                let nmx = nt0.max(nt1).max(nt2);
                let nmn = nt0.min(nt1).min(nt2);
                if nmx - nmn > self.min_spread + self.tol + self.slack {
                    continue;
                }
                self.cur[orig_i] = p;
                let cand = canonicalize_phase_labels(
                    &self.cur,
                    self.weights,
                    self.has_fixed,
                    self.eq_groups,
                    self.tol,
                );
                let sp_c = relative_spread(&cand, self.weights);
                if sp_c <= self.min_spread + self.tol {
                    let ct: u64 = cand
                        .iter()
                        .enumerate()
                        .map(|(i, &cp)| ((i + 1) * (cp + 1)) as u64)
                        .sum();
                    self.update_frontier(sp_c, ct, cand);
                }
            }
            return;
        }

        let nd = d + 1;
        for p in start_p..limit_p {
            self.cur[orig_i] = p;
            let nub = if p == used_bins {
                used_bins + 1
            } else {
                used_bins
            };
            match p {
                0 => self.dfs(nd, t0 + w, t1, t2, nub, 0),
                1 => self.dfs(nd, t0, t1 + w, t2, nub, 1),
                _ => self.dfs(nd, t0, t1, t2 + w, nub, 2),
            }
        }
    }
}

/// Exact pruned 3-phase BnB balancer matching `cyelec.solver.balancer._solve_exact_bnb`.
///
/// `fixed_phases`: `-1` for free, `0`/`1`/`2` for fixed L1/L2/L3.
/// Returns `None` if `currents_a.len() > 16` or `currents_a.len() != fixed_phases.len()`.
pub fn solve_exact_3phase_bnb(
    currents_a: &[f64],
    fixed_phases: &[i8],
    base_current_a: f64,
) -> Option<(Vec<usize>, f64)> {
    let n = currents_a.len();
    if n != fixed_phases.len() || n > 16 {
        return None;
    }
    if n == 0 {
        return Some((Vec::new(), 0.0));
    }

    let mut init_t = [0.0_f64; 3];
    let mut has_fixed = false;
    let mut free_idx: Vec<usize> = Vec::with_capacity(n);
    let mut groups_map: HashMap<u64, Vec<usize>> = HashMap::new();
    let mut group_order: Vec<u64> = Vec::new();

    for i in 0..n {
        let fp = fixed_phases[i];
        if (0..=2).contains(&fp) {
            has_fixed = true;
            init_t[fp as usize] += currents_a[i];
        } else {
            free_idx.push(i);
            let bits = currents_a[i].to_bits();
            groups_map
                .entry(bits)
                .or_insert_with(|| {
                    group_order.push(bits);
                    Vec::new()
                })
                .push(i);
        }
    }

    let eq_groups: Vec<Vec<usize>> = group_order
        .into_iter()
        .filter_map(|k| {
            let v = groups_map.remove(&k)?;
            if v.len() > 1 {
                Some(v)
            } else {
                None
            }
        })
        .collect();

    let m = free_idx.len();
    if m == 0 {
        let fixed_out: Vec<usize> = fixed_phases.iter().map(|&p| p.max(0) as usize).collect();
        let spread = init_t[0].max(init_t[1]).max(init_t[2])
            - init_t[0].min(init_t[1]).min(init_t[2]);
        return Some((fixed_out, spread));
    }

    let (lpt_chosen, _) = lpt_deterministic_fallback(currents_a, fixed_phases, base_current_a);

    free_idx.sort_by(|&a, &b| {
        currents_a[b]
            .total_cmp(&currents_a[a])
            .then_with(|| a.cmp(&b))
    });
    let fw: Vec<f64> = free_idx.iter().map(|&i| currents_a[i]).collect();

    let mut pref = vec![0.0_f64; m + 1];
    for d in 0..m {
        pref[d + 1] = pref[d] + fw[d];
    }
    let mut rem = vec![0.0_f64; m + 1];
    for d in (0..m).rev() {
        rem[d] = rem[d + 1] + fw[d];
    }

    let total: f64 = currents_a.iter().sum();
    let half_total = 0.5 * total;
    let avg_t = total / 3.0;
    let tol = (1e-9_f64).max(1e-12 * total);
    let slack = (1e-11_f64).max(1e-12 * total);

    let seed_full =
        canonicalize_phase_labels(&lpt_chosen, currents_a, has_fixed, &eq_groups, tol);
    let min_spread = relative_spread(&seed_full, currents_a);
    let seed_tie: u64 = seed_full
        .iter()
        .enumerate()
        .map(|(i, &p)| ((i + 1) * (p + 1)) as u64)
        .sum();

    let same_prev: Vec<bool> = (0..m).map(|d| d > 0 && fw[d] == fw[d - 1]).collect();
    let tight_tail: Vec<bool> = (0..m)
        .map(|d| {
            (m - d >= 3)
                && (fw[m - 1] > 0.5 * fw[d] || (m - d >= 4 && fw[m - 2] > 0.5 * fw[d]))
        })
        .collect();
    let cur: Vec<usize> = fixed_phases
        .iter()
        .map(|&fp| if (0..=2).contains(&fp) { fp as usize } else { 0 })
        .collect();

    let mut ctx = BnbCtx {
        weights: currents_a,
        has_fixed,
        eq_groups: &eq_groups,
        free_idx: &free_idx,
        fw: &fw,
        pref: &pref,
        rem: &rem,
        same_prev: &same_prev,
        tight_tail: &tight_tail,
        half_total,
        avg_t,
        tol,
        slack,
        min_spread,
        frontier: vec![(min_spread, seed_tie, seed_full)],
        cur,
    };

    ctx.dfs(0, init_t[0], init_t[1], init_t[2], 0, 0);

    let best = ctx
        .frontier
        .into_iter()
        .min_by(|a, b| a.1.cmp(&b.1).then_with(|| a.2.cmp(&b.2)))?;
    Some((best.2, best.0))
}

// ============================================================================
// 2. CSR Dijkstra Shortest-Path Batch Router
// ============================================================================

#[derive(Copy, Clone)]
struct HeapItem {
    dist: f64,
    seq: u64,
    node: usize,
}

impl PartialEq for HeapItem {
    fn eq(&self, other: &Self) -> bool {
        self.dist.to_bits() == other.dist.to_bits() && self.seq == other.seq
    }
}
impl Eq for HeapItem {}
impl PartialOrd for HeapItem {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}
impl Ord for HeapItem {
    fn cmp(&self, other: &Self) -> Ordering {
        // Min-heap order (reversed for BinaryHeap)
        other
            .dist
            .total_cmp(&self.dist)
            .then_with(|| other.seq.cmp(&self.seq))
    }
}

/// Run batch shortest-path queries returning `(found_target, distance, path_nodes, had_tie)`.
///
/// `had_tie` is `true` iff any vertex along the recovered shortest path had an alternative
/// incoming path within `1e-12` (exact geometric rectangle tie).
pub fn route_batch_checked(
    num_nodes: usize,
    indptr: &[usize],
    indices: &[usize],
    weights: &[f64],
    queries: &[(usize, Vec<usize>)],
) -> Vec<(usize, f64, Vec<usize>, bool)> {
    const PATH_TIE_EPS: f64 = 1e-12;
    if num_nodes == 0 || indptr.len() != num_nodes + 1 {
        return queries
            .iter()
            .map(|_| (usize::MAX, f64::INFINITY, Vec::new(), false))
            .collect();
    }

    let mut dist = vec![f64::INFINITY; num_nodes];
    let mut parent = vec![usize::MAX; num_nodes];
    let mut visited_epoch = vec![0u32; num_nodes];
    let mut target_epoch = vec![0u32; num_nodes];
    let mut settled_epoch = vec![0u32; num_nodes];
    let mut tied_epoch = vec![0u32; num_nodes];
    let mut epoch: u32 = 0;

    let mut results = Vec::with_capacity(queries.len());
    let mut heap: BinaryHeap<HeapItem> = BinaryHeap::new();

    for (start, targets) in queries {
        let start = *start;
        if start >= num_nodes || targets.is_empty() {
            results.push((usize::MAX, f64::INFINITY, Vec::new(), false));
            continue;
        }
        epoch = epoch.wrapping_add(1);
        if epoch == 0 {
            visited_epoch.fill(0);
            target_epoch.fill(0);
            settled_epoch.fill(0);
            tied_epoch.fill(0);
            epoch = 1;
        }

        let mut any_valid_target = false;
        for &t in targets {
            if t < num_nodes {
                target_epoch[t] = epoch;
                any_valid_target = true;
            }
        }
        if !any_valid_target {
            results.push((usize::MAX, f64::INFINITY, Vec::new(), false));
            continue;
        }
        if target_epoch[start] == epoch {
            results.push((start, 0.0, vec![start], false));
            continue;
        }

        heap.clear();
        visited_epoch[start] = epoch;
        dist[start] = 0.0;
        parent[start] = usize::MAX;
        let mut seq: u64 = 0;
        heap.push(HeapItem {
            dist: 0.0,
            seq,
            node: start,
        });

        let mut best_dist: Option<f64> = None;
        let mut found: Option<(usize, f64)> = None;
        while let Some(HeapItem {
            dist: d,
            node: u,
            ..
        }) = heap.pop()
        {
            if let Some(bd) = best_dist {
                if d > bd + PATH_TIE_EPS {
                    break;
                }
            }
            if settled_epoch[u] == epoch {
                continue;
            }
            settled_epoch[u] = epoch;
            if target_epoch[u] == epoch {
                if best_dist.is_none() || d < best_dist.unwrap() {
                    best_dist = Some(d);
                }
                found = match found {
                    None => Some((u, d)),
                    Some((prev_u, prev_d)) => {
                        if d < prev_d || (d == prev_d && u < prev_u) {
                            Some((u, d))
                        } else {
                            Some((prev_u, prev_d))
                        }
                    }
                };
                continue;
            }
            let e_start = indptr[u];
            let e_end = indptr[u + 1];
            for e in e_start..e_end {
                let v = indices[e];
                let nd = d + weights[e];
                if visited_epoch[v] != epoch {
                    if let Some(bd) = best_dist {
                        if nd > bd + PATH_TIE_EPS {
                            continue;
                        }
                    }
                    visited_epoch[v] = epoch;
                    dist[v] = nd;
                    parent[v] = u;
                    seq += 1;
                    heap.push(HeapItem {
                        dist: nd,
                        seq,
                        node: v,
                    });
                } else {
                    let old_d = dist[v];
                    if nd < old_d {
                        if old_d - nd <= PATH_TIE_EPS {
                            tied_epoch[v] = epoch;
                        } else {
                            tied_epoch[v] = 0;
                        }
                        if let Some(bd) = best_dist {
                            if nd > bd + PATH_TIE_EPS {
                                continue;
                            }
                        }
                        dist[v] = nd;
                        parent[v] = u;
                        seq += 1;
                        heap.push(HeapItem {
                            dist: nd,
                            seq,
                            node: v,
                        });
                    } else if nd - old_d <= PATH_TIE_EPS && parent[v] != u {
                        tied_epoch[v] = epoch;
                    }
                }
            }
        }

        if let Some((tgt, best_d)) = found {
            let mut path = Vec::new();
            let mut cur = tgt;
            let mut had_tie = false;
            while cur != usize::MAX {
                if tied_epoch[cur] == epoch {
                    had_tie = true;
                }
                path.push(cur);
                if cur == start {
                    break;
                }
                cur = parent[cur];
            }
            path.reverse();
            results.push((tgt, best_d, path, had_tie));
        } else {
            results.push((usize::MAX, f64::INFINITY, Vec::new(), false));
        }
    }

    results
}

/// Run batch shortest-path queries `(start_node, target_nodes)` over an undirected CSR graph.
///
/// For each query, finds the closest reachable node in `target_nodes` and returns
/// `(found_target, distance, path_nodes)` — or `(usize::MAX, f64::INFINITY, Vec::new())` if disjoint.
pub fn route_batch(
    num_nodes: usize,
    indptr: &[usize],
    indices: &[usize],
    weights: &[f64],
    queries: &[(usize, Vec<usize>)],
) -> Vec<(usize, f64, Vec<usize>)> {
    route_batch_checked(num_nodes, indptr, indices, weights, queries)
        .into_iter()
        .map(|(t, d, path, _tie)| (t, d, path))
        .collect()
}

// ============================================================================
// 3. Kirchhoff Ring Final & Distributed Radial Tree Solvers
// ============================================================================

#[inline]
fn dist_m_i64(a: (i64, i64), b: (i64, i64)) -> f64 {
    ((a.0 - b.0) as f64).hypot((a.1 - b.1) as f64) / 1000.0
}

/// Exact O(N) Neumaier-compensated Kirchhoff ring final metrics matching `network_solver.py`.
///
/// Returns `(electrical_path_length_m, distributed_vd_factor, worst_node_index)`.
pub fn compute_ring_kirchhoff(
    db_xy: (f64, f64),
    dev_xys: &[(f64, f64)],
    total_l_raw: f64,
    ib_a: f64,
) -> (f64, f64, Option<usize>) {
    let total_l = total_l_raw.max(4.0);
    let n = dev_xys.len();
    if n == 0 {
        return (round_ndp(total_l / 4.0, 100.0), 1.0, None);
    }

    let db_key = (round_i64(db_xy.0), round_i64(db_xy.1));
    let dev_keys: Vec<(i64, i64)> = dev_xys
        .iter()
        .map(|&(x, y)| (round_i64(x), round_i64(y)))
        .collect();

    let mut remaining: Vec<usize> = (0..n).collect();
    let mut ordered: Vec<usize> = Vec::with_capacity(n);
    let mut cum_raw: Vec<f64> = Vec::with_capacity(n);
    let mut cur_pt = db_key;
    let mut acc = 0.0_f64;

    while !remaining.is_empty() {
        let mut best_pos = 0usize;
        let mut best_d = dist_m_i64(cur_pt, dev_keys[remaining[0]]);
        for pos in 1..remaining.len() {
            let d = dist_m_i64(cur_pt, dev_keys[remaining[pos]]);
            if d < best_d {
                best_d = d;
                best_pos = pos;
            }
        }
        let nxt = remaining.remove(best_pos);
        acc += best_d.max(0.4);
        ordered.push(nxt);
        cum_raw.push(acc);
        cur_pt = dev_keys[nxt];
    }

    let return_leg = dist_m_i64(cur_pt, db_key).max(0.4);
    let raw_loop = acc + return_leg;
    let scale = total_l / raw_loop.max(1e-6);

    let d_pos: Vec<f64> = cum_raw
        .iter()
        .map(|&c| (c * scale).max(total_l * 0.02).min(total_l * 0.98))
        .collect();

    let i_each = ib_a / (n as f64);
    let i_leg_a: f64 = d_pos
        .iter()
        .map(|&d| i_each * ((total_l - d) / total_l))
        .sum();

    let mut max_moment = 0.0_f64;
    let mut max_zs_eff = 0.0_f64;
    let mut worst_node_idx = ordered[0];
    let mut prefix_d_sum = 0.0_f64;
    let mut prefix_d_comp = 0.0_f64;

    for (idx, (&orig_idx, &di)) in ordered.iter().zip(d_pos.iter()).enumerate() {
        let prefix_d = prefix_d_sum + prefix_d_comp;
        let delta_sum = ((idx as f64) * di - prefix_d).max(0.0);
        let moment_i = i_leg_a * di - i_each * delta_sum;
        let zs_eff_i = (di * (total_l - di)) / total_l;
        if moment_i > max_moment {
            max_moment = moment_i;
            worst_node_idx = orig_idx;
        }
        if zs_eff_i > max_zs_eff {
            max_zs_eff = zs_eff_i;
        }
        let t = prefix_d_sum + di;
        if prefix_d_sum.abs() >= di.abs() {
            prefix_d_comp += (prefix_d_sum - t) + di;
        } else {
            prefix_d_comp += (di - t) + prefix_d_sum;
        }
        prefix_d_sum = t;
    }

    let elec_zs_len = round_ndp(max_zs_eff.min(total_l / 4.0).max(1.0), 100.0);
    let denom = (ib_a * elec_zs_len).max(1e-6);
    let vd_factor = round_ndp((max_moment / denom).clamp(0.50, 1.0), 10_000.0);

    (elec_zs_len, vd_factor, Some(worst_node_idx))
}

/// Distributed radial tree solver matching `network_solver.compute_radial_distributed_metrics`.
///
/// `segments`: `[(x0, y0, x1, y1)]` in mm; `dev_xys`, `dev_weights`, `dev_drop_m` are parallel
/// slices for consuming devices. Returns `(elec_path_m, vd_factor, worst_node_idx)`.
#[allow(clippy::too_many_arguments)]
pub fn compute_radial_distributed_metrics(
    segments: &[(f64, f64, f64, f64)],
    db_xy: (f64, f64),
    dev_xys: &[(f64, f64)],
    dev_weights: &[f64],
    dev_drop_m: &[f64],
    total_m_raw: f64,
    ib_a: f64,
    db_riser_m: f64,
) -> (f64, f64, Option<usize>) {
    let total_m = total_m_raw.max(4.0);
    let n_devs = dev_xys.len();
    if n_devs <= 1 || segments.is_empty() {
        return (total_m, 1.0, if n_devs == 1 { Some(0) } else { None });
    }

    // Build undirected graph preserving exact node insertion order
    let mut node_to_id: HashMap<(i64, i64), usize> = HashMap::new();
    let mut id_to_node: Vec<(i64, i64)> = Vec::new();
    let mut adj: Vec<Vec<(usize, f64)>> = Vec::new();
    let mut all_on_10mm = true;

    let mut get_or_insert = |pt: (i64, i64)| -> usize {
        if let Some(&id) = node_to_id.get(&pt) {
            return id;
        }
        let id = id_to_node.len();
        node_to_id.insert(pt, id);
        id_to_node.push(pt);
        if pt.0.rem_euclid(10) != 0 || pt.1.rem_euclid(10) != 0 {
            all_on_10mm = false;
        }
        id
    };

    for &(x0, y0, x1, y1) in segments {
        let u_pt = (round_i64(x0), round_i64(y0));
        let v_pt = (round_i64(x1), round_i64(y1));
        if u_pt == v_pt {
            continue;
        }
        let w = dist_m_i64(u_pt, v_pt).max(0.01);
        let u = get_or_insert(u_pt);
        let v = get_or_insert(v_pt);
        let need = u.max(v) + 1;
        if adj.len() < need {
            adj.resize_with(need, Vec::new);
        }
        if let Some(edge) = adj[u].iter_mut().find(|e| e.0 == v) {
            if w < edge.1 {
                edge.1 = w;
                if let Some(rev) = adj[v].iter_mut().find(|e| e.0 == u) {
                    rev.1 = w;
                }
            }
        } else {
            adj[u].push((v, w));
            adj[v].push((u, w));
        }
    }

    let num_nodes = id_to_node.len();
    if num_nodes < 2 {
        return (total_m, 1.0, Some(n_devs - 1));
    }

    let nearest_node = |xy: (f64, f64)| -> usize {
        let target = (round_i64(xy.0), round_i64(xy.1));
        if let Some(&id) = node_to_id.get(&target) {
            return id;
        }
        let (tx, ty) = target;
        if all_on_10mm {
            let rx = tx.rem_euclid(10);
            let ry = ty.rem_euclid(10);
            if rx != 5 && ry != 5 {
                let snapped = (
                    (tx + 4).div_euclid(10) * 10,
                    (ty + 4).div_euclid(10) * 10,
                );
                if let Some(&id) = node_to_id.get(&snapped) {
                    return id;
                }
            } else {
                let xs: Vec<i64> = if rx == 5 {
                    vec![tx - 5, tx + 5]
                } else {
                    vec![(tx + 4).div_euclid(10) * 10]
                };
                let ys: Vec<i64> = if ry == 5 {
                    vec![ty - 5, ty + 5]
                } else {
                    vec![(ty + 4).div_euclid(10) * 10]
                };
                let mut best_id: Option<usize> = None;
                for &cx in &xs {
                    for &cy in &ys {
                        if let Some(&id) = node_to_id.get(&(cx, cy)) {
                            if best_id.is_none_or(|b| id < b) {
                                best_id = Some(id);
                            }
                        }
                    }
                }
                if let Some(id) = best_id {
                    return id;
                }
            }
        }
        let mut best_id = 0usize;
        let mut best_d2 = i128::MAX;
        for (id, &(nx, ny)) in id_to_node.iter().enumerate() {
            let dx = (nx - tx) as i128;
            let dy = (ny - ty) as i128;
            let d2 = dx * dx + dy * dy;
            if d2 < best_d2 {
                best_d2 = d2;
                best_id = id;
            }
        }
        best_id
    };

    let root = nearest_node(db_xy);

    // Single-source Dijkstra from root
    let mut dist = vec![f64::INFINITY; num_nodes];
    let mut parent = vec![usize::MAX; num_nodes];
    let mut parent_w = vec![0.0_f64; num_nodes];
    let mut settled = vec![false; num_nodes];
    let mut heap: BinaryHeap<HeapItem> = BinaryHeap::new();
    dist[root] = 0.0;
    let mut seq = 0u64;
    heap.push(HeapItem {
        dist: 0.0,
        seq,
        node: root,
    });

    while let Some(HeapItem {
        dist: d,
        node: u,
        ..
    }) = heap.pop()
    {
        if settled[u] {
            continue;
        }
        settled[u] = true;
        for &(v, w) in &adj[u] {
            if settled[v] {
                continue;
            }
            let nd = d + w;
            if nd < dist[v] {
                dist[v] = nd;
                parent[v] = u;
                parent_w[v] = w;
                seq += 1;
                heap.push(HeapItem {
                    dist: nd,
                    seq,
                    node: v,
                });
            }
        }
    }

    let w_sum: f64 = dev_weights.iter().sum();
    let w_denom = if w_sum == 0.0 { 1.0 } else { w_sum };
    let dev_currents: Vec<f64> = dev_weights.iter().map(|&w| ib_a * (w / w_denom)).collect();

    let mut edge_current: HashMap<(usize, usize), f64> = HashMap::new();
    let mut dev_paths: Vec<(usize, f64, Vec<usize>, f64)> = Vec::with_capacity(n_devs);

    for i in 0..n_devs {
        let i_dev = dev_currents[i];
        let node = nearest_node(dev_xys[i]);
        if !dist[node].is_finite() {
            let dev_key = (round_i64(dev_xys[i].0), round_i64(dev_xys[i].1));
            let straight_m = dist_m_i64(id_to_node[root], dev_key).max(1.0);
            dev_paths.push((i, i_dev, vec![root], straight_m));
            continue;
        }
        let mut path = Vec::new();
        let mut cur = node;
        while cur != usize::MAX {
            path.push(cur);
            if cur == root {
                break;
            }
            cur = parent[cur];
        }
        path.reverse();
        for win in path.windows(2) {
            *edge_current.entry((win[0], win[1])).or_insert(0.0) += i_dev;
        }
        dev_paths.push((i, i_dev, path, dist[node]));
    }

    let mut max_moment = 0.0_f64;
    let mut max_elec_len = 0.0_f64;
    let mut worst_vd_idx: Option<usize> = None;
    let mut worst_zs_idx: Option<usize> = None;

    for (dev_idx, i_dev, path, horiz_m) in &dev_paths {
        let drop_m = dev_drop_m[*dev_idx];
        let elec_len = (db_riser_m + horiz_m + drop_m).max(1.5).min(total_m);
        let mut moment = ib_a * db_riser_m + i_dev * drop_m;
        if path.len() >= 2 {
            for win in path.windows(2) {
                let seg_len = parent_w[win[1]];
                let ec = edge_current.get(&(win[0], win[1])).copied().unwrap_or(*i_dev);
                moment += ec * seg_len;
            }
        } else {
            moment += i_dev * horiz_m;
        }
        if moment > max_moment {
            max_moment = moment;
            worst_vd_idx = Some(*dev_idx);
        }
        if elec_len > max_elec_len {
            max_elec_len = elec_len;
            worst_zs_idx = Some(*dev_idx);
        }
    }

    let elec_path_m = round_ndp(max_elec_len.max(2.0).min(total_m), 100.0);
    let denom = (ib_a * elec_path_m).max(1e-6);
    let vd_factor = round_ndp((max_moment / denom).clamp(0.25, 1.0), 10_000.0);
    (elec_path_m, vd_factor, worst_vd_idx.or(worst_zs_idx))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_bnb_exact_balanced_6_and_16() {
        let currents = [10.0, 10.0, 10.0, 5.0, 5.0, 5.0];
        let fixed = [-1i8; 6];
        let (phases, spread) = solve_exact_3phase_bnb(&currents, &fixed, 0.0).unwrap();
        assert!(spread.abs() < 1e-9);
        assert_eq!(phases.len(), 6);

        let c16 = [
            12.5, 11.0, 9.8, 8.7, 7.6, 6.5, 5.4, 4.3, 3.2, 2.8, 2.5, 2.1, 1.9, 1.5, 1.2, 0.9,
        ];
        let f16 = [-1i8; 16];
        let (p16, sp16) = solve_exact_3phase_bnb(&c16, &f16, 0.0).unwrap();
        assert_eq!(p16.len(), 16);
        assert!(sp16 <= 0.35);
    }

    #[test]
    fn test_route_batch_csr() {
        // 0 --(2.0)-- 1 --(3.0)-- 2
        //  \---------(10.0)------/
        let indptr = [0, 2, 4, 6];
        let indices = [1, 2, 0, 2, 0, 1];
        let weights = [2.0, 10.0, 2.0, 3.0, 10.0, 3.0];
        let res = route_batch(3, &indptr, &indices, &weights, &[(0, vec![2])]);
        assert_eq!(res[0].0, 2);
        assert!((res[0].1 - 5.0).abs() < 1e-12);
        assert_eq!(res[0].2, vec![0, 1, 2]);
    }

    #[test]
    fn test_ring_kirchhoff_midpoint_and_uniform() {
        // Single midpoint socket on 40m ring: L_zs = 10.0, factor = 1.0
        let (lz, vf, idx) = compute_ring_kirchhoff((0.0, 0.0), &[(10000.0, 0.0)], 40.0, 20.0);
        assert_eq!(lz, 10.0);
        assert_eq!(vf, 1.0);
        assert_eq!(idx, Some(0));
    }
}
