//! Pure-Rust 2D computational geometry kernels for `cyelec-pipeline`.
//!
//! Shared across both native Python bindings (`cyelec-py`) and browser WebAssembly (`cyelec-wasm`).
//! All rounding uses IEEE-754 banker's rounding (`f64::round_ties_even`) for exact Python 3 parity.

pub mod cavity;
pub use cavity::extract_wall_cavities_multi;

use std::collections::{HashMap, HashSet};

const DIST_BOUNDARY_EPS: f64 = 1e-6;
const MIN_WALL_EDGE_SQ: f64 = 400.0;
const RAFTER_T_CELL_MM: f64 = 185.0;
const RAFTER_LOG_LEN_CELL: f64 = 0.11;

const NEIGHBOR_OFFSETS_3X3: [(i64, i64); 9] = [
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 0),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
];

/// Banker's rounding to 1 decimal place matching Python `round(x, 1)` without `-0.0`.
#[inline]
pub fn round_1dp(val: f64) -> f64 {
    let r = (val * 10.0).round_ties_even() / 10.0;
    if r == 0.0 {
        0.0
    } else {
        r
    }
}

/// Banker's rounding to integer matching Python `round(x)` -> `i64`.
#[inline]
pub fn round_i64(val: f64) -> i64 {
    val.round_ties_even() as i64
}

/// JS-style `Math.round(x)` (halfway rounds toward +infinity) for browser WASM parity.
#[inline]
pub fn js_round(val: f64) -> f64 {
    let r = (val + 0.5).floor();
    if r == 0.0 {
        0.0
    } else {
        r
    }
}

/// Squared Euclidean distance from `(px, py)` to segment `[(ax, ay), (bx, by)]`.
#[inline]
pub fn point_to_segment_sq(px: f64, py: f64, ax: f64, ay: f64, bx: f64, by: f64) -> f64 {
    let vx = bx - ax;
    let vy = by - ay;
    let rx = px - ax;
    let ry = py - ay;
    let len_sq = vx * vx + vy * vy;
    if len_sq == 0.0 {
        return rx * rx + ry * ry;
    }
    let t = (rx * vx + ry * vy) / len_sq;
    let (dx, dy) = if t <= 0.0 {
        (rx, ry)
    } else if t >= 1.0 {
        (px - bx, py - by)
    } else {
        (rx - t * vx, ry - t * vy)
    };
    dx * dx + dy * dy
}

/// Squared distance + closest projected point `(dist_sq, proj_x, proj_y)` on segment.
#[inline]
pub fn project_point_to_segment_sq(
    px: f64,
    py: f64,
    ax: f64,
    ay: f64,
    bx: f64,
    by: f64,
) -> (f64, f64, f64) {
    let vx = bx - ax;
    let vy = by - ay;
    let len_sq = vx * vx + vy * vy;
    if len_sq < 1e-6 {
        let dx = px - ax;
        let dy = py - ay;
        return (dx * dx + dy * dy, ax, ay);
    }
    let t = (((px - ax) * vx + (py - ay) * vy) / len_sq).clamp(0.0, 1.0);
    let qx = ax + t * vx;
    let qy = ay + t * vy;
    let dx = px - qx;
    let dy = py - qy;
    (dx * dx + dy * dy, qx, qy)
}

/// Squared distance from `(px, py)` to axis-aligned bounding box.
#[inline]
pub fn bbox_dist_sq(px: f64, py: f64, minx: f64, miny: f64, maxx: f64, maxy: f64) -> f64 {
    let dx = if px < minx {
        minx - px
    } else if px > maxx {
        px - maxx
    } else {
        0.0
    };
    let dy = if py < miny {
        miny - py
    } else if py > maxy {
        py - maxy
    } else {
        0.0
    };
    dx * dx + dy * dy
}

#[inline]
fn point_on_polygon_boundary(px: f64, py: f64, poly_xy: &[f64], eps_sq: f64) -> bool {
    let n = poly_xy.len() / 2;
    if n < 2 {
        return false;
    }
    for i in 0..n {
        let j = (i + 1) % n;
        let ax = poly_xy[i * 2];
        let ay = poly_xy[i * 2 + 1];
        let bx = poly_xy[j * 2];
        let by = poly_xy[j * 2 + 1];
        if point_to_segment_sq(px, py, ax, ay, bx, by) <= eps_sq {
            return true;
        }
    }
    false
}

/// Ray-casting even-odd point-in-polygon check (interior only when combined with boundary check).
#[inline]
fn raycast_in_polygon(px: f64, py: f64, poly_xy: &[f64]) -> bool {
    let n = poly_xy.len() / 2;
    if n < 3 {
        return false;
    }
    let mut inside = false;
    let mut j = n - 1;
    for i in 0..n {
        let xi = poly_xy[i * 2];
        let yi = poly_xy[i * 2 + 1];
        let xj = poly_xy[j * 2];
        let yj = poly_xy[j * 2 + 1];
        let crosses = (yi > py) != (yj > py);
        if crosses {
            let denom = yj - yi;
            if denom != 0.0 {
                let x_int = ((xj - xi) * (py - yi)) / denom + xi;
                if px < x_int {
                    inside = !inside;
                }
            }
        }
        j = i;
    }
    inside
}

/// Strict interior point-in-polygon test matching Shapely `poly.contains(Point(x, y))`.
#[inline]
pub fn point_strictly_inside_polygon(px: f64, py: f64, poly_xy: &[f64]) -> bool {
    if poly_xy.len() < 6 {
        return false;
    }
    if point_on_polygon_boundary(px, py, poly_xy, 1e-12) {
        return false;
    }
    raycast_in_polygon(px, py, poly_xy)
}

/// Closed point-in-polygon test matching Shapely `poly.intersects(Point(x, y))` / `covers`.
#[inline]
pub fn point_covers_polygon(px: f64, py: f64, poly_xy: &[f64]) -> bool {
    if poly_xy.len() < 6 {
        return false;
    }
    if point_on_polygon_boundary(px, py, poly_xy, 1e-12) {
        return true;
    }
    raycast_in_polygon(px, py, poly_xy)
}

/// Compute signed area and centroid of a simple polygon (shoelace formula).
fn polygon_area_and_centroid(poly_xy: &[f64]) -> (f64, f64, f64) {
    let n = poly_xy.len() / 2;
    if n < 3 {
        return (0.0, 0.0, 0.0);
    }
    let mut area2 = 0.0_f64;
    let mut cx = 0.0_f64;
    let mut cy = 0.0_f64;
    for i in 0..n {
        let j = (i + 1) % n;
        let x0 = poly_xy[i * 2];
        let y0 = poly_xy[i * 2 + 1];
        let x1 = poly_xy[j * 2];
        let y1 = poly_xy[j * 2 + 1];
        let cross = x0 * y1 - x1 * y0;
        area2 += cross;
        cx += (x0 + x1) * cross;
        cy += (y0 + y1) * cross;
    }
    if area2.abs() < 1e-9 {
        let inv = 1.0 / (n as f64);
        let mut sx = 0.0;
        let mut sy = 0.0;
        for i in 0..n {
            sx += poly_xy[i * 2];
            sy += poly_xy[i * 2 + 1];
        }
        return (0.0, sx * inv, sy * inv);
    }
    let factor = 1.0 / (3.0 * area2);
    (0.5 * area2.abs(), cx * factor, cy * factor)
}

fn polygon_bbox(poly_xy: &[f64]) -> (f64, f64, f64, f64) {
    let n = poly_xy.len() / 2;
    if n == 0 {
        return (0.0, 0.0, 0.0, 0.0);
    }
    let mut minx = f64::INFINITY;
    let mut miny = f64::INFINITY;
    let mut maxx = f64::NEG_INFINITY;
    let mut maxy = f64::NEG_INFINITY;
    for i in 0..n {
        let x = poly_xy[i * 2];
        let y = poly_xy[i * 2 + 1];
        if x < minx {
            minx = x;
        }
        if x > maxx {
            maxx = x;
        }
        if y < miny {
            miny = y;
        }
        if y > maxy {
            maxy = y;
        }
    }
    (minx, miny, maxx, maxy)
}

/// Orient wall segment `[(ax, ay), (bx, by)]` so its left normal faces inward (or outward)
/// relative to `poly_xy` (flat `[x0, y0, x1, y1, ...]`). Exact parity with `decollision._orient_edge_inward`.
#[allow(clippy::too_many_arguments)]
pub fn orient_edge_inward(
    ax: f64,
    ay: f64,
    bx: f64,
    by: f64,
    poly_xy: &[f64],
    ref_x: f64,
    ref_y: f64,
    face_inward: bool,
) -> f64 {
    let dx = bx - ax;
    let dy = by - ay;
    let length = dx.hypot(dy);
    if length < 1e-6 {
        return 0.0;
    }
    let mx = 0.5 * (ax + bx);
    let my = 0.5 * (ay + by);
    let nx_l = -dy / length;
    let ny_l = dx / length;
    let ang = dy.atan2(dx).to_degrees().rem_euclid(360.0);

    if poly_xy.len() >= 6 {
        let (area, _, _) = polygon_area_and_centroid(poly_xy);
        if area > 1e-6 {
            let probe_d = (length * 0.1).clamp(25.0, 120.0);
            let in_left =
                point_strictly_inside_polygon(mx + nx_l * probe_d, my + ny_l * probe_d, poly_xy);
            let in_right =
                point_strictly_inside_polygon(mx - nx_l * probe_d, my - ny_l * probe_d, poly_xy);
            if in_left != in_right {
                let want_left = if face_inward { in_left } else { in_right };
                let out_ang = if want_left { ang } else { ang + 180.0 };
                return round_1dp(out_ang.rem_euclid(360.0));
            }
        }
    }

    let dot = (ref_x - mx) * nx_l + (ref_y - my) * ny_l;
    let want_left = if face_inward { dot >= 0.0 } else { dot <= 0.0 };
    let out_ang = if want_left { ang } else { ang + 180.0 };
    round_1dp(out_ang.rem_euclid(360.0))
}

/// Exact C++ GEOS `Distance::pointToSegment` formula for bit-exact equidistant corner tie-breaks.
#[inline]
fn geos_point_to_segment_dist(px: f64, py: f64, ax: f64, ay: f64, bx: f64, by: f64) -> f64 {
    let vx = bx - ax;
    let vy = by - ay;
    let len_sq = vx * vx + vy * vy;
    if len_sq == 0.0 {
        return (px - ax).hypot(py - ay);
    }
    let r = ((px - ax) * vx + (py - ay) * vy) / len_sq;
    if r <= 0.0 {
        (px - ax).hypot(py - ay)
    } else if r >= 1.0 {
        (px - bx).hypot(py - by)
    } else {
        let s = ((ay - py) * vx - (ax - px) * vy) / len_sq;
        s.abs() * len_sq.sqrt()
    }
}

#[inline]
fn edge_is_strictly_closer(
    px: f64,
    py: f64,
    edge: (f64, f64, f64, f64),
    best_edge: Option<(f64, f64, f64, f64)>,
    d2: f64,
    best_d2: f64,
) -> bool {
    let Some(prev) = best_edge else {
        return d2 < best_d2;
    };
    let tol = 1e-9 * best_d2.max(1.0);
    if d2 < best_d2 - tol {
        return true;
    }
    if d2 > best_d2 + tol {
        return false;
    }
    let d_cur = geos_point_to_segment_dist(px, py, edge.0, edge.1, edge.2, edge.3);
    let d_prev = geos_point_to_segment_dist(px, py, prev.0, prev.1, prev.2, prev.3);
    d_cur < d_prev
}

fn local_wall_angle_for_poly(poly_xy: &[f64], x_mm: f64, y_mm: f64, face_inward: bool) -> f64 {
    let n = poly_xy.len() / 2;
    if n < 2 {
        return 0.0;
    }
    let mut best_d2 = f64::INFINITY;
    let mut best_edge: Option<(f64, f64, f64, f64)> = None;
    for i in 0..n {
        let j = (i + 1) % n;
        let ax = poly_xy[i * 2];
        let ay = poly_xy[i * 2 + 1];
        let bx = poly_xy[j * 2];
        let by = poly_xy[j * 2 + 1];
        let edx = bx - ax;
        let edy = by - ay;
        if edx * edx + edy * edy < MIN_WALL_EDGE_SQ {
            continue;
        }
        let d2 = point_to_segment_sq(x_mm, y_mm, ax, ay, bx, by);
        let edge = (ax, ay, bx, by);
        if edge_is_strictly_closer(x_mm, y_mm, edge, best_edge, d2, best_d2) {
            best_d2 = d2;
            best_edge = Some(edge);
        }
    }
    let Some((ax, ay, bx, by)) = best_edge else {
        return 0.0;
    };
    let (_, cx, cy) = polygon_area_and_centroid(poly_xy);
    orient_edge_inward(ax, ay, bx, by, poly_xy, cx, cy, face_inward)
}

/// Auto-orient a placed/moved symbol perpendicular to its nearest wall facing into the room,
/// or outward away from the nearest facade wall when placed outside all rooms.
///
/// `rooms_xy` holds concatenated flat `[x0, y0, ...]` coordinates; `room_offsets` holds
/// vertex-pair start indices (length = num_rooms + 1, in units of vertices, i.e., `f64` index = `offset * 2`).
pub fn compute_smart_wall_angle_deg(
    x_mm: f64,
    y_mm: f64,
    host_poly_xy: Option<&[f64]>,
    rooms_xy: &[f64],
    room_offsets: &[u32],
) -> f64 {
    if let Some(hpoly) = host_poly_xy {
        if hpoly.len() >= 6 {
            let (minx, miny, maxx, maxy) = polygon_bbox(hpoly);
            if x_mm >= minx
                && x_mm <= maxx
                && y_mm >= miny
                && y_mm <= maxy
                && point_covers_polygon(x_mm, y_mm, hpoly)
            {
                return local_wall_angle_for_poly(hpoly, x_mm, y_mm, true);
            }
            if bbox_dist_sq(x_mm, y_mm, minx, miny, maxx, maxy) <= 180.0 * 180.0 + 1.0 {
                // Compute distance to full host polygon boundary (including micro-edges)
                let n = hpoly.len() / 2;
                let mut min_d2 = f64::INFINITY;
                for i in 0..n {
                    let j = (i + 1) % n;
                    let d2 = point_to_segment_sq(
                        x_mm,
                        y_mm,
                        hpoly[i * 2],
                        hpoly[i * 2 + 1],
                        hpoly[j * 2],
                        hpoly[j * 2 + 1],
                    );
                    if d2 < min_d2 {
                        min_d2 = d2;
                    }
                }
                if min_d2.sqrt() <= 180.0 {
                    return local_wall_angle_for_poly(hpoly, x_mm, y_mm, true);
                }
            }
        }
    }

    let num_rooms = room_offsets.len().saturating_sub(1);
    let mut best_d2 = f64::INFINITY;
    let mut best_room_slice: Option<&[f64]> = None;
    let mut best_edge: Option<(f64, f64, f64, f64)> = None;

    for r in 0..num_rooms {
        let start = (room_offsets[r] as usize) * 2;
        let end = (room_offsets[r + 1] as usize) * 2;
        if end <= start || end > rooms_xy.len() || (end - start) < 6 {
            continue;
        }
        let rpoly = &rooms_xy[start..end];
        let (minx, miny, maxx, maxy) = polygon_bbox(rpoly);
        if x_mm >= minx
            && x_mm <= maxx
            && y_mm >= miny
            && y_mm <= maxy
            && point_covers_polygon(x_mm, y_mm, rpoly)
        {
            return local_wall_angle_for_poly(rpoly, x_mm, y_mm, true);
        }
        if best_d2.is_finite()
            && bbox_dist_sq(x_mm, y_mm, minx, miny, maxx, maxy) > best_d2 + 1e-6 * best_d2.max(1.0)
        {
            continue;
        }
        let n = rpoly.len() / 2;
        for i in 0..n {
            let j = (i + 1) % n;
            let ax = rpoly[i * 2];
            let ay = rpoly[i * 2 + 1];
            let bx = rpoly[j * 2];
            let by = rpoly[j * 2 + 1];
            let edx = bx - ax;
            let edy = by - ay;
            if edx * edx + edy * edy < MIN_WALL_EDGE_SQ {
                continue;
            }
            let d2 = point_to_segment_sq(x_mm, y_mm, ax, ay, bx, by);
            let edge = (ax, ay, bx, by);
            if edge_is_strictly_closer(x_mm, y_mm, edge, best_edge, d2, best_d2) {
                best_d2 = d2;
                best_room_slice = Some(rpoly);
                best_edge = Some(edge);
            }
        }
    }

    if let (Some(rpoly), Some((ax, ay, bx, by))) = (best_room_slice, best_edge) {
        let (_, cx, cy) = polygon_area_and_centroid(rpoly);
        let face_inward = best_d2 <= 22_500.0;
        return orient_edge_inward(ax, ay, bx, by, rpoly, cx, cy, face_inward);
    }
    0.0
}

#[inline]
fn dist_lt(dx: f64, dy: f64, sep: f64, sep_sq: f64) -> bool {
    let d2 = dx * dx + dy * dy;
    if d2 > sep_sq + DIST_BOUNDARY_EPS {
        return false;
    }
    if d2 < sep_sq - DIST_BOUNDARY_EPS {
        return true;
    }
    dx.hypot(dy) < sep
}

#[inline]
fn dist_ge(dx: f64, dy: f64, sep: f64, sep_sq: f64) -> bool {
    let d2 = dx * dx + dy * dy;
    if d2 > sep_sq + DIST_BOUNDARY_EPS {
        return true;
    }
    if d2 < sep_sq - DIST_BOUNDARY_EPS {
        return false;
    }
    dx.hypot(dy) >= sep
}

type GridBucket = Vec<(f64, f64, u32)>;

/// 500 mm 2D uniform spatial hash grid for fast device decollision with exact IEEE-754 boundary parity.
#[derive(Debug, Clone)]
pub struct PointHashGrid2D {
    cell_mm: f64,
    cells: HashMap<(i64, i64), GridBucket>,
    overflow: GridBucket,
    all: GridBucket,
}

impl PointHashGrid2D {
    pub fn new(cell_mm: f64) -> Self {
        Self {
            cell_mm: if cell_mm > 0.0 { cell_mm } else { 500.0 },
            cells: HashMap::new(),
            overflow: Vec::new(),
            all: Vec::new(),
        }
    }

    #[inline]
    pub fn len(&self) -> usize {
        self.all.len()
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.all.is_empty()
    }

    pub fn insert(&mut self, x: f64, y: f64, tag: u32) {
        let item = (x, y, tag);
        self.all.push(item);
        if x.is_finite() && y.is_finite() {
            let key = (
                (x / self.cell_mm).floor() as i64,
                (y / self.cell_mm).floor() as i64,
            );
            self.cells.entry(key).or_default().push(item);
        } else {
            self.overflow.push(item);
        }
    }

    pub fn has_within_fixed(&self, x: f64, y: f64, sep: f64, sep_sq: f64) -> bool {
        if self.all.is_empty() {
            return false;
        }
        if !(x.is_finite() && y.is_finite() && sep.is_finite()) {
            return self
                .all
                .iter()
                .any(|&(px, py, _)| dist_lt(x - px, y - py, sep, sep_sq));
        }
        if !self.overflow.is_empty()
            && self
                .overflow
                .iter()
                .any(|&(px, py, _)| dist_lt(x - px, y - py, sep, sep_sq))
        {
            return true;
        }
        let gx = (x / self.cell_mm).floor() as i64;
        let gy = (y / self.cell_mm).floor() as i64;
        let span = (sep / self.cell_mm).ceil().max(1.0) as i64;
        for dx_c in -span..=span {
            for dy_c in -span..=span {
                if let Some(bucket) = self.cells.get(&(gx + dx_c, gy + dy_c)) {
                    for &(px, py, _) in bucket {
                        if dist_lt(x - px, y - py, sep, sep_sq) {
                            return true;
                        }
                    }
                }
            }
        }
        false
    }

    pub fn all_ge_fixed(&self, x: f64, y: f64, sep: f64, sep_sq: f64) -> bool {
        if self.all.is_empty() {
            return true;
        }
        if !(x.is_finite() && y.is_finite() && sep.is_finite()) {
            return self
                .all
                .iter()
                .all(|&(px, py, _)| dist_ge(x - px, y - py, sep, sep_sq));
        }
        if !self.overflow.is_empty()
            && !self
                .overflow
                .iter()
                .all(|&(px, py, _)| dist_ge(x - px, y - py, sep, sep_sq))
        {
            return false;
        }
        let gx = (x / self.cell_mm).floor() as i64;
        let gy = (y / self.cell_mm).floor() as i64;
        let span = (sep / self.cell_mm).ceil().max(1.0) as i64;
        for dx_c in -span..=span {
            for dy_c in -span..=span {
                if let Some(bucket) = self.cells.get(&(gx + dx_c, gy + dy_c)) {
                    for &(px, py, _) in bucket {
                        if !dist_ge(x - px, y - py, sep, sep_sq) {
                            return false;
                        }
                    }
                }
            }
        }
        true
    }

    /// Return exact minimum Euclidean distance to all stored points (`f64::INFINITY` if empty).
    pub fn min_dist_exact(&self, x: f64, y: f64) -> f64 {
        if self.all.is_empty() {
            return f64::INFINITY;
        }
        if !(x.is_finite() && y.is_finite()) {
            let mut best = f64::INFINITY;
            for &(px, py, _) in &self.all {
                let d = (x - px).hypot(y - py);
                if d < best {
                    best = d;
                }
            }
            return best;
        }
        let mut best_sq = f64::INFINITY;
        for &(px, py, _) in &self.all {
            let dx = x - px;
            let dy = y - py;
            let d2 = dx * dx + dy * dy;
            if d2 < best_sq {
                best_sq = d2;
            }
        }
        if best_sq.is_finite() {
            best_sq.sqrt()
        } else {
            f64::INFINITY
        }
    }

    /// Check if any stored point `(px, py, ptag)` violates pair-specific separation.
    /// `pair_seps` maps `(tag, ptag) -> (sep, sep_sq)` with default `(default_sep, default_sep_sq)`.
    #[allow(clippy::too_many_arguments)]
    pub fn has_within_tagged(
        &self,
        x: f64,
        y: f64,
        tag: u32,
        default_sep: f64,
        default_sep_sq: f64,
        max_sep: f64,
        pair_seps: &[(u32, f64, f64)],
    ) -> bool {
        if self.all.is_empty() {
            return false;
        }
        let lookup = |ptag: u32| -> (f64, f64) {
            for &(t, s, sq) in pair_seps {
                if t == ptag {
                    return (s, sq);
                }
            }
            (default_sep, default_sep_sq)
        };
        let _ = tag;
        if !(x.is_finite() && y.is_finite() && max_sep.is_finite()) {
            return self.all.iter().any(|&(px, py, ptag)| {
                let (s, sq) = lookup(ptag);
                dist_lt(x - px, y - py, s, sq)
            });
        }
        for &(px, py, ptag) in &self.overflow {
            let (s, sq) = lookup(ptag);
            if dist_lt(x - px, y - py, s, sq) {
                return true;
            }
        }
        let gx = (x / self.cell_mm).floor() as i64;
        let gy = (y / self.cell_mm).floor() as i64;
        let span = (max_sep / self.cell_mm).ceil().max(1.0) as i64;
        for dx_c in -span..=span {
            for dy_c in -span..=span {
                if let Some(bucket) = self.cells.get(&(gx + dx_c, gy + dy_c)) {
                    for &(px, py, ptag) in bucket {
                        let (s, sq) = lookup(ptag);
                        if dist_lt(x - px, y - py, s, sq) {
                            return true;
                        }
                    }
                }
            }
        }
        false
    }

    #[allow(clippy::too_many_arguments)]
    pub fn all_ge_tagged(
        &self,
        x: f64,
        y: f64,
        tag: u32,
        default_sep: f64,
        default_sep_sq: f64,
        max_sep: f64,
        pair_seps: &[(u32, f64, f64)],
    ) -> bool {
        if self.all.is_empty() {
            return true;
        }
        let lookup = |ptag: u32| -> (f64, f64) {
            for &(t, s, sq) in pair_seps {
                if t == ptag {
                    return (s, sq);
                }
            }
            (default_sep, default_sep_sq)
        };
        let _ = tag;
        if !(x.is_finite() && y.is_finite() && max_sep.is_finite()) {
            return self.all.iter().all(|&(px, py, ptag)| {
                let (s, sq) = lookup(ptag);
                dist_ge(x - px, y - py, s, sq)
            });
        }
        for &(px, py, ptag) in &self.overflow {
            let (s, sq) = lookup(ptag);
            if !dist_ge(x - px, y - py, s, sq) {
                return false;
            }
        }
        let gx = (x / self.cell_mm).floor() as i64;
        let gy = (y / self.cell_mm).floor() as i64;
        let span = (max_sep / self.cell_mm).ceil().max(1.0) as i64;
        for dx_c in -span..=span {
            for dy_c in -span..=span {
                if let Some(bucket) = self.cells.get(&(gx + dx_c, gy + dy_c)) {
                    for &(px, py, ptag) in bucket {
                        let (s, sq) = lookup(ptag);
                        if !dist_ge(x - px, y - py, s, sq) {
                            return false;
                        }
                    }
                }
            }
        }
        true
    }
}

#[inline]
fn midpoint_safe(a: f64, b: f64) -> f64 {
    let s = a + b;
    if s.is_finite() {
        0.5 * s
    } else {
        0.5 * a + 0.5 * b
    }
}

/// Recover orthogonal axis-aligned fixture/furniture rectangles from raw line segments.
/// Exact parity with `cyelec.ingest.arch_symbols._extract_axis_rectangles`.
pub fn extract_axis_rectangles(
    segs: &[(f64, f64, f64, f64)],
    tol_mm: f64,
) -> Vec<(f64, f64, f64, f64)> {
    if tol_mm.is_nan() || tol_mm < 0.0 {
        return Vec::new();
    }

    let mut horz: Vec<(f64, f64, f64)> = Vec::new();
    let mut vert: Vec<(f64, f64, f64)> = Vec::new();
    for &(x0, y0, x1, y1) in segs {
        let dx = (x1 - x0).abs();
        let dy = (y1 - y0).abs();
        if dx >= 120.0 && dy <= 15.0 {
            horz.push((midpoint_safe(y0, y1), x0.min(x1), x0.max(x1)));
        } else if dy >= 120.0 && dx <= 15.0 {
            vert.push((midpoint_safe(x0, x1), y0.min(y1), y0.max(y1)));
        }
    }

    if horz.len() < 2 || vert.len() < 2 || horz.len() > 250 || vert.len() > 250 {
        return Vec::new();
    }

    let mut rects: Vec<(f64, f64, f64, f64)> = Vec::new();
    let mut seen: HashSet<(i64, i64, i64, i64)> = HashSet::new();

    if tol_mm.is_infinite() {
        for i in 0..horz.len() {
            let (y1, xa0, xa1) = horz[i];
            for &(y2, xb0, xb1) in &horz[(i + 1)..] {
                let h = (y2 - y1).abs();
                if !(120.0..=3500.0).contains(&h) {
                    continue;
                }
                if (xa0 - xb0).abs() > tol_mm || (xa1 - xb1).abs() > tol_mm {
                    continue;
                }
                let (lo_y, hi_y) = if y1 < y2 { (y1, y2) } else { (y2, y1) };
                let lo_x = midpoint_safe(xa0, xb0);
                let hi_x = midpoint_safe(xa1, xb1);
                let w = hi_x - lo_x;
                if !(120.0..=4500.0).contains(&w) {
                    continue;
                }
                if !(lo_x.is_finite() && hi_x.is_finite() && lo_y.is_finite() && hi_y.is_finite()) {
                    continue;
                }
                let has_left = vert.iter().any(|&(vx, vy0, vy1)| {
                    (vx - lo_x).abs() <= tol_mm && vy0 <= lo_y + tol_mm && vy1 >= hi_y - tol_mm
                });
                if !has_left {
                    continue;
                }
                let has_right = vert.iter().any(|&(vx, vy0, vy1)| {
                    (vx - hi_x).abs() <= tol_mm && vy0 <= lo_y + tol_mm && vy1 >= hi_y - tol_mm
                });
                if !has_right {
                    continue;
                }
                let key = (
                    round_i64(lo_x / 60.0),
                    round_i64(lo_y / 60.0),
                    round_i64(hi_x / 60.0),
                    round_i64(hi_y / 60.0),
                );
                if seen.insert(key) {
                    rects.push((lo_x, lo_y, hi_x, hi_y));
                    if rects.len() >= 60 {
                        return rects;
                    }
                }
            }
        }
        return rects;
    }

    let mut vert_sorted: Vec<(f64, f64, f64)> =
        vert.into_iter().filter(|v| v.0.is_finite()).collect();
    if vert_sorted.is_empty() {
        return Vec::new();
    }
    vert_sorted.sort_by(|a, b| a.0.total_cmp(&b.0));
    let vert_xs: Vec<f64> = vert_sorted.iter().map(|v| v.0).collect();

    let finite_h_indices: Vec<usize> = horz
        .iter()
        .enumerate()
        .filter_map(|(i, &(y, x0, x1))| {
            if y.is_finite() && x0.is_finite() && x1.is_finite() {
                Some(i)
            } else {
                None
            }
        })
        .collect();
    if finite_h_indices.len() < 2 {
        return Vec::new();
    }

    let min_x = finite_h_indices
        .iter()
        .map(|&i| horz[i].1)
        .fold(f64::INFINITY, f64::min);
    let max_x = finite_h_indices
        .iter()
        .map(|&i| horz[i].2)
        .fold(f64::NEG_INFINITY, f64::max);
    let span_x = max_x - min_x;
    let cell = tol_mm.max(1.0) * 1.05;
    let use_grid = span_x.is_finite() && (span_x / cell) <= 1e12;

    let mut buckets: HashMap<(i64, i64), Vec<usize>> = HashMap::new();
    let mut h_bins: HashMap<usize, (i64, i64)> = HashMap::new();
    let mut horz_by_x0_idx: Vec<usize> = Vec::new();
    let mut horz_by_x0_vals: Vec<f64> = Vec::new();

    if use_grid {
        for &i in &finite_h_indices {
            let (_, x0, x1) = horz[i];
            let bk = (
                ((x0 - min_x) / cell).floor() as i64,
                ((x1 - min_x) / cell).floor() as i64,
            );
            h_bins.insert(i, bk);
            buckets.entry(bk).or_default().push(i);
        }
    } else {
        horz_by_x0_idx = finite_h_indices.clone();
        horz_by_x0_idx.sort_by(|&a, &b| horz[a].1.total_cmp(&horz[b].1));
        horz_by_x0_vals = horz_by_x0_idx.iter().map(|&i| horz[i].1).collect();
    }

    let ulp_pad = |center: f64| -> f64 {
        let base = center.abs().max(tol_mm).max(1.0);
        tol_mm + (base.next_up() - base) * 4.0
    };

    let has_vert_near = |target_x: f64, lo_y: f64, hi_y: f64| -> bool {
        let pad = ulp_pad(target_x);
        let lo_bound = target_x - pad;
        let hi_bound = target_x + pad;
        let lo_idx = vert_xs.partition_point(|&v| v < lo_bound);
        let hi_idx = vert_xs.partition_point(|&v| v <= hi_bound);
        for &(vx, vy0, vy1) in &vert_sorted[lo_idx..hi_idx] {
            if (vx - target_x).abs() <= tol_mm && vy0 <= lo_y + tol_mm && vy1 >= hi_y - tol_mm {
                return true;
            }
        }
        false
    };

    for &i in &finite_h_indices {
        let (y1, xa0, xa1) = horz[i];
        let mut candidates: Vec<usize> = Vec::new();
        if use_grid {
            let (bx0, bx1) = h_bins[&i];
            for &(dx_b, dy_b) in &NEIGHBOR_OFFSETS_3X3 {
                if let Some(members) = buckets.get(&(bx0 + dx_b, bx1 + dy_b)) {
                    for &j in members {
                        if j > i {
                            candidates.push(j);
                        }
                    }
                }
            }
        } else {
            let pad = ulp_pad(xa0);
            let lo_idx = horz_by_x0_vals.partition_point(|&v| v < xa0 - pad);
            let hi_idx = horz_by_x0_vals.partition_point(|&v| v <= xa0 + pad);
            for &j in &horz_by_x0_idx[lo_idx..hi_idx] {
                if j > i {
                    candidates.push(j);
                }
            }
        }
        candidates.sort_unstable();

        for j in candidates {
            let (y2, xb0, xb1) = horz[j];
            let h = (y2 - y1).abs();
            if !(120.0..=3500.0).contains(&h) {
                continue;
            }
            if (xa0 - xb0).abs() > tol_mm || (xa1 - xb1).abs() > tol_mm {
                continue;
            }
            let (lo_y, hi_y) = if y1 < y2 { (y1, y2) } else { (y2, y1) };
            let lo_x = midpoint_safe(xa0, xb0);
            let hi_x = midpoint_safe(xa1, xb1);
            let w = hi_x - lo_x;
            if !(120.0..=4500.0).contains(&w) {
                continue;
            }
            if !(lo_x.is_finite() && hi_x.is_finite() && lo_y.is_finite() && hi_y.is_finite()) {
                continue;
            }
            if !has_vert_near(lo_x, lo_y, hi_y) || !has_vert_near(hi_x, lo_y, hi_y) {
                continue;
            }
            let key = (
                round_i64(lo_x / 60.0),
                round_i64(lo_y / 60.0),
                round_i64(hi_x / 60.0),
                round_i64(hi_y / 60.0),
            );
            if seen.insert(key) {
                rects.push((lo_x, lo_y, hi_x, hi_y));
                if rects.len() >= 60 {
                    return rects;
                }
            }
        }
    }

    rects
}

fn flush_rafter_chain(
    chain: &[usize],
    rafters: &[Vec<usize>],
    items: &[(usize, f64, f64, f64)],
    visited: &mut [bool],
    drop_indices: &mut HashSet<usize>,
    min_rafters: usize,
) {
    if chain.len() < min_rafters {
        return;
    }
    for &r_i in &chain[1..chain.len() - 1] {
        for &j in &rafters[r_i] {
            drop_indices.insert(items[j].0);
            visited[j] = true;
        }
    }
}

fn strip_rafter_bucket(
    items: &[(usize, f64, f64, f64)],
    drop_indices: &mut HashSet<usize>,
    min_rafters: usize,
    min_spacing_mm: f64,
    max_spacing_mm: f64,
) {
    let n_items = items.len();
    let t_min = items.iter().map(|it| it.2).fold(f64::INFINITY, f64::min);
    let t_max = items.iter().map(|it| it.2).fold(f64::NEG_INFINITY, f64::max);
    let t_span = t_max - t_min;
    let use_grid = t_span.is_finite() && (t_span / RAFTER_T_CELL_MM) <= 1e12;

    let mut bins: HashMap<(i64, i64), Vec<usize>> = HashMap::new();
    let mut item_bins: Vec<(i64, i64)> = Vec::new();
    let mut by_t_idx: Vec<usize> = Vec::new();
    let mut by_t_vals: Vec<f64> = Vec::new();

    if use_grid {
        item_bins.reserve(n_items);
        for (j, &(_, _, tj, lnj)) in items.iter().enumerate() {
            let bk = (
                ((tj - t_min) / RAFTER_T_CELL_MM).floor() as i64,
                (lnj.ln() / RAFTER_LOG_LEN_CELL).floor() as i64,
            );
            item_bins.push(bk);
            bins.entry(bk).or_default().push(j);
        }
    } else {
        by_t_idx = (0..n_items).collect();
        by_t_idx.sort_by(|&a, &b| items[a].2.total_cmp(&items[b].2));
        by_t_vals = by_t_idx.iter().map(|&j| items[j].2).collect();
    }

    let mut visited = vec![false; n_items];
    let mut seen_seeds: HashSet<(u64, u64)> = HashSet::new();

    for i in 0..n_items {
        if visited[i] {
            continue;
        }
        let (_, _, t0, ln0) = items[i];
        let seed = (t0.to_bits(), ln0.to_bits());
        if !seen_seeds.insert(seed) {
            continue;
        }

        let mut grp: Vec<usize> = Vec::new();
        if use_grid {
            let (tb, lb) = item_bins[i];
            for &(dt, dl) in &NEIGHBOR_OFFSETS_3X3 {
                if let Some(members) = bins.get(&(tb + dt, lb + dl)) {
                    for &j in members {
                        let ratio = items[j].3 / ln0;
                        if (items[j].2 - t0).abs() <= 180.0 && (0.90..=1.10).contains(&ratio) {
                            grp.push(j);
                        }
                    }
                }
            }
        } else {
            let scale = t0.abs().max(180.0).max(1.0);
            let ulp = (f64::from_bits(scale.to_bits() + 1) - scale).abs();
            let pad_t = 180.0 + ulp * 4.0;
            let lo_t = by_t_vals.partition_point(|&v| v < t0 - pad_t);
            let hi_t = by_t_vals.partition_point(|&v| v <= t0 + pad_t);
            for &j in &by_t_idx[lo_t..hi_t] {
                let ratio = items[j].3 / ln0;
                if (items[j].2 - t0).abs() <= 180.0 && (0.90..=1.10).contains(&ratio) {
                    grp.push(j);
                }
            }
        }

        if grp.len() < min_rafters {
            continue;
        }
        grp.sort_by(|&a, &b| items[a].1.total_cmp(&items[b].1).then_with(|| a.cmp(&b)));

        let mut rafters: Vec<Vec<usize>> = Vec::new();
        let mut cur_rafter: Vec<usize> = vec![grp[0]];
        for &j in &grp[1..] {
            let last = *cur_rafter.last().unwrap_or(&j);
            if items[j].1 - items[last].1 <= 130.0 {
                cur_rafter.push(j);
            } else {
                rafters.push(cur_rafter);
                cur_rafter = vec![j];
            }
        }
        rafters.push(cur_rafter);
        if rafters.len() < min_rafters {
            continue;
        }

        let centers: Vec<f64> = rafters
            .iter()
            .map(|r| r.iter().map(|&j| items[j].1).sum::<f64>() / (r.len() as f64))
            .collect();
        let mut chain: Vec<usize> = vec![0];
        for ri in 1..rafters.len() {
            let last_ri = *chain.last().unwrap_or(&0);
            let gap = centers[ri] - centers[last_ri];
            if gap >= min_spacing_mm && gap <= max_spacing_mm {
                chain.push(ri);
            } else {
                flush_rafter_chain(
                    &chain,
                    &rafters,
                    items,
                    &mut visited,
                    drop_indices,
                    min_rafters,
                );
                chain = vec![ri];
            }
        }
        flush_rafter_chain(
            &chain,
            &rafters,
            items,
            &mut visited,
            drop_indices,
            min_rafters,
        );
    }
}

/// Detect interior periodic parallel pergola/canopy rafters and return sorted indices to DROP.
/// Exact parity with `cyelec.ingest.arch_room_geometry.strip_interior_pergola_rafters`.
pub fn strip_interior_pergola_rafters_dropped(
    lines: &[(f64, f64, f64, f64)],
    min_rafters: usize,
    min_spacing_mm: f64,
    max_spacing_mm: f64,
) -> Vec<usize> {
    if lines.len() < min_rafters {
        return Vec::new();
    }

    let mut by_bucket: HashMap<i64, Vec<(usize, f64, f64, f64)>> = HashMap::new();
    for (idx, &(x0, y0, x1, y1)) in lines.iter().enumerate() {
        if !(x0.is_finite() && y0.is_finite() && x1.is_finite() && y1.is_finite()) {
            continue;
        }
        let dx = x1 - x0;
        let dy = y1 - y0;
        let ln = dx.hypot(dy);
        if !ln.is_finite() || ln < 500.0 {
            continue;
        }
        let ang = dy.atan2(dx).to_degrees().rem_euclid(180.0);
        let bucket = (round_i64(ang / 3.0)).rem_euclid(60);
        let ux = dx / ln;
        let uy = dy / ln;
        let mx = 0.5 * (x0 + x1);
        let my = 0.5 * (y0 + y1);
        let nx = -uy;
        let ny = ux;
        let n_val = mx * nx + my * ny;
        let t_val = mx * ux + my * uy;
        if !(n_val.is_finite() && t_val.is_finite()) {
            continue;
        }
        by_bucket
            .entry(bucket)
            .or_default()
            .push((idx, n_val, t_val, ln));
    }

    let mut drop_indices: HashSet<usize> = HashSet::new();
    let mut keys: Vec<i64> = by_bucket.keys().copied().collect();
    keys.sort_unstable();
    for k in keys {
        if let Some(items) = by_bucket.get(&k) {
            if items.len() < min_rafters {
                continue;
            }
            strip_rafter_bucket(
                items,
                &mut drop_indices,
                min_rafters,
                min_spacing_mm,
                max_spacing_mm,
            );
        }
    }

    let mut dropped: Vec<usize> = drop_indices.into_iter().collect();
    dropped.sort_unstable();
    dropped
}

/// Spatial hash index for browser interactive CAD OSNAP & smart wall orientation (shared w/ WASM).
pub struct FloorSpatialIndex {
    walls: Vec<(f64, f64, f64, f64)>,
    seg_grid: HashMap<(i32, i32), Vec<usize>>,
    inv_cell: f64,
    rooms_xy: Vec<f64>,
    room_offsets: Vec<u32>,
    room_bounds: Vec<(f64, f64, f64, f64)>,
    devices: Vec<(f64, f64)>,
}

impl FloorSpatialIndex {
    /// Construct from flat `walls` `[x1, y1, x2, y2, ...]`, `room_xy` `[x0, y0, ...]`,
    /// `room_offsets` (in vertex counts, length = num_rooms + 1), and `cell_size_mm`.
    pub fn new(walls: &[f64], room_xy: &[f64], room_offsets: &[u32], cell_size_mm: f64) -> Self {
        let cell = if cell_size_mm > 0.0 {
            cell_size_mm
        } else {
            1000.0
        };
        let inv_cell = 1.0 / cell;
        let n_walls = walls.len() / 4;
        let mut wall_vec = Vec::with_capacity(n_walls);
        let mut seg_grid: HashMap<(i32, i32), Vec<usize>> = HashMap::new();

        for i in 0..n_walls {
            let x1 = walls[i * 4];
            let y1 = walls[i * 4 + 1];
            let x2 = walls[i * 4 + 2];
            let y2 = walls[i * 4 + 3];
            wall_vec.push((x1, y1, x2, y2));
            let min_cx = (x1.min(x2) * inv_cell).floor() as i32;
            let max_cx = (x1.max(x2) * inv_cell).floor() as i32;
            let min_cy = (y1.min(y2) * inv_cell).floor() as i32;
            let max_cy = (y1.max(y2) * inv_cell).floor() as i32;
            for cx in min_cx..=max_cx {
                for cy in min_cy..=max_cy {
                    seg_grid.entry((cx, cy)).or_default().push(i);
                }
            }
        }

        let num_rooms = room_offsets.len().saturating_sub(1);
        let mut room_bounds = Vec::with_capacity(num_rooms);
        for r in 0..num_rooms {
            let s = (room_offsets[r] as usize) * 2;
            let e = (room_offsets[r + 1] as usize) * 2;
            if e > s && e <= room_xy.len() {
                room_bounds.push(polygon_bbox(&room_xy[s..e]));
            } else {
                room_bounds.push((0.0, 0.0, 0.0, 0.0));
            }
        }

        Self {
            walls: wall_vec,
            seg_grid,
            inv_cell,
            rooms_xy: room_xy.to_vec(),
            room_offsets: room_offsets.to_vec(),
            room_bounds,
            devices: Vec::new(),
        }
    }

    pub fn set_devices(&mut self, dev_xy: &[f64]) {
        let n = dev_xy.len() / 2;
        self.devices.clear();
        self.devices.reserve(n);
        for i in 0..n {
            self.devices.push((dev_xy[i * 2], dev_xy[i * 2 + 1]));
        }
    }

    /// Resolve raw cursor coordinate through Ortho -> OSNAP (END/MID/WALL/ALIGN) -> Grid Snap.
    ///
    /// Writes 6 f64 values into `out`:
    /// `[x_mm, y_mm, kind_code, guide_x_mm_or_nan, guide_y_mm_or_nan, ortho_code]`
    /// - `flags`: bit0=osnap, bit1=snap, bit2=ortho, bit3=has_anchor
    /// - `kind_code`: 0=none, 1=grid, 2=wall, 3=mid, 4=end, 5=align
    /// - `ortho_code`: 0=none, 1=h, 2=v
    #[allow(clippy::too_many_arguments)]
    pub fn resolve_snap(
        &self,
        raw_x: f64,
        raw_y: f64,
        flags: u32,
        grid_step_mm: f64,
        anchor_x: f64,
        anchor_y: f64,
        tol_mm: f64,
        out: &mut [f64],
    ) {
        if out.len() < 6 {
            return;
        }
        let osnap = (flags & 1) != 0;
        let snap = (flags & 2) != 0;
        let ortho_req = (flags & 4) != 0;
        let has_anchor = (flags & 8) != 0;

        let mut x = raw_x;
        let mut y = raw_y;
        let mut ortho_code: f64 = 0.0;
        if ortho_req && has_anchor {
            if (raw_x - anchor_x).abs() >= (raw_y - anchor_y).abs() {
                y = anchor_y;
                ortho_code = 1.0;
            } else {
                x = anchor_x;
                ortho_code = 2.0;
            }
        }

        // Priority 1: Wall Endpoint -> Wall Midpoint -> Wall Edge
        if osnap && ortho_code == 0.0 && !self.walls.is_empty() {
            let r_cells = (((tol_mm + 200.0) * self.inv_cell).ceil() as i32).max(1);
            let cx0 = (x * self.inv_cell).floor() as i32;
            let cy0 = (y * self.inv_cell).floor() as i32;
            let mut seen: HashSet<usize> = HashSet::new();

            let end_tol_sq = (tol_mm * 0.9) * (tol_mm * 0.9);
            let mid_tol_sq = (tol_mm * 0.85) * (tol_mm * 0.85);
            let wall_tol_sq = (tol_mm * 0.85) * (tol_mm * 0.85);

            let mut best_end: Option<(f64, f64, f64)> = None;
            let mut best_mid: Option<(f64, f64, f64)> = None;
            let mut best_wall: Option<(f64, f64, f64)> = None;

            for cx in (cx0 - r_cells)..=(cx0 + r_cells) {
                for cy in (cy0 - r_cells)..=(cy0 + r_cells) {
                    if let Some(bucket) = self.seg_grid.get(&(cx, cy)) {
                        for &idx in bucket {
                            if !seen.insert(idx) {
                                continue;
                            }
                            let (x1, y1, x2, y2) = self.walls[idx];
                            let d1_sq = (x - x1) * (x - x1) + (y - y1) * (y - y1);
                            if d1_sq <= end_tol_sq
                                && best_end.is_none_or(|b| d1_sq < b.2)
                            {
                                best_end = Some((x1, y1, d1_sq));
                            }
                            let d2_sq = (x - x2) * (x - x2) + (y - y2) * (y - y2);
                            if d2_sq <= end_tol_sq
                                && best_end.is_none_or(|b| d2_sq < b.2)
                            {
                                best_end = Some((x2, y2, d2_sq));
                            }
                            let mx = 0.5 * (x1 + x2);
                            let my = 0.5 * (y1 + y2);
                            let dm_sq = (x - mx) * (x - mx) + (y - my) * (y - my);
                            if dm_sq <= mid_tol_sq
                                && best_mid.is_none_or(|b| dm_sq < b.2)
                            {
                                best_mid = Some((mx, my, dm_sq));
                            }
                            let (pw_sq, px, py) = project_point_to_segment_sq(x, y, x1, y1, x2, y2);
                            if pw_sq <= wall_tol_sq
                                && best_wall.is_none_or(|b| pw_sq < b.2)
                            {
                                best_wall = Some((px, py, pw_sq));
                            }
                        }
                    }
                }
            }

            if let Some((bx, by, _)) = best_end {
                out[0] = js_round(bx);
                out[1] = js_round(by);
                out[2] = 4.0;
                out[3] = f64::NAN;
                out[4] = f64::NAN;
                out[5] = 0.0;
                return;
            }
            if let Some((bx, by, _)) = best_mid {
                out[0] = js_round(bx);
                out[1] = js_round(by);
                out[2] = 3.0;
                out[3] = f64::NAN;
                out[4] = f64::NAN;
                out[5] = 0.0;
                return;
            }
            if let Some((bx, by, _)) = best_wall {
                out[0] = js_round(bx);
                out[1] = js_round(by);
                out[2] = 2.0;
                out[3] = f64::NAN;
                out[4] = f64::NAN;
                out[5] = 0.0;
                return;
            }
        }

        let snap_step = |val: f64| -> f64 { js_round(val / grid_step_mm) * grid_step_mm };

        // Priority 2: Smart Device X/Y Alignment Guides
        if osnap && !self.devices.is_empty() {
            let align_tol = (tol_mm * 0.65).min(140.0);
            let mut best_gx: Option<(f64, f64)> = None;
            let mut best_gy: Option<(f64, f64)> = None;
            for &(dx_pt, dy_pt) in &self.devices {
                let dx = (x - dx_pt).abs();
                let dy = (y - dy_pt).abs();
                if dx <= align_tol
                    && ortho_code != 2.0
                    && best_gx.is_none_or(|b| dx < b.1)
                {
                    best_gx = Some((dx_pt, dx));
                }
                if dy <= align_tol
                    && ortho_code != 1.0
                    && best_gy.is_none_or(|b| dy < b.1)
                {
                    best_gy = Some((dy_pt, dy));
                }
            }
            if best_gx.is_some() || best_gy.is_some() {
                let gx = if let Some((v, _)) = best_gx {
                    js_round(v)
                } else if snap && grid_step_mm > 0.0 {
                    snap_step(x)
                } else {
                    js_round(x)
                };
                let gy = if let Some((v, _)) = best_gy {
                    js_round(v)
                } else if snap && grid_step_mm > 0.0 {
                    snap_step(y)
                } else {
                    js_round(y)
                };
                out[0] = if ortho_code == 2.0 && has_anchor {
                    js_round(anchor_x)
                } else {
                    gx
                };
                out[1] = if ortho_code == 1.0 && has_anchor {
                    js_round(anchor_y)
                } else {
                    gy
                };
                out[2] = 5.0;
                out[3] = best_gx.map_or(f64::NAN, |(v, _)| js_round(v));
                out[4] = best_gy.map_or(f64::NAN, |(v, _)| js_round(v));
                out[5] = ortho_code;
                return;
            }
        }

        // Priority 3: Metric Grid Snap
        if snap && grid_step_mm > 0.0 {
            out[0] = if ortho_code == 2.0 && has_anchor {
                js_round(anchor_x)
            } else {
                snap_step(x)
            };
            out[1] = if ortho_code == 1.0 && has_anchor {
                js_round(anchor_y)
            } else {
                snap_step(y)
            };
            out[2] = 1.0;
            out[3] = f64::NAN;
            out[4] = f64::NAN;
            out[5] = ortho_code;
            return;
        }

        out[0] = js_round(x);
        out[1] = js_round(y);
        out[2] = 0.0;
        out[3] = f64::NAN;
        out[4] = f64::NAN;
        out[5] = ortho_code;
    }

    /// Compute smart inward/outward wall angle (degrees, normalized [0, 360)) for `(px, py)`.
    pub fn smart_wall_angle(&self, px: f64, py: f64, fallback_deg: f64) -> f64 {
        let num_rooms = self.room_offsets.len().saturating_sub(1);
        for r in 0..num_rooms {
            let (minx, miny, maxx, maxy) = self.room_bounds[r];
            if px >= minx && px <= maxx && py >= miny && py <= maxy {
                let s = (self.room_offsets[r] as usize) * 2;
                let e = (self.room_offsets[r + 1] as usize) * 2;
                if e > s && e <= self.rooms_xy.len() {
                    let rpoly = &self.rooms_xy[s..e];
                    if point_covers_polygon(px, py, rpoly) {
                        return local_wall_angle_for_poly(rpoly, px, py, true);
                    }
                }
            }
        }
        if num_rooms > 0 {
            return compute_smart_wall_angle_deg(px, py, None, &self.rooms_xy, &self.room_offsets);
        }
        if !self.walls.is_empty() {
            let mut best_sq = f64::INFINITY;
            let mut best_ang = fallback_deg;
            for &(x1, y1, x2, y2) in &self.walls {
                let (d2, _, _) = project_point_to_segment_sq(px, py, x1, y1, x2, y2);
                if d2 < best_sq {
                    best_sq = d2;
                    let ang = (y2 - y1).atan2(x2 - x1).to_degrees().rem_euclid(360.0);
                    best_ang = round_1dp(ang);
                }
            }
            return best_ang;
        }
        fallback_deg.rem_euclid(360.0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_round_ties_even() {
        assert_eq!(round_1dp(2.25), 2.2);
        assert_eq!(round_1dp(2.35), 2.4);
        assert_eq!(round_1dp(-0.0), 0.0);
    }

    #[test]
    fn test_orient_edge_inward_ccw_and_cw() {
        // 4000x3000 CCW room: bottom edge (0,0)->(4000,0) has left normal +Y (inward) -> angle 0.0
        let ccw = [0.0, 0.0, 4000.0, 0.0, 4000.0, 3000.0, 0.0, 3000.0];
        assert_eq!(
            orient_edge_inward(0.0, 0.0, 4000.0, 0.0, &ccw, 2000.0, 1500.0, true),
            0.0
        );
        // Reversed edge (4000,0)->(0,0) must flip to 0.0 so left normal still faces +Y inward
        assert_eq!(
            orient_edge_inward(4000.0, 0.0, 0.0, 0.0, &ccw, 2000.0, 1500.0, true),
            0.0
        );
        // Outward facing flips 180 deg
        assert_eq!(
            orient_edge_inward(0.0, 0.0, 4000.0, 0.0, &ccw, 2000.0, 1500.0, false),
            180.0
        );
    }

    #[test]
    fn test_extract_axis_rectangles() {
        let segs = vec![
            (0.0, 0.0, 1000.0, 0.0),
            (0.0, 600.0, 1000.0, 600.0),
            (0.0, 0.0, 0.0, 600.0),
            (1000.0, 0.0, 1000.0, 600.0),
        ];
        let rects = extract_axis_rectangles(&segs, 45.0);
        assert_eq!(rects.len(), 1);
        assert_eq!(rects[0], (0.0, 0.0, 1000.0, 600.0));
    }

    #[test]
    fn test_pergola_rafters_strip_interior_only() {
        // 5 parallel 2000 mm lines spaced 500 mm apart: keep 0 and 4, drop 1, 2, 3
        let lines: Vec<(f64, f64, f64, f64)> = (0..5)
            .map(|i| (0.0, (i as f64) * 500.0, 2000.0, (i as f64) * 500.0))
            .collect();
        let dropped = strip_interior_pergola_rafters_dropped(&lines, 4, 300.0, 900.0);
        assert_eq!(dropped, vec![1, 2, 3]);
    }

    #[test]
    fn test_floor_spatial_index_snap_and_angle() {
        let walls = [0.0, 0.0, 4000.0, 0.0, 4000.0, 0.0, 4000.0, 3000.0];
        let room = [0.0, 0.0, 4000.0, 0.0, 4000.0, 3000.0, 0.0, 3000.0];
        let offsets = [0u32, 4u32];
        let mut idx = FloorSpatialIndex::new(&walls, &room, &offsets, 1000.0);
        idx.set_devices(&[1000.0, 500.0]);
        let mut out = [0.0; 6];
        // Near endpoint (0,0)
        idx.resolve_snap(15.0, 10.0, 1 | 2, 50.0, 0.0, 0.0, 220.0, &mut out);
        assert_eq!(out[0], 0.0);
        assert_eq!(out[1], 0.0);
        assert_eq!(out[2], 4.0); // END
        assert_eq!(idx.smart_wall_angle(2000.0, 100.0, 0.0), 0.0);
    }
}
