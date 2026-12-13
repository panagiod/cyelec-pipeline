/* tslint:disable */
/* eslint-disable */
/**
 * Browser-side 2D spatial hash index for 60 fps CAD OSNAP & smart wall orientation.
 */
export class FloorSpatialIndex {
  free(): void;
  set_devices(dev_xy: Float64Array): void;
  resolve_snap(raw_x: number, raw_y: number, flags: number, grid_step_mm: number, anchor_x: number, anchor_y: number, tol_mm: number, out: Float64Array): void;
  smart_wall_angle(px: number, py: number, fallback_deg: number): number;
  constructor(walls: Float64Array, room_xy: Float64Array, room_offsets: Uint32Array, cell_size_mm: number);
}

export type InitInput = RequestInfo | URL | Response | BufferSource | WebAssembly.Module;

export interface InitOutput {
  readonly memory: WebAssembly.Memory;
  readonly __wbg_floorspatialindex_free: (a: number, b: number) => void;
  readonly floorspatialindex_new: (a: number, b: number, c: number, d: number, e: number, f: number, g: number) => number;
  readonly floorspatialindex_resolve_snap: (a: number, b: number, c: number, d: number, e: number, f: number, g: number, h: number, i: number, j: number, k: number) => void;
  readonly floorspatialindex_set_devices: (a: number, b: number, c: number) => void;
  readonly floorspatialindex_smart_wall_angle: (a: number, b: number, c: number, d: number) => number;
  readonly __wbindgen_export_0: (a: number, b: number) => number;
}

export type SyncInitInput = BufferSource | WebAssembly.Module;
/**
* Instantiates the given `module`, which can either be bytes or
* a precompiled `WebAssembly.Module`.
*
* @param {{ module: SyncInitInput }} module - Passing `SyncInitInput` directly is deprecated.
*
* @returns {InitOutput}
*/
export function initSync(module: { module: SyncInitInput } | SyncInitInput): InitOutput;

/**
* If `module_or_path` is {RequestInfo} or {URL}, makes a request and
* for everything else, calls `WebAssembly.instantiate` directly.
*
* @param {{ module_or_path: InitInput | Promise<InitInput> }} module_or_path - Passing `InitInput` directly is deprecated.
*
* @returns {Promise<InitOutput>}
*/
export default function __wbg_init (module_or_path?: { module_or_path: InitInput | Promise<InitInput> } | InitInput | Promise<InitInput>): Promise<InitOutput>;
