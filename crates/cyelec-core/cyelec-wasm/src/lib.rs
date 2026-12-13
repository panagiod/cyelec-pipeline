//! WebAssembly (`wasm32-unknown-unknown`) bindings for `cyelec_geom::FloorSpatialIndex`.

use cyelec_geom::FloorSpatialIndex as InnerIndex;
use wasm_bindgen::prelude::*;

/// Browser-side 2D spatial hash index for 60 fps CAD OSNAP & smart wall orientation.
#[wasm_bindgen]
pub struct FloorSpatialIndex {
    inner: InnerIndex,
}

#[wasm_bindgen]
impl FloorSpatialIndex {
    #[wasm_bindgen(constructor)]
    pub fn new(walls: &[f64], room_xy: &[f64], room_offsets: &[u32], cell_size_mm: f64) -> Self {
        Self {
            inner: InnerIndex::new(walls, room_xy, room_offsets, cell_size_mm),
        }
    }

    pub fn set_devices(&mut self, dev_xy: &[f64]) {
        self.inner.set_devices(dev_xy);
    }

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
        self.inner.resolve_snap(
            raw_x,
            raw_y,
            flags,
            grid_step_mm,
            anchor_x,
            anchor_y,
            tol_mm,
            out,
        );
    }

    pub fn smart_wall_angle(&self, px: f64, py: f64, fallback_deg: f64) -> f64 {
        self.inner.smart_wall_angle(px, py, fallback_deg)
    }
}
