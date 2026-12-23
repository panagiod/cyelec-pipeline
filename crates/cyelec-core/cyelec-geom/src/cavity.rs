//! Fast pure-Rust 2D grid morphological wall-cavity extractor.
//!
//! Replaces slow C++ GEOS `MultiLineString.buffer()` room-cavity recovery on dense vector PDFs
//! using an exact O(W*H) Felzenszwalb-Huttenlocher Euclidean Distance Transform (EDT),
//! 4-connected exterior flood-fill, multi-source Dial-bucket hole expansion constrained by
//! thin walls, simple CCW pixel-edge cycle tracing, and closed-ring Douglas-Peucker simplification.

use std::collections::{HashMap, VecDeque};
use std::f64::consts::PI;

const INF: f64 = 1e20;
const MIN_CELL_MM: f64 = 25.0;
const MAX_CELL_MM: f64 = 80.0;
const TARGET_MAX_CELLS: f64 = 2_200_000.0;
const HARD_MAX_CELLS: usize = 4_000_000;

/// Simplified closed exterior ring of an extracted wall cavity (`Vec<(x_mm, y_mm)>`).
pub type CavityRing = Vec<(f64, f64)>;

#[derive(Copy, Clone)]
struct GridSpec {
    w: usize,
    h: usize,
    ox: f64,
    oy: f64,
    cell: f64,
}

/// Exact O(n) 1D squared Euclidean Distance Transform (Felzenszwalb & Huttenlocher, 2012).
fn edt_1d(f: &[f64], out: &mut [f64], v: &mut [usize], z: &mut [f64]) {
    let n = f.len();
    if n == 0 {
        return;
    }
    let Some(first) = f.iter().position(|&val| val < INF * 0.5) else {
        out.fill(INF);
        return;
    };

    let mut k: usize = 0;
    v[0] = first;
    z[0] = f64::NEG_INFINITY;
    z[1] = f64::INFINITY;

    for q in (first + 1)..n {
        let fq = f[q];
        if fq >= INF * 0.5 {
            continue;
        }
        let qf = q as f64;
        let q2 = qf * qf;
        loop {
            let vk = v[k];
            let vkf = vk as f64;
            let s = ((fq + q2) - (f[vk] + vkf * vkf)) / (2.0 * (qf - vkf));
            if s <= z[k] {
                if k == 0 {
                    v[0] = q;
                    z[0] = f64::NEG_INFINITY;
                    z[1] = f64::INFINITY;
                    break;
                }
                k -= 1;
            } else {
                k += 1;
                v[k] = q;
                z[k] = s;
                z[k + 1] = f64::INFINITY;
                break;
            }
        }
    }

    let mut cur_k = 0usize;
    for (q, slot) in out.iter_mut().enumerate().take(n) {
        let qf = q as f64;
        while z[cur_k + 1] < qf {
            cur_k += 1;
        }
        let vk = v[cur_k];
        let d = qf - (vk as f64);
        *slot = d * d + f[vk];
    }
}

/// Exact 2D squared Euclidean Distance Transform on a `w * h` binary seed mask.
fn compute_edt_2d_sq(seed: &[bool], w: usize, h: usize) -> Vec<f64> {
    let total = w * h;
    let mut tmp = vec![INF; total];
    let mut dist_sq = vec![INF; total];

    let max_dim = w.max(h);
    let mut f_buf = vec![INF; max_dim];
    let mut o_buf = vec![INF; max_dim];
    let mut v_buf = vec![0usize; max_dim];
    let mut z_buf = vec![0.0_f64; max_dim + 1];

    // Pass 1: transform along each column (y = 0..h)
    for x in 0..w {
        let mut any_seed = false;
        for y in 0..h {
            if seed[y * w + x] {
                f_buf[y] = 0.0;
                any_seed = true;
            } else {
                f_buf[y] = INF;
            }
        }
        if !any_seed {
            continue;
        }
        edt_1d(&f_buf[..h], &mut o_buf[..h], &mut v_buf[..h], &mut z_buf[..=h]);
        for y in 0..h {
            tmp[y * w + x] = o_buf[y];
        }
    }

    // Pass 2: transform along each row (x = 0..w)
    for y in 0..h {
        let row_off = y * w;
        f_buf[..w].copy_from_slice(&tmp[row_off..row_off + w]);
        edt_1d(&f_buf[..w], &mut o_buf[..w], &mut v_buf[..w], &mut z_buf[..=w]);
        dist_sq[row_off..row_off + w].copy_from_slice(&o_buf[..w]);
    }

    dist_sq
}

/// Supercover rasterization of a line segment onto the grid (prevents diagonal leaks).
fn rasterize_segment_supercover(
    seed: &mut [bool],
    w: usize,
    h: usize,
    x0: f64,
    y0: f64,
    x1: f64,
    y1: f64,
) {
    let dx = x1 - x0;
    let dy = y1 - y0;
    let steps = dx.abs().max(dy.abs()).ceil().max(1.0) as usize;
    // Oversample 2x so adjacent 4-connected cells along diagonals are always sealed
    let n = steps.saturating_mul(2).min(200_000);
    let inv_n = 1.0 / (n as f64);
    for i in 0..=n {
        let t = (i as f64) * inv_n;
        let gx = (x0 + dx * t).floor() as isize;
        let gy = (y0 + dy * t).floor() as isize;
        if gx >= 0 && gy >= 0 && (gx as usize) < w && (gy as usize) < h {
            seed[(gy as usize) * w + (gx as usize)] = true;
        }
    }
}

/// Perpendicular squared distance from point `p` to segment `(a, b)`.
#[inline]
fn perp_dist_sq(p: (f64, f64), a: (f64, f64), b: (f64, f64)) -> f64 {
    let dx = b.0 - a.0;
    let dy = b.1 - a.1;
    let len_sq = dx * dx + dy * dy;
    if len_sq < 1e-12 {
        let rx = p.0 - a.0;
        let ry = p.1 - a.1;
        return rx * rx + ry * ry;
    }
    let t = (((p.0 - a.0) * dx + (p.1 - a.1) * dy) / len_sq).clamp(0.0, 1.0);
    let qx = a.0 + t * dx;
    let qy = a.1 + t * dy;
    let rx = p.0 - qx;
    let ry = p.1 - qy;
    rx * rx + ry * ry
}

fn rdp_open(pts: &[(f64, f64)], eps_sq: f64, out: &mut Vec<(f64, f64)>) {
    if pts.len() <= 2 {
        out.extend_from_slice(pts);
        return;
    }
    let a = pts[0];
    let b = pts[pts.len() - 1];
    let mut best_i = 0usize;
    let mut best_d2 = -1.0_f64;
    for (i, &p) in pts.iter().enumerate().skip(1).take(pts.len() - 2) {
        let d2 = perp_dist_sq(p, a, b);
        if d2 > best_d2 {
            best_d2 = d2;
            best_i = i;
        }
    }
    if best_d2 > eps_sq && best_i > 0 {
        rdp_open(&pts[..=best_i], eps_sq, out);
        out.pop();
        rdp_open(&pts[best_i..], eps_sq, out);
    } else {
        out.push(a);
        out.push(b);
    }
}

/// Closed-ring Ramer-Douglas-Peucker simplification splitting at the diameter pair.
fn simplify_closed_ring(ring: &[(f64, f64)], tol_mm: f64) -> Vec<(f64, f64)> {
    let n = ring.len();
    if n < 4 || tol_mm <= 0.0 {
        return ring.to_vec();
    }
    // First drop strictly collinear orthogonal vertices along stair-stepped runs
    let mut pruned: Vec<(f64, f64)> = Vec::with_capacity(n);
    for i in 0..n {
        let prev = ring[(i + n - 1) % n];
        let curr = ring[i];
        let next = ring[(i + 1) % n];
        let cross = (curr.0 - prev.0) * (next.1 - curr.1) - (curr.1 - prev.1) * (next.0 - curr.0);
        if cross.abs() > 1e-6 {
            pruned.push(curr);
        }
    }
    let m = pruned.len();
    if m < 4 {
        return pruned;
    }

    // Split closed ring at vertex 0 and its farthest vertex
    let p0 = pruned[0];
    let mut far_i = m / 2;
    let mut far_d2 = -1.0_f64;
    for (i, &p) in pruned.iter().enumerate().skip(1) {
        let d2 = (p.0 - p0.0).powi(2) + (p.1 - p0.1).powi(2);
        if d2 > far_d2 {
            far_d2 = d2;
            far_i = i;
        }
    }
    if far_i == 0 || far_i >= m - 1 {
        far_i = m / 2;
    }

    let eps_sq = tol_mm * tol_mm;
    let mut half1 = Vec::new();
    rdp_open(&pruned[..=far_i], eps_sq, &mut half1);

    let mut second_slice = Vec::with_capacity(m - far_i + 1);
    second_slice.extend_from_slice(&pruned[far_i..]);
    second_slice.push(pruned[0]);
    let mut half2 = Vec::new();
    rdp_open(&second_slice, eps_sq, &mut half2);

    let mut result = half1;
    if !result.is_empty() {
        result.pop();
    }
    result.extend_from_slice(&half2);
    if result.len() > 1 && result.first() == result.last() {
        result.pop();
    }
    result
}

fn signed_area_and_perim(ring: &[(f64, f64)]) -> (f64, f64) {
    let n = ring.len();
    if n < 3 {
        return (0.0, 0.0);
    }
    let mut area2 = 0.0_f64;
    let mut perim = 0.0_f64;
    for i in 0..n {
        let a = ring[i];
        let b = ring[(i + 1) % n];
        area2 += a.0 * b.1 - b.0 * a.1;
        perim += (b.0 - a.0).hypot(b.1 - a.1);
    }
    (0.5 * area2, perim)
}

/// Trace the simple CCW exterior boundary loop of a connected pixel component.
///
/// Uses directed pixel edges (interior on left) and resolves any 4-way saddle corner by turning
/// sharpest-right so traced loops are strictly non-self-intersecting.
fn trace_component_outer_ring(
    pixels: &[(u32, u32)],
    owner: &[u32],
    cid: u32,
    grid: GridSpec,
) -> Option<CavityRing> {
    let GridSpec { w, h, ox, oy, cell } = grid;
    // Directed unit edges: store outgoing neighbor(s) per grid vertex (ix, iy)
    // Outgoing degree is at most 2 (at a checkerboard saddle vertex).
    let mut outgoing: HashMap<(u32, u32), [(u32, u32); 2]> = HashMap::with_capacity(pixels.len() / 2 + 16);
    let mut deg: HashMap<(u32, u32), u8> = HashMap::with_capacity(pixels.len() / 2 + 16);

    let mut add_edge = |u: (u32, u32), v: (u32, u32)| {
        let d = deg.entry(u).or_insert(0);
        let slot = *d as usize;
        if slot < 2 {
            let entry = outgoing.entry(u).or_insert([(0, 0), (0, 0)]);
            entry[slot] = v;
            *d += 1;
        }
    };

    for &(px, py) in pixels {
        let x = px as usize;
        let y = py as usize;
        // Bottom edge: (x, y) -> (x+1, y) if (x, y-1) not cid
        if y == 0 || owner[(y - 1) * w + x] != cid {
            add_edge((px, py), (px + 1, py));
        }
        // Right edge: (x+1, y) -> (x+1, y+1) if (x+1, y) not cid
        if x + 1 >= w || owner[y * w + (x + 1)] != cid {
            add_edge((px + 1, py), (px + 1, py + 1));
        }
        // Top edge: (x+1, y+1) -> (x, y+1) if (x, y+1) not cid
        if y + 1 >= h || owner[(y + 1) * w + x] != cid {
            add_edge((px + 1, py + 1), (px, py + 1));
        }
        // Left edge: (x, y+1) -> (x, y) if (x-1, y) not cid
        if x == 0 || owner[y * w + (x - 1)] != cid {
            add_edge((px, py + 1), (px, py));
        }
    }

    if deg.is_empty() {
        return None;
    }

    // Track used edges by bitmask per vertex (bit 0 = slot 0, bit 1 = slot 1)
    let mut used: HashMap<(u32, u32), u8> = HashMap::with_capacity(deg.len());
    let mut best_ring: Option<Vec<(f64, f64)>> = None;
    let mut best_area = 0.0_f64;

    let mut keys: Vec<(u32, u32)> = deg.keys().copied().collect();
    keys.sort_unstable();
    for start in keys {
        let total_slots = deg[&start];
        for start_slot in 0..total_slots {
            let mask = 1u8 << start_slot;
            if (*used.get(&start).unwrap_or(&0) & mask) != 0 {
                continue;
            }
            let mut loop_pts: Vec<(u32, u32)> = Vec::new();
            let mut u = start;
            let mut slot = start_slot;
            let max_steps = deg.len().saturating_mul(2) + 4;

            for _ in 0..max_steps {
                let u_used = used.entry(u).or_insert(0);
                let bit = 1u8 << slot;
                if (*u_used & bit) != 0 {
                    break;
                }
                *u_used |= bit;
                loop_pts.push(u);

                let v = outgoing[&u][slot as usize];
                let prev_dir = (v.0 as i32 - u.0 as i32, v.1 as i32 - u.1 as i32);
                u = v;
                if u == start {
                    break;
                }

                let next_d = *deg.get(&u).unwrap_or(&0);
                let next_used = *used.get(&u).unwrap_or(&0);
                if next_d == 0 {
                    break;
                } else if next_d == 1 {
                    if (next_used & 1) != 0 {
                        break;
                    }
                    slot = 0;
                } else {
                    // Saddle vertex: prefer sharpest-right turn relative to prev_dir
                    let outs = outgoing[&u];
                    let mut chosen: Option<u8> = None;
                    let mut best_rank: i32 = -10;
                    for s in 0..2u8 {
                        if (next_used & (1u8 << s)) != 0 {
                            continue;
                        }
                        let cand = outs[s as usize];
                        let nd = (cand.0 as i32 - u.0 as i32, cand.1 as i32 - u.1 as i32);
                        // Cross product prev x nd: < 0 is right turn, 0 is straight, > 0 is left
                        let cross = prev_dir.0 * nd.1 - prev_dir.1 * nd.0;
                        let rank = if cross < 0 {
                            3 // Right turn (keeps outer CCW boundary simple)
                        } else if cross == 0 {
                            2 // Straight
                        } else {
                            1 // Left turn
                        };
                        if rank > best_rank {
                            best_rank = rank;
                            chosen = Some(s);
                        }
                    }
                    match chosen {
                        Some(s) => slot = s,
                        None => break,
                    }
                }
            }

            if u == start && loop_pts.len() >= 4 {
                let world: Vec<(f64, f64)> = loop_pts
                    .into_iter()
                    .map(|(gx, gy)| (ox + (gx as f64) * cell, oy + (gy as f64) * cell))
                    .collect();
                let (signed_area, _) = signed_area_and_perim(&world);
                if signed_area > best_area {
                    best_area = signed_area;
                    best_ring = Some(world);
                }
            }
        }
    }

    best_ring
}

/// Extract enclosed room cavities for one or more wall-buffer radii sharing a single 2D EDT pass.
///
/// Returns `None` if the bounding box exceeds safe grid memory bounds (caller falls back to GEOS).
/// Otherwise returns `Some(results)` where `results[i]` is the list of simplified CCW room rings
/// (`Vec<(x_mm, y_mm)>`) for `buffer_mms[i]`.
#[allow(clippy::too_many_arguments)]
pub fn extract_wall_cavities_multi(
    segs: &[(f64, f64, f64, f64)],
    buffer_mms: &[f64],
    subtract_thin_mm: f64,
    min_hole_area_mm2: f64,
    min_area_m2: f64,
    max_area_m2: f64,
    min_compactness: f64,
    simplify_mm: f64,
) -> Option<Vec<Vec<CavityRing>>> {
    if segs.is_empty() || buffer_mms.is_empty() {
        return Some(vec![Vec::new(); buffer_mms.len()]);
    }

    let mut min_x = f64::INFINITY;
    let mut min_y = f64::INFINITY;
    let mut max_x = f64::NEG_INFINITY;
    let mut max_y = f64::NEG_INFINITY;
    let mut max_buf = 0.0_f64;
    for &b in buffer_mms {
        if b > max_buf {
            max_buf = b;
        }
    }

    for &(x0, y0, x1, y1) in segs {
        if !(x0.is_finite() && y0.is_finite() && x1.is_finite() && y1.is_finite()) {
            continue;
        }
        min_x = min_x.min(x0).min(x1);
        min_y = min_y.min(y0).min(y1);
        max_x = max_x.max(x0).max(x1);
        max_y = max_y.max(y0).max(y1);
    }
    if !min_x.is_finite() || !min_y.is_finite() {
        return Some(vec![Vec::new(); buffer_mms.len()]);
    }

    let pad = max_buf + 200.0;
    let span_x = (max_x - min_x) + 2.0 * pad;
    let span_y = (max_y - min_y) + 2.0 * pad;
    if span_x <= 0.0 || span_y <= 0.0 {
        return Some(vec![Vec::new(); buffer_mms.len()]);
    }

    let cell = ((span_x * span_y) / TARGET_MAX_CELLS)
        .sqrt()
        .clamp(MIN_CELL_MM, MAX_CELL_MM);
    let w = (span_x / cell).ceil() as usize + 2;
    let h = (span_y / cell).ceil() as usize + 2;
    let total = w.checked_mul(h)?;
    if total > HARD_MAX_CELLS || w < 4 || h < 4 {
        return None;
    }

    let ox = min_x - pad - cell;
    let oy = min_y - pad - cell;
    let inv_cell = 1.0 / cell;

    // 1. Rasterize all wall segments once
    let mut seed = vec![false; total];
    for &(x0, y0, x1, y1) in segs {
        if !(x0.is_finite() && y0.is_finite() && x1.is_finite() && y1.is_finite()) {
            continue;
        }
        rasterize_segment_supercover(
            &mut seed,
            w,
            h,
            (x0 - ox) * inv_cell,
            (y0 - oy) * inv_cell,
            (x1 - ox) * inv_cell,
            (y1 - oy) * inv_cell,
        );
    }

    // 2. Exact 2D Euclidean Distance Transform shared across ALL requested buffer radii!
    let dist_sq = compute_edt_2d_sq(&seed, w, h);

    let thin_r_sq = if subtract_thin_mm > 0.0 {
        let r = subtract_thin_mm * inv_cell;
        r * r
    } else {
        -1.0
    };
    let cell_area_mm2 = cell * cell;

    let mut all_results: Vec<Vec<Vec<(f64, f64)>>> = Vec::with_capacity(buffer_mms.len());

    // Reusable work buffers across radii
    let mut exterior = vec![false; total];
    let mut owner = vec![0u32; total];
    let mut cost_map = vec![u32::MAX; total];
    let mut queue: VecDeque<usize> = VecDeque::new();

    for &buffer_mm in buffer_mms {
        let band_r = buffer_mm * inv_cell;
        let band_r_sq = band_r * band_r;

        // 3. Exterior 4-connected flood-fill from border cells where dist_sq > band_r_sq
        exterior.fill(false);
        queue.clear();

        for x in 0..w {
            let top = x;
            if dist_sq[top] > band_r_sq && !exterior[top] {
                exterior[top] = true;
                queue.push_back(top);
            }
            let bot = (h - 1) * w + x;
            if dist_sq[bot] > band_r_sq && !exterior[bot] {
                exterior[bot] = true;
                queue.push_back(bot);
            }
        }
        for y in 1..(h - 1) {
            let left = y * w;
            if dist_sq[left] > band_r_sq && !exterior[left] {
                exterior[left] = true;
                queue.push_back(left);
            }
            let right = y * w + (w - 1);
            if dist_sq[right] > band_r_sq && !exterior[right] {
                exterior[right] = true;
                queue.push_back(right);
            }
        }

        while let Some(idx) = queue.pop_front() {
            let x = idx % w;
            let y = idx / w;
            if x > 0 {
                let n = idx - 1;
                if !exterior[n] && dist_sq[n] > band_r_sq {
                    exterior[n] = true;
                    queue.push_back(n);
                }
            }
            if x + 1 < w {
                let n = idx + 1;
                if !exterior[n] && dist_sq[n] > band_r_sq {
                    exterior[n] = true;
                    queue.push_back(n);
                }
            }
            if y > 0 {
                let n = idx - w;
                if !exterior[n] && dist_sq[n] > band_r_sq {
                    exterior[n] = true;
                    queue.push_back(n);
                }
            }
            if y + 1 < h {
                let n = idx + w;
                if !exterior[n] && dist_sq[n] > band_r_sq {
                    exterior[n] = true;
                    queue.push_back(n);
                }
            }
        }

        // 4. Label enclosed interior holes via 4-connected BFS
        owner.fill(0);
        let mut next_cid: u32 = 1;
        let mut comp_counts: Vec<usize> = vec![0]; // 1-indexed
        let mut comp_pixels_seed: Vec<usize> = Vec::new();

        for idx in 0..total {
            if exterior[idx] || dist_sq[idx] <= band_r_sq || owner[idx] != 0 {
                continue;
            }
            let cid = next_cid;
            next_cid += 1;
            owner[idx] = cid;
            queue.clear();
            queue.push_back(idx);
            let mut count = 0usize;
            comp_pixels_seed.clear();

            while let Some(cur) = queue.pop_front() {
                count += 1;
                comp_pixels_seed.push(cur);
                let x = cur % w;
                let y = cur / w;
                if x > 0 {
                    let n = cur - 1;
                    if owner[n] == 0 && !exterior[n] && dist_sq[n] > band_r_sq {
                        owner[n] = cid;
                        queue.push_back(n);
                    }
                }
                if x + 1 < w {
                    let n = cur + 1;
                    if owner[n] == 0 && !exterior[n] && dist_sq[n] > band_r_sq {
                        owner[n] = cid;
                        queue.push_back(n);
                    }
                }
                if y > 0 {
                    let n = cur - w;
                    if owner[n] == 0 && !exterior[n] && dist_sq[n] > band_r_sq {
                        owner[n] = cid;
                        queue.push_back(n);
                    }
                }
                if y + 1 < h {
                    let n = cur + w;
                    if owner[n] == 0 && !exterior[n] && dist_sq[n] > band_r_sq {
                        owner[n] = cid;
                        queue.push_back(n);
                    }
                }
            }
            if (count as f64) * cell_area_mm2 < min_hole_area_mm2 {
                // Discard tiny micro-holes before expansion so they don't steal wall area
                for &p in &comp_pixels_seed {
                    owner[p] = 0;
                }
                comp_counts.push(0);
            } else {
                comp_counts.push(count);
            }
        }

        let num_surviving = comp_counts.iter().skip(1).filter(|&&c| c > 0).count();
        if num_surviving == 0 {
            all_results.push(Vec::new());
            continue;
        }

        // 5. Multi-source Dial-bucket 8-connected Chamfer expansion (10 ortho, 14 diag)
        //    Expands each surviving hole outward by (buffer_mm - 20) while stopping at wall_thin
        //    and never merging adjacent cavities!
        let expand_mm = (buffer_mm - 20.0).max(20.0);
        let max_cost = ((expand_mm * inv_cell) * 10.0).round() as usize;
        cost_map.fill(u32::MAX);
        let mut buckets: Vec<Vec<usize>> = vec![Vec::new(); max_cost + 1];

        for idx in 0..total {
            if owner[idx] == 0 {
                continue;
            }
            cost_map[idx] = 0;
            // Only boundary pixels of the hole need to be seeded into bucket 0
            let x = idx % w;
            let y = idx / w;
            let on_boundary = (x > 0 && owner[idx - 1] == 0)
                || (x + 1 < w && owner[idx + 1] == 0)
                || (y > 0 && owner[idx - w] == 0)
                || (y + 1 < h && owner[idx + w] == 0);
            if on_boundary {
                buckets[0].push(idx);
            }
        }

        const DIRS_8: [(isize, isize, usize); 8] = [
            (-1, 0, 10),
            (1, 0, 10),
            (0, -1, 10),
            (0, 1, 10),
            (-1, -1, 14),
            (1, -1, 14),
            (-1, 1, 14),
            (1, 1, 14),
        ];

        for c in 0..=max_cost {
            let mut b_idx = 0usize;
            while b_idx < buckets[c].len() {
                let cur = buckets[c][b_idx];
                b_idx += 1;
                if cost_map[cur] < c as u32 {
                    continue;
                }
                let cid = owner[cur];
                let cx = (cur % w) as isize;
                let cy = (cur / w) as isize;
                for &(dx, dy, step) in &DIRS_8 {
                    let nc = c + step;
                    if nc > max_cost {
                        continue;
                    }
                    let nx = cx + dx;
                    let ny = cy + dy;
                    if nx < 0 || ny < 0 || (nx as usize) >= w || (ny as usize) >= h {
                        continue;
                    }
                    let nidx = (ny as usize) * w + (nx as usize);
                    if thin_r_sq >= 0.0 && dist_sq[nidx] <= thin_r_sq {
                        continue;
                    }
                    if (nc as u32) < cost_map[nidx] {
                        cost_map[nidx] = nc as u32;
                        owner[nidx] = cid;
                        buckets[nc].push(nidx);
                    }
                }
            }
        }

        // 6. Group expanded pixels by component ID in a single O(W*H) pass
        let mut by_comp: Vec<Vec<(u32, u32)>> = vec![Vec::new(); next_cid as usize];
        for (idx, &raw_cid) in owner.iter().enumerate().take(total) {
            let cid = raw_cid as usize;
            if cid != 0 {
                by_comp[cid].push(((idx % w) as u32, (idx / w) as u32));
            }
        }

        // 7. Trace simple CCW exterior boundary, simplify & filter by area/compactness
        let grid_spec = GridSpec { w, h, ox, oy, cell };
        let mut cavities: Vec<CavityRing> = Vec::new();
        for (cid, px) in by_comp.iter().enumerate().take(next_cid as usize).skip(1) {
            if px.is_empty() {
                continue;
            }
            let approx_m2 = (px.len() as f64) * cell_area_mm2 / 1_000_000.0;
            if approx_m2 < min_area_m2 * 0.7 || approx_m2 > max_area_m2 * 1.25 {
                continue;
            }
            if let Some(raw_ring) = trace_component_outer_ring(px, &owner, cid as u32, grid_spec) {
                let simp = simplify_closed_ring(&raw_ring, simplify_mm);
                if simp.len() < 3 {
                    continue;
                }
                let (area_mm2, perim_mm) = signed_area_and_perim(&simp);
                let area_m2 = area_mm2.abs() / 1_000_000.0;
                let perim_m = (perim_mm / 1000.0).max(0.1);
                let compact = (4.0 * PI * area_m2) / (perim_m * perim_m);
                if area_m2 >= min_area_m2 && area_m2 <= max_area_m2 && compact >= min_compactness {
                    cavities.push(simp);
                }
            }
        }

        all_results.push(cavities);
    }

    Some(all_results)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_extract_two_adjacent_rooms_with_door_gap() {
        // Two 4m x 3m rooms side-by-side (0..4000, 4000..8000, y=0..3000) with a 900 mm door gap
        // in the dividing wall at x=4000, y=1000..1900.
        // buffer=160mm leaves door open (1 merged 24m² room); buffer=480mm seals door (2 x ~12m²)!
        let segs = vec![
            (0.0, 0.0, 8000.0, 0.0),
            (0.0, 3000.0, 8000.0, 3000.0),
            (0.0, 0.0, 0.0, 3000.0),
            (8000.0, 0.0, 8000.0, 3000.0),
            (4000.0, 0.0, 4000.0, 1000.0),
            (4000.0, 1900.0, 4000.0, 3000.0),
        ];
        let res = extract_wall_cavities_multi(
            &segs,
            &[160.0, 480.0],
            65.0,
            150_000.0,
            1.2,
            650.0,
            0.12,
            35.0,
        )
        .expect("grid extraction should succeed");
        assert_eq!(res.len(), 2);
        // Tight 160 mm buffer: 1 combined 24m² room
        assert_eq!(res[0].len(), 1);
        let (a0, _) = signed_area_and_perim(&res[0][0]);
        let a0_m2 = a0.abs() / 1_000_000.0;
        assert!((21.5..=24.5).contains(&a0_m2), "unexpected merged area {a0_m2}");

        // Bridged 480 mm buffer: 2 separate ~11.5m² rooms
        assert_eq!(res[1].len(), 2);
        for ring in &res[1] {
            let (a, _) = signed_area_and_perim(ring);
            let m2 = a.abs() / 1_000_000.0;
            assert!((10.5..=12.5).contains(&m2), "unexpected split room area {m2}");
        }
    }
}
