# map-render: src/render/ port map

REPO = /tmp/teseo-blood/viejo ; all paths below are under REPO/src/render/ unless said otherwise.
Method: read-only source analysis. Line counts come from a script (spikes/map-render/count.py, units.py): 53610 production, 21202 test lines, every production file in exactly one unit.
Nothing was built or run (neither Rust nor Blood). Dispatch, triggers and file headers were read; signatures, constants, sorts, libm calls and parallel call sites were extracted by script; many large function bodies (coverage Work, stroke.rs, hatch internals, pyramid render/tiled, mesh accel/tiles, nest eval/area) were only sampled. Claims about their internals come from module docs and need checking while porting.

## 0. Port order

1. exact-geometry, exact-stroke, exact-core + exact-paint (needs stream_image::materialize_exact, font::outline, shading, function, soft_mask, pool).
2. raster-coverage, raster-strips, raster-accum.
3. fast-glyphs-rects, fast-stroke.
4. fast-compositing + fast-draw + fast-paint (one cycle through BandWorker: agree the types first).
5. fast-plan-dispatch with every optional recognizer stubbed to "declines".
6. Required pieces the general path cannot do without: knockout (in unit 5), stream-image materialize, nest.
7. Accelerations, any order except: stream after subpixel; layers after density/shrink/hatch/mandelbrot/mesh; pyramid after memo.

Rule for running with an acceleration missing: every recognizer returns Option (None = declines) or Result<Option> (Ok(None) = declines, Err = page error). A stub returning None is always valid and yields a correct page, but NOT necessarily the same bytes (see the table). Two exceptions can turn a page into an error when missing: memo (deep repeated groups exceed OP_BUDGET) and nest (babel-like pages fail with MOSAIC_MESSAGE).

## 1. Call graph

bin/teseo.rs draw_page (per page, wrapped in catch_unwind):
- Fast mode: content::render_page_streaming(doc,&page,&view)? ; on None: build_scene_for(doc,&page,&view) then render::render.
- Exact mode: build_scene_for then render::render.
- Warnings (scene.warnings()) go to stderr. teseo::warm_up(side) calls render::fast::warm_up (glyph tables). visor/src/tiles.rs also calls render::render.

content::render_page_streaming:
- needs builder.raw_flate_contents(page), else None
- total compressed >= MIN_SHRINK_STREAM_BYTES (4 MB) and annotations::adds_ink -> None
- total >= MIN_STREAMING_BYTES (32 MB) -> fast::render_streaming
- else total >= 4 MB -> fast::render_shrink_streaming
- else None

fast::render_streaming: if page.group is None and dots::render is Some -> done; else stream::render_streaming.

render::render (mod.rs): Mode::Exact{samples,seed} -> exact::render ; Mode::Fast (default) -> fast::render.

fast::render, in this exact order (first that accepts wins):
1. scene.validate()? ; zero width/height -> empty image; page_to_pixel not invertible -> white page
2. knockout::needed -> exact::render with 64 samples, seed 0 (REQUIRED, not an acceleration)
3. stream_image::recognize (root.ops[0] is a Flate image; root has no group/bbox; no clip/smask; Normal; alpha 1; axis aligned): only op -> render_alone; else render_layer + plan::prepare(rest) + render_bands with that base
4. stream_image::materialize (REQUIRED: decodes Flate images, applies memory caps and reductions)
5. density::recognize
6. shrink::recognize().and_then(render)
7. hatch::recognize_and_render (only if root is all strokes)
8. mandelbrot::try_render (Some(Err) propagates)
9. nest::Model::build non-empty -> plan::prepare_with + band::render_bands (skips 10-13)
10. memo::recognize
11. mesh::try_render
12. layers::render
13. subpixel::try_prepare -> render_simple
14. plan::prepare(BAND_HEIGHT=16); if subpixel::eligible -> subpixel::render; else tune_small_page (band::is_small_page -> plan.small, relayout to 32 rows); band::render_bands

fast::render_timed is a different, shorter dispatch used only by examples/ benches. fast::render_over(scene,view,base) paints on an existing image (stream tail); requires all states Normal and no knockout. backdrop() converts u8 to f32 as v/255.

## 2. (a) Exact mode
Units exact-geometry, exact-stroke, exact-core, exact-paint. render_internal: validate, stream_image::materialize_exact (lives in the fast tree; EXACT_LIMIT 1<<30), prepare all shapes (FillShape, StrokeShape, glyph outlines via font::outline, MeshShape, BoxIndex for nodes with > 16 ops), then pool::parallel_map over rows. No accelerations that change bytes: occlusion, BoxIndex and sparse/dense tiling are tested bit-identical and can be left out at first. It is the correctness oracle for the fast path (ADR 0005 in docs/adr/), but the fast path's bytes differ from it within tolerance, so it cannot prove the fast port byte-for-byte; only the Rust binary can.

## 3. (b) General fast path (draws any scene)
scene -> plan::prepare_with (validate meshes, node weights, glyph boxes, function batches, expand to Step list, compute boxes, lay out 16-row bands) -> band::render_bands (each worker runs band steps in order on an f32 premultiplied RGBA layer stack) -> canvas::band_to_rgb ((rgba + white).clamp(0,1)*255).round().

These are PART OF THE BYTES of the general path, not optional, even though they look like optimizations:
- colour batching (batch_prepare / batch_prepare_ink): coverage of consecutive marks with the same colour, alpha and blend (compared with to_bits) is summed and composited once at flush
- multi-colour batch with a 1/8-pixel claim grid and 2x2 quadrant ink (flush_batch overlap formula)
- tiny fills of at most 4x4 px through tiny::polygon_coverage
- tiny glyph area grids (cells 2/4/8) and labels when scale < LABEL_MAX 0.15
- rect_stroke grid strokes
- composite_normal_spans (can differ in the last f32 bit from Layer::composite with a fractional clip)
- accum rasterizer for paths with >= MIN_LINES 12 lines (falls back to exact strips)
- detect_axis_rect -> fill_rect
- FLATTEN_TOLERANCE 0.08; coverage quantization (c*65535+0.5) as u16, alpha = u16 as f32 / 65535.0
- shade_smooth blocks, samples_once, nest

## 4. (c) Optional accelerations

"Same bytes" means: identical to what the general path would produce. "Approx" means different bytes, within tolerance of exact mode (mean <= 1, p99 <= 8 in validos_tests and layers tests). Because the goal is byte identity with Rust Teseo, every "Approx" row has to be ported eventually WITH IDENTICAL TRIGGER CONDITIONS; a looser or stricter trigger also changes bytes.

| acceleration | trigger (summary) | when it declines | bytes |
|---|---|---|---|
| coverage_cache | a path/matrix/region/rule seen a second time | rasterize normally | same (full key compared) |
| glyph, clip, mask, vertex, colour caches | always | n/a | same |
| adaptive serial/parallel | small page | n/a | same |
| thread parallelism everywhere | threads > 1 | serial | same (designed and tested thread independent) |
| exact occlusion, BoxIndex, sparse tiling | exact mode | plain loop | same |
| dots | raws >= 32 MB, page.group None, first 64 KB has >= 200 segments, sides <= 1<<14, only opaque round-cap stroke operators | None -> stream | approx (8x8 bitmask samples) |
| stream | >= 32 MB, fits_streaming (no page group, invertible, sides <= u16::MAX); after 4 blocks >= 1000 ops | None -> content builds the full Scene | draws with subpixel::StreamBands: approx vs band path; direct reader vs general reader byte-identical (tests) |
| shrink streaming | 4..32 MB content, clip prefix | None -> full Scene | approx |
| stream_image reduction | first root op is an axis-aligned opaque Flate image | falls to materialize | approx when it reduces |
| density | one opaque NonZero fill, >= 4096 needles, <= 4M px, base <= 0.5 px, width ratio <= 0.1, dominance <= 0.4, sample check passes | None | approx (arena ref_ovillo model) |
| shrink | >= 256 clips, only plain fills + clips | None, also on edge/memory caps during render | approx |
| hatch | all strokes in <= 3 parallel families of subpixel-period dashes | None | approx (centre model, Fourier, or legacy subrows) |
| mandelbrot | one function shading recognised as the Mandelbrot loop (<= 8 forms) | None | approx / own model: treat as differs (tests compare with its scalar loop, not with the general path) |
| nest (REQUIRED in practice) | tilings whose cells contain child tilings | None per fill -> paint_tiling_cells; babel then errors | approx (area average, arena ref_babel) |
| memo: pyramid | repeated isolated groups, pyramid eligible | layered, textures or decline | approx (lod) or point estimator (96 samples, seed 0) |
| memo: layered / textures | repeated non-root isolated non-knockout groups with bbox, effective repeats >= 2 | None | approx (adaptive sampling) |
| mesh accel | page of only shadings and groups, budget 20_000, has a shade | None | approx (visibility buffers) |
| layers | root >= 2 ops, no bbox, not isolated/knockout; up to 4 plain ops peeled below/above a recognisable core | Ok(None) | as its core: approx |
| subpixel | 1 node, >= 20000 ops, plain states, RGB paints, only fill/stroke/glyphs | band path | approx (4x4 subcells, 10 bit, dithered) |
| knockout (REQUIRED) | any knockout group | n/a | exact evaluator, 64 samples |

## 5. Determinism, floats and Blood shape (cross-cutting)

- libm: production code calls hypot, atan2, acos, cos, sin, asin, exp, ln, powf, powi, sqrt. Blood's std.math has its own atan2/hypot/exp; for byte identity call the system libm through FFI. powi in Rust is an LLVM intrinsic (repeated multiplication for constant exponents): replicate the multiplication order, do not call pow. Float powi with a variable exponent is in pyramid/lod.rs:1133 and pyramid/plan.rs:651 (compiler-rt uses binary exponentiation: reproduce that order).
- mul_add: only memo/pyramid/lod.rs and lod/texel.rs (src/sys.rs F4: fused vfmaq on aarch64, unfused a*b+self elsewhere). F4 min/max are vminnmq/vmaxnmq (minNum semantics). Rust never fuses a*b+c by itself; check that Blood's backend does not either (LLVM fp-contract must be off).
- f32 vs f64: geometry in f64; glyph/flatten edges stored f32 relative to an origin then translated in f64; compositing in f32; exact mode composites each sample in f32 and sums out*255 in f64. Keep every cast where it is.
- Float->int: Blood to_*() truncates and saturates, NaN->0, same as Rust `as` (skills/blood/references/language.md). round() is half away from zero; rem_euclid and total_cmp need exact equivalents.
- sort_unstable tie order changes float sums: fast/coverage.rs:1700 (sort_unstable_by_key on key_dir & !DIR_BIT, n <= 128; radix above is stable) and coverage.rs ~2040/~2252 (events by column, then f64 accumulation). Port Rust's small-slice insertion sort and, for larger inputs, its unstable sort, or prove ties cannot occur. From memory (rust-src is not installed here, verify): sort_unstable uses a stable insertion sort up to 20 elements, then ipnsort. Shrink crossing sorts are also tie sensitive (see unit shrink). Every other sort must be checked for the same issue (stable sorts need a stable Blood sort).
- HashMap iteration order is random in Rust, so no output depends on it.
- Integer overflow: release Rust wraps silently; Blood traps and aborts the process. Explicit wrapping_* (sample hashes) must become wrapping ops; any hidden wrap becomes a crash, which is at least visible.
- No catch_unwind in Blood: per-page panic isolation (bin) and the thread-death protocols (stream AbortOnPanic, mandelbrot Steps, hatch Gate) have no direct equivalent. Panics become aborts: decide process-per-page or accept.
- Env vars that change behaviour: TESEO_NO_DIRECT (stream), TESEO_MEMO_SAMPLES, TESEO_MEMO_SEED, TESEO_TILE (mesh).
- Error strings are Spanish and reach the protocol's error lines; copy them byte for byte (BUDGET_MESSAGE, MOSAIC_MESSAGE, "ciclo en el grafo de nodos", ...).
- Recursion: up to 300 nested nodes in exact and plan (tests three_hundred_nested_*); worker stacks of 64 MB in stream. Set Blood thread stack sizes explicitly.
- Sample positions (exact and pyramid point estimator): samples==1 -> pixel centre; else y = row + frac((s+0.5)/n + hash_unit(hash_ry(row,seed))), x = col + frac(reverse_bits(s)/2^32 + hash_unit(hash_rx(row,col,seed))). splitmix64 constants 0x9E3779B97F4A7C15, 0xBF58476D1CE4E5B9, 0x94D049BB133111EB; hash_ry key = seed*0x9E3779B97F4A7C15 + row*0xD1B54A32D192ED03 + 0x243F6A8885A308D3 (all wrapping).

## 6. How to prove byte identity
- Unit tests in Rust mostly build Scenes in code and compare with tolerance, or compare two Rust variants. They transfer as tests but do not prove identity with Rust.
- The proof: a Rust-side scene dumper (or page renderer) as oracle, and cmp of PPM output from target/release/teseo against the Blood binary over the corpora in /tmp/teseo-blood/arena/pdf-arena/out* (read only), at several widths and with 1 and N threads. To isolate a unit, a debug hook that serializes a Scene + View would let Blood render the same Scene before the Blood parser exists. Such a hook does not exist today (examples/scene_stats.rs only reports stats).
- Per rasterizer (units 5-7, 11): differential harness printing spans (x, y, len, alpha u16) for random paths from a fixed PRNG, run in both languages.


## 7. Units


## Unit 1: exact-geometry  [medium]

Files: blend.rs, exact/geometry.rs, exact/geometry/fill.rs, exact/geometry/index.rs, exact/geometry/mesh.rs, exact/geometry/path.rs
Production lines: 1354. Test lines: 1691 (test files: exact/geometry/tests.rs)

Depends on: src/geom, src/scene (Segment, FillRule, Blend), src/shading (MeshVertex, VertexSource), src/error, exact-stroke (StrokeShape type only)

blend.rs holds the 16 PDF blend modes in f32; every fast path calls it, so port it first and keep operation order.
Model: a sample series is Run{origin,dir,t:&[f64]}; affine maps keep lines so only origin/dir change. FillShape, StrokeShape and MeshShape answer cover(run, scratch) by clearing/setting bits per sample.
FLATTEN_FRACTION 2e-6 of the bbox diagonal (hypot), depth <= 40. BoxIndex: LEAF_SIZE 8; select_nth_unstable only shapes the tree (candidates are sorted afterwards), so any selection algorithm works.
Blood shape: FillShape::new takes `impl IntoIterator` segments; Run borrows a slice (lifetime); Scratch is a reusable per-thread buffer passed by &mut.


Proof: exact/geometry/tests.rs (random fills, strokes, folded meshes against brute force); then exact-mode output cmp at samples 1, 4 and 64.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: LEAF_SIZE=8, BASE_BLOCK=2, FLATTEN_FRACTION=2e-6, MAX_FLATTEN_DEPTH=40
statics: []
libm: {'hypot': 1}
sorts:
   exact/geometry/index.rs:255 entries.select_nth_unstable_by(mid, |a, b| {
   exact/geometry/index.rs:259 entries.select_nth_unstable_by(mid, |a, b| {
parallel: []
other: {}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::Point', 'crate::geom::{Matrix, Point}', 'crate::geom::{Point, Rect}', 'crate::scene', 'crate::scene::Blend', 'crate::scene::Segment', 'crate::scene::{FillRule, Segment}', 'crate::shading', 'crate::shading::{MeshVertex, VertexSource}', 'fill::FillShape', 'index::BoxIndex', 'mesh::MeshShape', 'stroke::StrokeShape', 'super::index::BoxIndex', 'super::path::{flatten_cubic_points, flatten_tolerance, path_bbox}', 'super::{Run, Scratch}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/blend.rs
```rust
pub fn blend(mode: Blend, backdrop: [f32; 3], source: [f32; 3]) -> [f32; 3]
pub fn lum(c: [f32; 3]) -> f32
```
// src/render/exact/geometry.rs
```rust
pub struct Run<'a> { pub origin: Point, pub dir: Point, pub t: &'a [f64], }
[impl<'a> Run<'a>] pub fn point(&self, i: usize) -> Point
[impl<'a> Run<'a>] pub fn transform(&self, m: &Matrix) -> Run<'a>
[impl<'a> Run<'a>] pub fn slice(&self, range: Range<usize>) -> Run<'a>
pub struct Scratch {  }
pub(crate) fn dot(a: Point, b: Point) -> f64
pub(crate) fn cross(a: Point, b: Point) -> f64
```
// src/render/exact/geometry/fill.rs
```rust
pub struct FillShape {  }
[impl FillShape] pub fn new(segments: impl Iterator<Item = Segment>) -> Result<Self, Error>
[impl FillShape] pub fn cover(&self, run: &Run<'_>, rule: FillRule, scratch: &mut Scratch, out: &mut Vec<Range<usize>>)
```
// src/render/exact/geometry/index.rs
```rust
pub struct BoxIndex {  }
[impl BoxIndex] pub fn new(boxes: &[Rect]) -> Self
[impl BoxIndex] pub fn query(&self, origin: Point, dir: Point, t_min: f64, t_max: f64, mut visit: impl FnMut(usize))
pub(crate) fn line_hits_rect(ox: f64, oy: f64, dx: f64, dy: f64, inv_dx: f64, inv_dy: f64, use_inv_x: bool, use_inv_y: bool, t_min: f64, t_max: f64, rect: &Rect) -> bool
```
// src/render/exact/geometry/mesh.rs
```rust
pub struct MeshShape {  }
[impl MeshShape] pub fn new<V: VertexSource + ?Sized>(columns: u32, rows: u32, vertices: &V) -> Result<Self, Error>
[impl MeshShape] pub fn color<V: VertexSource + ?Sized>(&self, vertices: &V, run: &Run<'_>, scratch: &mut Scratch, out: &mut [Option<[f32; 3]>])
```
// src/render/exact/geometry/path.rs
```rust
pub(crate) const FLATTEN_FRACTION: f64 = 2e-6;
pub(crate) fn path_bbox(segments: &[Segment]) -> Option<Rect>
pub(crate) fn flatten_tolerance(bbox: Option<Rect>) -> f64
pub(crate) fn flatten_cubic_points(p0: Point, c1: Point, c2: Point, p3: Point, tolerance: f64, out: &mut Vec<Point>)
```


## Unit 2: exact-stroke  [hard]

Files: exact/geometry/stroke.rs, exact/geometry/stroke/cut.rs, exact/hairline.rs
Production lines: 2138. Test lines: 245 (inline test modules)

Depends on: exact-geometry, src/scene (StrokeStyle, LineCap, LineJoin, PathId, StrokeId), src/geom, src/sys (grid_cells2)

StrokeShape is a set of primitives (quads, triangles, discs) in path space with a BoxIndex; dashes are expanded (stroke/cut.rs cuts each dash out of the path and strokes it as an open subpath, used for zero width and zero-length round/square dashes). MAX_CUT 4_000_000.
hairline.rs: HairlineCache = Mutex<HashMap<HairlineKey, Arc<..>>> with MAX_PRIMITIVES 1_000_000; get(key, build closure). Cache only, not bytes.
sys::grid_cells2 is a SIMD helper in src/sys.rs (needs a Blood SIMD or scalar twin with identical results; the scalar fallback in sys.rs is the reference).
Stable sort_by with total_cmp: use a stable sort.


Proof: exact/geometry/tests.rs stroke_matches_point_model_random; stroke.rs point_grid_matches_direct_cover; hairline.rs two_threads_share_one_shape; exact-mode cmp on pages with dashes, miter limits, zero width.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_CUT=4_000_000, MAX_PRIMITIVES=1_000_000
statics: []
libm: {'hypot': 3}
sorts:
   exact/geometry/stroke.rs:697 rotated.sort_by(|x, y| x.0.total_cmp(&y.0));
   exact/geometry/stroke.rs:716 starts.sort_by(|x, y| x.total_cmp(y));
   exact/geometry/stroke.rs:717 ends.sort_by(|x, y| x.total_cmp(y));
   exact/geometry/stroke.rs:723 dots.sort_by(f64::total_cmp);
   exact/geometry/stroke.rs:1431 intervals.sort_unstable_by(|a, b| a.0.total_cmp(&b.0).then(a.1.total_cmp(&b.1)));
   exact/geometry/stroke/cut.rs:119 ranges.sort_by(|x, y| x.0.total_cmp(&y.0).then(x.1.total_cmp(&y.1)));
   exact/geometry/stroke/cut.rs:149 arcs.sort_by(f64::total_cmp);
parallel: []
other: {'sys::grid_cells2': 1, 'HashMap': 2, 'Arc': 6, 'Mutex': 2}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::Point', 'crate::geom::{Matrix, Point, Rect}', 'crate::geom::{Matrix, Point}', 'crate::scene', 'crate::scene::StrokeStyle', 'crate::scene::{LineCap, LineJoin, Segment, StrokeStyle}', 'crate::scene::{PathId, StrokeId}', 'crate::sys::grid_cells2', 'super::geometry::StrokeShape', 'super::index::BoxIndex', 'super::path::{flatten_cubic_points, flatten_tolerance, path_bbox}', 'super::{DashPattern, Geometry, LineCap, Primitive, RawPiece, RawSubpath, add_cap, index_primitives,solid_primitives, zero_dot,}', 'super::{Run, Scratch, cross, dot}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/exact/geometry/stroke.rs
```rust
pub struct StrokeShape {  }
[impl StrokeShape] pub fn new(segments: impl Iterator<Item = Segment>, style: &StrokeStyle) -> Result<Self, Error>
[impl StrokeShape] pub fn new_with_tolerance(segments: impl Iterator<Item = Segment>, style: &StrokeStyle, tolerance: f64) -> Result<Self, Error>
[impl StrokeShape] pub(crate) fn primitive_count(&self) -> usize
[impl StrokeShape] pub fn new_hairline(segments: impl Iterator<Item = Segment>, style: &StrokeStyle, to_space: &Matrix, max_cut: usize) -> Result<Self, Error>
[impl StrokeShape] pub(crate) fn bounds(&self) -> Option<Rect>
[impl StrokeShape] pub(crate) fn point_covered(&self, run: &Run<'_>, scratch: &mut Scratch, out: &mut Vec<Range<usize>>) -> bool
[impl StrokeShape] pub(crate) fn point_covered_many(&self, points: &[crate::geom::Point], origins: &[crate::geom::Point], dir: crate::geom::Point, xs: &[f64], mask: [u64; 2], scratch: &mut Scratch, out: &mut Vec<Range<usize>>) -> [u64; 2]
[impl StrokeShape] pub(crate) fn point_covered_all(&self, points: &[crate::geom::Point], origins: &[crate::geom::Point], dir: crate::geom::Point, xs: &[f64], scratch: &mut Scratch, out: &mut Vec<Range<usize>>) -> [u64; 2]
[impl StrokeShape] pub fn cover(&self, run: &Run<'_>, scratch: &mut Scratch, out: &mut Vec<Range<usize>>)
```
// src/render/exact/geometry/stroke/cut.rs
```rust
pub(super) const MAX_CUT: u128 = 4_000_000;
pub(super) fn build(subpaths: &[RawSubpath], pattern: Option<&DashPattern>, r: f64, style: &StrokeStyle, map: &Matrix, mut budget: u128) -> Result<Geometry, Error>
```
// src/render/exact/hairline.rs
```rust
pub(super) type HairlineKey = (PathId, StrokeId, [u64; 4]);
pub(super) struct HairlineCache {  }
[impl HairlineCache] pub(super) fn get(&self, key: HairlineKey, build: impl FnOnce(usize) -> Result<StrokeShape, Error>) -> Result<Arc<StrokeShape>, Error>
```


## Unit 3: exact-core  [medium]

Files: exact.rs (lines 1-1364)
Production lines: 1361. Test lines: 3 (inline test modules)

Depends on: exact-geometry, exact-stroke, exact-paint, stream-image (materialize_exact), src/scene, src/font (outline), src/pool, src/image, src/view, src/error

render -> render_internal: materialize_exact, prepare (per PathId FillShape only if used, stroke shapes, glyph outlines, mesh shapes, BoxIndex when a node has > 16 ops), then pool::parallel_map per image row. Each sample composites in f32; the pixel sums out*255 in f64; final avg.round().clamp(0,255) as u8. MAX_DEPTH 300.
Shared state: thread_local WORKER (RefCell<Worker> scratch buffers), static NEXT_PREPARED AtomicU64 that tags the prepared page so a worker knows its caches are stale; HairlineCache.
Blood: replace thread_local with a per-worker context passed in; RefCell disappears. Renderer borrows Scene and prepared shapes immutably across threads.
Occlusion (skip ops under an opaque cover) and sparse tiling are optional (tested bit-identical).


Proof: exact.rs tests (hand blend values, fractional coverage, occlusion_is_bit_identical, tiling_dense_and_sparse_paths_are_bit_identical, thread_count_does_not_change_image, three_hundred_nested_*).


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_DEPTH=300, DEVICE_BYTE_SCALE=255.0
statics: ['exact.rs:103 thread_local! {', 'exact.rs:104 static WORKER: RefCell<Worker> = RefCell::new(Worker::default());', 'exact.rs:514 static NEXT_PREPARED: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);']
libm: {}
sorts:
   exact.rs:900 candidates.sort_unstable();
parallel: ['pool::parallel_map@exact.rs:93']
other: {'HashMap': 8, 'Arc': 2, 'AtomicU64': 2}
uses: ['crate::error::Error', 'crate::font', 'crate::geom', 'crate::geom::{Matrix, Point, Rect}', 'crate::image::Image', 'crate::pool', 'crate::render::Mode::Exact', 'crate::render::Mode::Fast', 'crate::render::Options', 'crate::render::blend', 'crate::render::fast::stream_image::materialize_exact', 'crate::scene::{Blend, ClipId, FillRule, GlyphId, ImageId, Node, NodeId, Op, Paint, PaintId, PathId, RunId,Scene, ShadingId, StateId, StrokeId,}', 'crate::shading::ShadingKind', 'crate::view::View', 'geometry::{BoxIndex, FillShape, MeshShape, Run, Scratch, StrokeShape}', 'hairline::{HairlineCache, HairlineKey}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/exact.rs
```rust
pub fn render(scene: &Scene, view: &View, options: &Options) -> Result<Image, Error>
```


## Unit 4: exact-paint  [medium]

Files: exact.rs (lines 1365-end), exact/knockout.rs
Production lines: 1318. Test lines: 2194 (test files: exact/knockout/tests.rs)

Depends on: exact-core, exact-geometry, src/scene, src/geom, src/shading, src/function, src/soft_mask

Second half of exact.rs: eval_op_in_node, eval_glyphs, eval_shape, solid, tiling (MAX_INDEX 2^53 guards cell indices), shade, image, child. knockout.rs: each element composes against the group's initial backdrop and replaces previous ones by shape (0/1 per sample); a nested group is one element whose shape is the union (counts touched samples).
These are `impl Renderer` blocks sharing Canvas, OpCtx, StateInfo, Worker with exact-core: the two units must agree the types first.


Proof: exact.rs tests (pattern_steps_*, non_isolated_group_*), exact/knockout/tests.rs; exact-mode cmp on knockout and tiling pages.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_INDEX=9_007_199_254_740_992.0
statics: []
libm: {}
sorts:
parallel: []
other: {}
uses: ['crate::error::Error', 'crate::geom::Matrix', 'crate::scene', 'crate::scene::{Blend, Group, NodeId, Op, ShadingId}', 'super::{Canvas, OpCtx, Renderer, StateInfo, Worker, filter_active}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/exact/knockout.rs
```rust
[impl Canvas] pub(super) fn start_knockout(&mut self)
[impl Canvas] pub(super) fn touch(&mut self, index: usize)
[impl Canvas] pub(super) fn takes(&self, alpha: f32) -> bool
[impl Renderer<'_>] pub(super) fn shaped(&self, canvas_depth: usize) -> bool
[impl Renderer<'_>] pub(super) fn reject_shaped_tiling(&self, canvas_depth: usize) -> Result<(), Error>
[impl Renderer<'_>] pub(super) fn shaped_shade(&self, canvas_depth: usize, shading: ShadingId, state: &StateInfo) -> Result<bool, Error>
[impl Renderer<'_>] pub(super) fn eval_shaped_group(&mut self, ctx: OpCtx<'_, '_>, node: NodeId, to_node: &Matrix, group: Group, state: &StateInfo) -> Result<(), Error>
```


## Unit 5: raster-coverage  [medium]

Files: fast/coverage.rs (lines 1-829), fast/flatten.rs
Production lines: 1183. Test lines: 130 (inline test modules)

Depends on: src/geom, src/scene (PathRef, Segment, FillRule)

All positions are f64 in device pixels; only after clipping and subtracting the region origin are they cast to f32 (flatten.rs). FLATTEN_TOLERANCE 0.08 (hypot in the subdivision test). Alpha is u16: (c*65535+0.5) as u16, read back as a/65535.0 f32. Coverage owns Vec<Span> + alpha data; Rasterizer owns reusable edge buffers (one per worker).


Proof: coverage.rs tests (axis_rect_matches_product, *_match_exact_*) plus span dumps compared with Rust.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: FULL_ALPHA=65_535, FULL=u32::MAX, DIR_BIT=1 << 31, MODERATE_INCIDENCES=8192, CUT_MAX_ACTIVE=4096, CUT_MAX_BREAKS=1024, CUT_BUDGET=600_000, FALLBACK_STRIPS=16, FINE_FALLBACK_STRIPS=128, TINY_FALLBACK_STRIPS=128, TINY_EDGE_SPAN=1.0 / 32.0, TINY_ACTIVE_MIN=64, RADIX_BITS=12, RADIX_BUCKETS=1 << RADIX_BITS, RADIX_PASSES=2, KEY_SCALE=((1u64 << (RADIX_BITS * RADIX_PASSES)) -, FLATTEN_TOLERANCE=0.08
statics: []
libm: {'hypot': 2}
sorts:
parallel: []
other: {}
uses: ['crate::geom', 'crate::geom::{Matrix, Point}', 'crate::scene', 'crate::scene::FillRule', 'crate::scene::{PathRef, Segment}', 'super::flatten::clip_line_raw', 'super::flatten::{Line, Region}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/coverage.rs
```rust
pub const FULL_ALPHA: u16 = 65_535;
pub struct Span { pub y: u32, pub x: u32, pub len: u32, pub alpha: u32, }
[impl Span] pub const FULL: u32 = u32::MAX;
[impl Span] pub fn is_full(&self) -> bool
pub struct Coverage { pub spans: Vec<Span>, pub alphas: Vec<u16>, }
[impl Coverage] pub fn new() -> Self
[impl Coverage] pub fn clear(&mut self)
[impl Coverage] pub fn is_empty(&self) -> bool
[impl Coverage] pub(super) fn mark(&self) -> (usize, usize)
[impl Coverage] pub(super) fn rewind(&mut self, mark: (usize, usize))
[impl Coverage] pub(super) fn append_shifted(&mut self, other: &Coverage, dy: u32)
[impl Coverage] pub fn spans(&self) -> &[Span]
[impl Coverage] pub fn alphas(&self) -> &[u16]
[impl Coverage] pub fn rows(&self) -> Rows<'_>
[impl Coverage] pub fn alpha_of(&self, span: &Span, offset: u32) -> u16
[impl Coverage] pub(super) fn push_full(&mut self, y: u32, x: u32, len: u32)
[impl Coverage] pub(super) fn push_alpha(&mut self, y: u32, x: u32, alpha: u16)
[impl Coverage] pub(super) fn push_alpha_repeat(&mut self, y: u32, x: u32, len: u32, alpha: u16)
pub struct Row<'a> { pub y: u32, pub spans: &'a [Span], }
pub struct Rows<'a> {  }
pub struct Rasterizer { pub(super) accum: super::accum::Accum, }
[impl Rasterizer] pub fn new() -> Self
[impl Rasterizer] pub fn fill(&mut self, lines: &[Line], rule: FillRule, region: &Region, out: &mut Coverage)
[impl Rasterizer] pub fn fill_shape(&mut self, lines: &[Line], rule: FillRule, region: &Region, out: &mut Coverage)
```
// src/render/fast/flatten.rs
```rust
pub const FLATTEN_TOLERANCE: f64 = 0.08;
pub struct Line { pub x0: f32, pub y0: f32, pub x1: f32, pub y1: f32, }
pub struct Region { pub x0: i32, pub y0: i32, pub x1: i32, pub y1: i32, }
[impl Region] pub fn width(&self) -> i32
[impl Region] pub fn height(&self) -> i32
[impl Region] pub fn is_empty(&self) -> bool
pub fn flatten(path: PathRef<'_>, to_device: &Matrix, region: &Region, out: &mut Vec<Line>)
pub(crate) fn cubic_steps(p0: Point, c1: Point, c2: Point, p3: Point) -> usize
pub(crate) fn emit_clipped(p0: Point, p1: Point, region: &Region, out: &mut Vec<Line>)
pub(crate) fn clip_line_raw(ax: f64, ay: f64, bx: f64, by: f64, left: f64, top: f64, right: f64, bottom: f64, mut emit: impl FnMut(f64, f64, f64, f64))
```


## Unit 6: raster-strips  [hard]

Files: fast/coverage.rs (lines 830-end)
Production lines: 1779. Test lines: 1278 (inline test modules)

Depends on: raster-coverage

Sparse rows: exact strips cut at every edge crossing (CUT_MAX_ACTIVE 4096, CUT_MAX_BREAKS 1024, CUT_BUDGET 600_000, FALLBACK_STRIPS 16/128). Dense rows: the row is split into horizontal strips and signed area is accumulated per column from events.
Order matters: coverage.rs:1700 sorts lines by key_dir ignoring the direction bit (unstable for n <= 128, 2-pass 12-bit radix above); ~2040 and ~2252 sort events by column only and then add f64 deltas in that order (with an insertion-sort branch for small n). cut_breaks/breaks sort f64 values (ties are equal values, harmless).
No mul_add, no libm here.


Proof: coverage.rs tests (many_edges_big_rows, dense_figures_match_many_sample_reference, dense_budget_*) and span dumps versus Rust, including n just below and above 128 edges and many edges sharing a column.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: EPS=1e-4
statics: []
libm: {}
sorts:
   fast/coverage.rs:1379 cut_breaks.sort_unstable_by(|a, b| a.total_cmp(b));
   fast/coverage.rs:1487 breaks.sort_unstable_by(|a, b| a.total_cmp(b));
   fast/coverage.rs:1700 .sort_unstable_by_key(|line| line.key_dir & !DIR_BIT);
   fast/coverage.rs:2040 events.sort_unstable_by_key(|e| e.col);
   fast/coverage.rs:2252 events.sort_unstable_by_key(|e| e.col);
parallel: []
other: {}
uses: []
```


Signatures visible outside their file (pub, pub(crate), pub(super)):




## Unit 7: raster-accum  [medium]

Files: fast/accum.rs, fast/accum/cell.rs, fast/coverage_cache.rs
Production lines: 1216. Test lines: 568 (inline test modules)

Depends on: raster-coverage, raster-strips (exact strip fallback via dyn FnMut), src/scene (PathRef), src/geom

accum.rs: paths with >= MIN_LINES 12 lines deposit signed area per cell, row prefix sum gives coverage; a bitmask marks touched cells. Cells crossed by several contour pieces are solved exactly in accum/cell.rs; MAX_CELLS 1<<22; what does not fit returns to the strip rasterizer. SNAP 1e-4, EPS 1e-12, INTEGER_TOLERANCE 1e-3.
coverage_cache.rs: static STORE LazyLock<Mutex<Store>> (8 MB), try_lock only, stores on the second sighting, compares the whole key: a hit returns the same spans. Takes a closure that builds the coverage. Stub = call the closure.
Blood: the fallback is a `dyn FnMut`; use a flag result and let the caller run the fallback.


Proof: accum.rs tests (even-odd rings, repeated and overlapping contours, crossing edges), coverage_cache.rs tests, span dumps.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_CELLS=1 << 22, MIN_LINES=12, SNAP=1.0e-4, MAX_RUNS=4, MAX_ENTRIES=2048, ENTRY=1 << 31, CLOSED=1 << 30, MAX_DIRTY_RUNS=64, NONE=u32::MAX, MAX_LINES=16, EPS=1.0e-12, INTEGER_TOLERANCE=1.0e-3, MIN_POINTS=16, MAX_POINTS=1 << 13, MAX_BYTES=8 << 20, MAX_SEEN=1 << 16
statics: ['fast/coverage_cache.rs:128 static STORE: LazyLock<Mutex<Store>> = LazyLock::new(Mutex::default);']
libm: {}
sorts:
parallel: []
other: {'dyn FnMut': 1, 'HashMap': 2, 'HashSet': 2, 'Arc': 4, 'Mutex': 5}
uses: ['crate::geom::Matrix', 'crate::scene', 'crate::scene::FillRule', 'crate::scene::{FillRule, PathRef}', 'super::coverage::Coverage', 'super::flatten::Region', 'super::flatten::{Line, Region}', 'super::super::flatten::Line']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/accum.rs
```rust
pub(super) const MIN_LINES: usize = 12;
pub(super) struct Accum { pub(super) accepted: u64, pub(super) rejected: u64, pub(super) resolved: u64, pub(super) exact_rows: u64, }
pub(super) type ExactStrip<'a> = dyn FnMut(&[Line], FillRule, u32, u32, &mut Coverage) + 'a;
[impl Accum] pub(super) fn fill(&mut self, lines: &[Line], rule: FillRule, region: &Region, out: &mut Coverage, exact: &mut ExactStrip<'_>) -> bool
```
// src/render/fast/accum/cell.rs
```rust
pub(super) const MAX_LINES: usize = 16;
pub(super) fn coverage(lines: &[Line], runs: &[(u32, u32)], origin: (f64, f64), average: f32, rule: FillRule) -> Option<f32>
```
// src/render/fast/coverage_cache.rs
```rust
pub(super) fn coverage(path: PathRef<'_>, m: &Matrix, rule: FillRule, region: &Region, out: &mut Coverage, draw: impl FnOnce(&mut Coverage))
```


## Unit 8: fast-compositing  [medium]

Files: fast/canvas.rs, fast/clip.rs, fast/mask.rs, fast/tiling.rs, fast/band.rs, fast/adaptive.rs
Production lines: 2027. Test lines: 28 (inline test modules)

Depends on: exact-geometry (blend.rs), raster-coverage, raster-strips, raster-accum, fast-draw, fast-paint, fast-glyphs-rects (GlyphCache), fast-plan-dispatch (Plan, Step), nest (paint_nest), src/scene, src/soft_mask, src/pool, src/image

canvas.rs: f32 premultiplied RGBA Layer with own_alpha for non-isolated groups; band_to_rgb ((rgba+white).clamp(0,1)*255).round(). composite_normal_spans is a distinct code path from Layer::composite and can differ in the last bit: keep both.
band.rs: BandState per worker (layer stack, clip_cache max 8, mask_cache, glyph_cache, colour batch, base/ink_sub buffers, multi_cells); run_band: empty band without base -> white. render_bands: LAYER_BYTES 256 MB bounds the worker count; errors stored per band, first band's error returned. Small pages: band::is_small_page cost model + adaptive::choose_serial (three static AtomicU64 moving averages with wall-clock timing; bytes unaffected, stub with `false`).
clip.rs: chains resolved once per band (CLIP_NONE u32::MAX, CLIP_EMPTY u32::MAX-1). mask.rs: luminosity masks computed for the visible region only and reused by consecutive ops. tiling.rs: cells drawn in the same order as exact mode, one isolated layer per cell.
Blood: BandWorker<'a> borrows Plan and Scene; impl blocks spread over 8 files become free functions on a &mut BandWorker.


Proof: fast/tests.rs result_does_not_depend_on_threads_and_is_stable_across_bands; PPM cmp with Rust on pages with groups, masks, clips, tiling.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: CLIP_NONE=u32::MAX, CLIP_EMPTY=u32::MAX - 1, SMALL_PAGE_NS=3_500_000, COST_PER_POINT_NS=150, COST_PER_GLYPH_NS=700, COST_PER_PIXEL_MILLI_NS=1_500, LAYER_BYTES=256 << 20, REPROBE_EVERY=32
statics: ['fast/adaptive.rs:15 static PARALLEL_NS: AtomicU64 = AtomicU64::new(0);', 'fast/adaptive.rs:16 static SERIAL_NS: AtomicU64 = AtomicU64::new(0);', 'fast/adaptive.rs:17 static PAGES: AtomicU64 = AtomicU64::new(0);']
libm: {}
sorts:
parallel: ['pool::thread_count@fast/band.rs:710', 'pool::parallel_chunks@fast/band.rs:733', 'pool::thread_count@fast/adaptive.rs:24']
other: {'Arc': 16, 'Mutex': 7, 'AtomicU64': 7}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::Matrix', 'crate::geom::Point', 'crate::geom::Rect', 'crate::geom::{Matrix, Point, Rect}', 'crate::geom::{Matrix, Rect}', 'crate::image::Image', 'crate::pool', 'crate::render::blend::blend', 'crate::scene', 'crate::scene::Blend', 'crate::scene::NodeId', 'crate::scene::Op::Stroke', 'crate::scene::Paint::Rgb', 'crate::scene::Segment::Close', 'crate::scene::Segment::Cubic', 'crate::scene::Segment::Line', 'crate::scene::Segment::Move', 'crate::scene::{Blend, FillRule, NodeId, Op, PathRef, Scene}', 'crate::scene::{Blend, FillRule, Scene, TilingId}', 'crate::scene::{Clip, ClipId, FillRule, PathId, Scene, State}', 'crate::scene::{NodeId, SoftMask}', 'crate::soft_mask::MaskParams', 'crate::view::View', 'super::band::BandWorker', 'super::canvas::intersect', 'super::canvas::{Layer, intersect, pixel_box}', 'super::canvas::{Layer, intersect}', 'super::canvas::{intersect, pixel_box}', 'super::clip::{CLIP_NONE, ClipMask, ClipSource, ResolvedClip, append_state_clips}', 'super::clip::{ClipMask, flatten_rect_edges}', 'super::coverage::Coverage', 'super::coverage::{Coverage, Rasterizer}', 'super::coverage_cache', 'super::draw::{ClipInput, DrawCtx}', 'super::flatten::Region', 'super::flatten::{self, Line, Region}', 'super::glyphs::GlyphCache', 'super::mask::MaskData', 'super::mask::{MaskData, MaskKey}', 'super::plan::matrix_bits', 'super::plan::{GroupPlan, MAX_DEPTH, MaskPlan, Plan, Step, op_state}', 'super::plan::{MAX_CELLS, MOSAIC_MESSAGE, cells_over_interval}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/canvas.rs
```rust
pub(super) fn intersect(a: Region, b: Region) -> Region
pub(super) fn pixel_box(rect: crate::geom::Rect, width: u32, height: u32) -> Region
pub(super) struct Layer { pub rect: Region, pub rgba: Vec<f32>, pub own_alpha: Vec<f32>, pub track_own: bool, }
[impl Layer] pub fn width(&self) -> i32
[impl Layer] pub fn height(&self) -> i32
[impl Layer] pub fn pixels(&self) -> usize
[impl Layer] pub fn init_isolated(&mut self, rect: Region)
[impl Layer] pub fn init_non_isolated(&mut self, rect: Region, parent: &Layer)
[impl Layer] pub fn index_of(&self, x: i32, y: i32) -> usize
[impl Layer] pub fn contains(&self, x: i32, y: i32) -> bool
[impl Layer] pub fn composite(&mut self, x: i32, y: i32, color: [f32; 3], alpha: f32, mode: Blend)
[impl Layer] pub fn paint_opaque(&mut self, x: i32, y: i32, color: [f32; 3])
[impl Layer] pub fn paint_opaque_run(&mut self, x0: i32, y: i32, bytes: &[u8], lut: &[f32; 256]) -> bool
[impl Layer] pub fn composite_index(&mut self, idx: usize, color: [f32; 3], alpha: f32, mode: Blend)
pub(super) fn band_to_rgb(layer: &Layer, band_top: i32, width: usize, out: &mut [u8])
```
// src/render/fast/clip.rs
```rust
pub(super) const CLIP_NONE: u32 = u32::MAX;
pub(super) const CLIP_EMPTY: u32 = u32::MAX - 1;
pub(super) enum ClipSource { Path(PathId), Rect(Rect), }
pub(super) struct ResolvedClip { pub source: ClipSource, pub to_device: Matrix, pub rule: FillRule, }
pub(super) struct ClipLink { pub parent: u32, pub clip: ResolvedClip, pub bounds: Rect, }
pub(super) enum ClipMask { Full, Empty, Rect(Region), Mask { bounds: Region, cov: Arc<Vec<f32>>, }, Frac { bounds: Region, rect: [f64; 4], }, }
[impl ClipMask] pub fn is_empty(&self) -> bool
[impl ClipMask] pub fn bounds(&self, band: Region) -> Option<Region>
[impl ClipMask] pub fn alpha_at(&self, x: i32, row_abs: i32, band_top: i32, width: usize) -> f32
[impl ClipMask] pub fn frac_row(&self, row_abs: i32) -> Option<(Region, f32)>
pub(super) fn flatten_rect_edges(rect: &Rect, m: &Matrix, region: &Region, out: &mut Vec<Line>)
pub(super) fn append_state_clips(scene: &Scene, state: &State, node_to_device: &Matrix, out: &mut Vec<ResolvedClip>) -> bool
[impl BandWorker<'_>] pub(super) fn clip_mask_plan(&mut self, clip_id: u32) -> Result<ClipMask, Error>
[impl BandWorker<'_>] pub(super) fn clip_mask_direct(&mut self, clips: &[ResolvedClip]) -> Result<ClipMask, Error>
```
// src/render/fast/mask.rs
```rust
pub(super) struct MaskKey { pub node: NodeId, pub device: [u64; 6], pub in_cell: bool, pub params: usize, }
pub(super) struct MaskData { pub rect: Region, }
[impl MaskData] pub fn at(&self, col: i32, row_abs: i32) -> f32
[impl BandWorker<'_>] pub(super) fn mask_values(&mut self, mask: &SoftMask, node_to_device: &Matrix, in_cell: bool, depth: usize, needed: Region) -> Result<Arc<MaskData>, Error>
```
// src/render/fast/tiling.rs
```rust
pub(super) fn cell_offset(index: i64, step: f64) -> f64
[impl BandWorker<'_>] pub(super) fn paint_tiling_cells(&mut self, tiling_id: TilingId, shape_cov: Coverage, shape_region: Region, alpha_base: f32, blend: Blend, node_to_device: Matrix, depth: usize, clip: &ClipMask, mask: Option<&Arc<MaskData>>) -> Result<(), Error>
```
// src/render/fast/band.rs
```rust
pub(super) struct Batch { pub active: bool, pub multi: bool, pub subpixel_ink: bool, pub color: [f32; 3], pub alpha: f32, pub blend: Blend, pub buf: Vec<f32>, pub color_buf: Vec<f32>, pub f_sub: Vec<f32>, pub touched: Vec<u32>, }
[impl Batch] pub(super) fn ensure(&mut self, len: usize)
[impl Batch] pub(super) fn ensure_multi(&mut self, len: usize)
pub(super) struct BandState { pub stack: Vec<Layer>, pub free: Vec<Layer>, pub lines: Vec<Line>, pub rasterizer: Rasterizer, pub coverage: Coverage, pub clip_cache: Vec<(u32, ClipMask)>, pub mask_cache: Vec<(MaskKey, Arc<MaskData>)>, pub glyph_cache: GlyphCache, pub batch_points: Vec<crate::geom::Point>, pub batch_pixels: Vec<(i32, i32)>, pub batch_groups: Vec<(i32, i32, u32, u32)>, pub batch_results: Vec<Option<[f32; 3]>>, pub mesh_colors: Vec<[f32; 3]>, pub mesh_cover: Vec<u8>, pub cell_cov: Vec<u16>, pub batch: Batch, pub base: Vec<f32>, pub base_flag: Vec<u8>, pub ink_sub: Vec<f32>, pub base_ready: bool, pub multi_cells: Vec<u64>, pub multi_broken: bool, }
[impl BandState] pub(super) fn ensure_base(&mut self, pixels: usize)
[impl BandState] pub(super) fn fill_coverage(&mut self, path: PathRef<'_>, m: &Matrix, rule: FillRule, region: &Region)
pub(super) struct BandWorker<'a> { pub scene: &'a Scene, pub plan: &'a Plan, pub width: usize, pub height: usize, pub band_index: usize, pub band_top: i32, pub band_h: usize, pub band_region: Region, pub st: &'a mut BandState, }
[impl<'a> BandWorker<'a>] pub fn new(scene: &'a Scene, plan: &'a Plan, view: &'a View, band_index: usize, st: &'a mut BandState) -> Self
[impl<'a> BandWorker<'a>] pub fn top_rect(&self) -> Region
[impl<'a> BandWorker<'a>] pub fn push_group_plan(&mut self, gp: &GroupPlan)
[impl<'a> BandWorker<'a>] pub fn pop_group_plan(&mut self, gid: u32) -> Result<(), Error>
[impl<'a> BandWorker<'a>] pub(super) fn render_node_direct(&mut self, node_id: NodeId, node_to_device: Matrix, inherited: &[ResolvedClip], in_cell: bool, depth: usize, skip_bbox: bool) -> Result<(), Error>
pub(super) fn is_small_page(scene: &Scene, plan: &Plan) -> bool
pub(super) fn render_bands(scene: &Scene, plan: &Plan, view: &View, base: Option<&[f32]>) -> Result<Image, Error>
```
// src/render/fast/adaptive.rs
```rust
pub(super) fn choose_serial() -> bool
pub(super) fn record(serial: bool, took: Duration)
```


## Unit 9: fast-draw  [hard]

Files: fast/draw.rs, fast/tiny.rs
Production lines: 2036. Test lines: 372 (inline test modules)

Depends on: fast-compositing, raster-coverage, raster-strips, raster-accum, fast-glyphs-rects, fast-stroke, fast-paint, exact-geometry (blend.rs), src/scene

draw.rs decides for each step: batch (same colour/alpha/blend compared by to_bits; coverage summed, composited at flush), multi-colour batch with 1/8-px claim grid and 2x2 quadrant ink, detect_axis_rect, tiny <= 4x4 polygon_coverage, glyph grids/labels (LABEL_MAX 0.15), stroke expansion. The flush points (colour change, state change, overlap) decide bytes: keep the exact same conditions and order.
tiny.rs: analytic coverage of sub-pixel polygons in stack grids (const generic TinyPoly<N>: monomorphise by hand or use a fixed max size); asin in quarter_disk_rect.
Blood: DrawCtx/ClipInput borrow from BandWorker; closures used for span iteration.


Proof: tiny.rs tests (tiny_text_matches_exact_across_sizes_and_thresholds, tiny_polygons_match_exact, stroked_rectangles_*); PPM cmp on text pages at several zooms, especially scales around 0.15 and 1.2.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: LABEL_MAX=0.15
statics: []
libm: {'asin': 1}
sorts:
parallel: []
other: {'Arc': 4}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::Rect', 'crate::geom::{Matrix, Point}', 'crate::geom::{Matrix, Rect}', 'crate::scene', 'crate::scene::MatrixId', 'crate::scene::RunGlyph', 'crate::scene::{Blend, FillRule, Op, Paint, PaintId, PathId, RunId, State, StateId, StrokeId}', 'crate::scene::{FillRule, PathRef, Segment}', 'super::band::BandWorker', 'super::canvas::intersect', 'super::clip::{CLIP_NONE, ClipMask, ResolvedClip}', 'super::coverage::Coverage', 'super::flatten::Region', 'super::glyphs::{GlyphKey, LabelPiece, TINY_GLYPH_MAX, emit_translated}', 'super::mask::MaskData', 'super::rect_stroke::{Corner, RectF, RectStroke, ring_coverage, ring_subcov}', 'super::tiny::{composite_normal, invertible, overlap, polygon_coverage}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/draw.rs
```rust
pub(super) enum ClipInput<'a> { Plan(u32), Direct(&'a [ResolvedClip]), }
pub(super) struct DrawCtx<'a> { pub node_to_device: Matrix, pub clips: ClipInput<'a>, pub in_cell: bool, pub depth: usize, pub hint: Option<Region>, pub stroke_fast: Option<&'a RectStroke>, }
pub(super) enum MaskMul { None, Zero, Values(Arc<MaskData>), }
[impl<'a> BandWorker<'a>] pub(super) fn break_multi(&mut self)
[impl<'a> BandWorker<'a>] pub(super) fn flush_batch(&mut self)
[impl<'a> BandWorker<'a>] pub(super) fn batch_prepare(&mut self, color: [f32; 3], alpha: f32, blend: Blend) -> bool
[impl<'a> BandWorker<'a>] pub(super) fn batch_prepare_ink(&mut self, color: [f32; 3], alpha: f32, blend: Blend) -> bool
[impl<'a> BandWorker<'a>] pub(super) fn batch_prepare_multi(&mut self) -> bool
[impl<'a> BandWorker<'a>] pub(super) fn batch_add_multi_sub(&mut self, col: i32, row_abs: i32, quad: usize, cov_sub: f32, color: [f32; 3])
[impl<'a> BandWorker<'a>] pub(super) fn batch_add(&mut self, col: i32, row_abs: i32, cov: f32)
[impl<'a> BandWorker<'a>] pub(super) fn clip_mask_for(&mut self, input: ClipInput<'_>) -> Result<ClipMask, Error>
[impl<'a> BandWorker<'a>] pub(super) fn visible_region(&self, dctx: &DrawCtx<'_>, clip: &ClipMask) -> Option<Region>
[impl<'a> BandWorker<'a>] pub(super) fn compute_mask_mul(&mut self, state: &State, dctx: &DrawCtx<'_>, needed: Region) -> Result<MaskMul, Error>
[impl<'a> BandWorker<'a>] pub(super) fn draw_op(&mut self, op: &Op, dctx: &DrawCtx<'_>) -> Result<(), Error>
[impl<'a> BandWorker<'a>] pub(super) fn composite_coverage(&mut self, cov: &Coverage, region: &Region, color: [f32; 3], alpha_base: f32, mode: Blend, clip: &ClipMask, mask: Option<&Arc<MaskData>>)
```
// src/render/fast/tiny.rs
```rust
pub(super) fn invertible(m: &Matrix) -> bool
pub(super) struct TinyPoly<const N: usize> { pub width: usize, pub height: usize, }
[impl<const N: usize> TinyPoly<N>] pub fn new(width: usize, height: usize) -> Self
[impl<const N: usize> TinyPoly<N>] pub fn add_edge(&mut self, x0: f64, y0: f64, x1: f64, y1: f64)
[impl<const N: usize> TinyPoly<N>] pub fn finish(&self) -> Option<[[f32; N]; N]>
pub(super) fn integral_at(x: f64, xa: f64, xb: f64, dy: f64) -> f64
pub(super) fn polygon_coverage(path: PathRef<'_>, m: &Matrix, rule: FillRule, region: Region) -> Option<[[f32; 4]; 4]>
pub(super) struct SmallGrid { pub ox: i32, pub oy: i32, pub width: usize, pub height: usize, pub cells: [[f32; 4]; 4], }
pub(super) fn polygon_small_grid(path: PathRef<'_>, m4: &Matrix, rule: FillRule) -> Option<SmallGrid>
pub(super) struct SubGrid { pub ox: i32, pub oy: i32, pub width: usize, pub height: usize, pub cells: [[f32; 8]; 8], }
pub(super) fn polygon_subgrid(path: PathRef<'_>, m: &Matrix, rule: FillRule) -> Option<SubGrid>
pub(super) fn overlap(p: i32, a: f64, b: f64) -> f64
pub(super) fn quarter_disk_rect(r: f64, u0: f64, u1: f64, v0: f64, v1: f64) -> f64
pub(super) fn bevel_cut_rect(r: f64, u0: f64, u1: f64, v0: f64, v1: f64) -> f64
pub(super) struct AreaGrid {  }
[impl AreaGrid] pub fn new(width: usize, height: usize) -> Self
[impl AreaGrid] pub fn add_edge(&mut self, x0: f64, y0: f64, x1: f64, y1: f64)
[impl AreaGrid] pub fn finish(self) -> Vec<f64>
pub(super) fn composite_normal(rgba: &mut [f32], idx: usize, cs: [f32; 3], alpha: f32)
```


## Unit 10: fast-glyphs-rects  [medium]

Files: fast/glyphs.rs, fast/font_glyphs.rs, fast/rect_stroke.rs
Production lines: 1540. Test lines: 123 (test files: fast/font_glyphs/tests.rs)

Depends on: raster-coverage, fast-draw (tiny.rs helpers), src/font, src/fonts (PdfFont, Program), src/content/text (code_tables), src/scene, src/pool, src/geom

glyphs.rs: flattened outlines cached per (glyph, linear matrix bits), GLYPH_CACHE_BYTES 8 MB, edges relative to the glyph origin in f32; emit_translated adds the f64 translation, clips, emits lines. TINY_GLYPH_MAX 1.2, SCALE 64. GlyphBBoxes::winansi is a static OnceLock built with parallel_map (teseo::warm_up).
font_glyphs.rs: FontStore with slots [OnceLock<Box<FontSlot>>; 32] and glyphs [OnceLock<Prepared>; 256], ids start at 1<<30; used by the stream path. rect_stroke.rs: axis-aligned rectangle strokes covered per rectangle (outer minus inner, round/bevel corner), indexed per band; hand-rolled spill storage.
Blood: OnceLock arrays need an atomic once-cell built by hand, or eager preparation; VecDeque LRU.


Proof: font_glyphs/tests.rs; PPM cmp on text pages (rotated, scaled, tiny) and on grids of stroked rectangles.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: TINY_GLYPH_MAX=1.2, LABEL_GAP_PX=0.25, EMPTY=Self {, SCALE=64.0, GLYPH_CACHE_BYTES=8 * 1024 * 1024, FONT_GLYPH_BASE=1 << 30, MAX_FONTS=32, MAX_PAGE_POINTS=1 << 20, MAX_GLYPH_EMS=16.0, SPILL_CHUNK=1 << 15, MAX_VERTICES=9
statics: ['fast/glyphs.rs:143 static TABLES: OnceLock<Option<GlyphBBoxes>> = OnceLock::new();', 'fast/font_glyphs.rs:43 glyphs: [OnceLock<Prepared>; 256],', 'fast/font_glyphs.rs:52 slots: [OnceLock<Box<FontSlot>>; MAX_FONTS],', 'fast/font_glyphs.rs:83 glyphs: [const { OnceLock::new() }; 256],']
libm: {}
sorts:
parallel: ['pool::thread_count@fast/glyphs.rs:327', 'pool::parallel_map@fast/glyphs.rs:336']
other: {'HashMap': 14, 'VecDeque': 3, 'Arc': 11, 'AtomicUsize': 2}
uses: ['crate::content::text::code_tables', 'crate::error::Error', 'crate::font', 'crate::fonts', 'crate::fonts::{Kind, Mapping, PdfFont, Program}', 'crate::geom', 'crate::geom::Matrix', 'crate::geom::Point', 'crate::geom::Point::new', 'crate::geom::Rect', 'crate::geom::{Matrix, Point, Rect}', 'crate::pool::parallel_map', 'crate::pool::thread_count', 'crate::scene', 'crate::scene::PathData', 'crate::scene::RunGlyph', 'crate::scene::{GlyphId, PathData, PathStore, RunGlyph, Scene}', 'crate::scene::{GlyphId, PathData}', 'crate::scene::{LineJoin, PathRef, Segment, StrokeStyle, VERB_CLOSE, VERB_LINE, VERB_MOVE}', 'super::flatten::{self, Line, Region}', 'super::font_glyphs::{FONT_GLYPH_BASE, FontStore}', 'super::glyphs::{GlyphAreaInfo, compute_area_info}', 'super::tiny::{bevel_cut_rect, overlap, quarter_disk_rect}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/glyphs.rs
```rust
pub(super) struct GlyphAreaInfo { pub bbox: Rect, pub area_em: f32, pub cells8: [f32; 64], pub cells4: [f32; 16], pub cells2: [f32; 4], }
pub(super) const TINY_GLYPH_MAX: f64 = 1.2;
pub(super) struct LabelPiece { pub(super) min_x: f64, pub(super) max_x: f64, pub(super) min_y: f64, pub(super) max_y: f64, pub(super) area_em: f64, }
[impl LabelPiece] pub(super) fn is_empty(&self) -> bool
[impl GlyphBBoxes] pub(super) fn label_pieces(&self, items: &[RunGlyph], px_per_em: f64, mut paint: impl FnMut(&LabelPiece))
pub(super) fn warm_up()
pub(super) struct GlyphBBoxes {  }
[impl GlyphBBoxes] pub(super) fn with_fonts(base: &'static Self, fonts: Arc<FontStore>) -> Self
[impl GlyphBBoxes] pub fn from_scene(scene: &Scene, want_areas: bool) -> Result<Self, Error>
[impl GlyphBBoxes] pub(super) fn winansi() -> Option<&'static Self>
[impl GlyphBBoxes] pub(super) fn all_winansi(want_areas: bool) -> Result<Self, Error>
[impl GlyphBBoxes] pub fn get(&self, glyph: GlyphId) -> Option<Rect>
[impl GlyphBBoxes] pub fn dense(&self) -> Option<&[Option<Rect>]>
[impl GlyphBBoxes] pub fn has_areas(&self) -> bool
[impl GlyphBBoxes] pub fn area(&self, glyph: GlyphId) -> Option<&GlyphAreaInfo>
pub(super) fn compute_area_info(path: &crate::scene::PathData, bbox: Rect) -> GlyphAreaInfo
pub(super) struct GlyphKey { pub glyph: GlyphId, pub a: u64, pub b: u64, pub c: u64, pub d: u64, }
[impl GlyphKey] pub fn new(glyph: GlyphId, linear: &Matrix) -> Self
pub(super) struct GlyphEdges { pub edges: Vec<Line>, pub bbox: Option<Rect>, }
pub(super) struct GlyphCache { pub(super) fonts: Option<Arc<FontStore>>, }
[impl GlyphCache] pub fn new() -> Self
[impl GlyphCache] pub fn get(&mut self, key: GlyphKey) -> Result<Arc<GlyphEdges>, Error>
pub(super) fn emit_translated(cached: &GlyphEdges, tx: f64, ty: f64, region: &Region, out: &mut Vec<Line>)
pub(super) fn emit_translated_into(cached: &GlyphEdges, tx: f64, ty: f64, region: &Region, out: &mut Vec<Line>)
```
// src/render/fast/font_glyphs.rs
```rust
pub(super) const FONT_GLYPH_BASE: u32 = 1 << 30;
pub(super) struct FontGlyph { pub(super) outline: Arc<PathData>, pub(super) bbox: Rect, pub(super) area: GlyphAreaInfo, }
pub(crate) type CodeTable = Box<[(Option<GlyphId>, f64); 256]>;
pub(crate) struct FontStore {  }
[impl FontStore] pub(crate) fn register(&self, slot: usize, font: &Arc<PdfFont>) -> Option<CodeTable>
[impl FontStore] pub(crate) fn inked(&self, glyph: GlyphId) -> Result<bool, Error>
[impl FontStore] pub(super) fn get(&self, glyph: GlyphId) -> Option<&FontGlyph>
```
// src/render/fast/rect_stroke.rs
```rust
pub(super) struct RectF { pub x0: f32, pub y0: f32, pub x1: f32, pub y1: f32, }
pub(super) enum Corner { Miter, Round, Bevel, }
pub(super) struct RectStroke { pub half_width: f64, pub corner: Corner, pub bands: Vec<Vec<RectF>>, pub(super) compact: Option<CompactGrid>, }
pub(super) struct CompactGrid {  }
[impl RectStroke] pub(super) fn for_each_rect(&self, band: usize, mut f: impl FnMut(RectF))
pub(super) fn ring_coverage(rect: &RectF, r: f64, corner: Corner, px: i32, py: i32, corner_cut: bool) -> f64
pub(super) fn corner_for(style: &StrokeStyle) -> Corner
pub(super) fn parse_grid(path: PathRef<'_>, m: &Matrix, half_width: f64, band_count: usize, band_height: usize, view_width: u32, view_height: u32) -> Option<Vec<Vec<RectF>>>
pub(super) struct GridSpill {  }
[impl GridSpill] pub(super) fn new(m: &Matrix) -> Self
[impl GridSpill] pub(super) fn matrix(&self) -> Matrix
[impl GridSpill] pub(super) fn feed(&mut self, verbs: &[u8], points: &[crate::geom::Point]) -> Option<()>
[impl GridSpill] pub(super) fn finish_compact(mut self, rest: PathRef<'_>, half_width: f64, band_count: usize, band_height: usize, view_height: u32) -> Option<CompactGrid>
pub(super) fn ring_subcov(rect: &RectF, r: f64, px: i32, py: i32) -> [f32; 4]
pub(super) fn ring_axis(lo: f32, hi: f32, r: f64, p: i32) -> ([f64; 4], [f64; 4])
pub(super) fn ring_cells(x: &([f64; 4], [f64; 4]), y: &([f64; 4], [f64; 4])) -> [f32; 16]
```


## Unit 11: fast-stroke  [hard]

Files: fast/stroke.rs, fast/stroke/overlap.rs, fast/stroke/rows.rs
Production lines: 2049. Test lines: 1143 (inline test modules)

Depends on: raster-coverage (flatten), src/scene (StrokeStyle), src/geom, src/error

The outline is built in path space then transformed (to_device), so caps and joins deform with the CTM. ARC_TOLERANCE 0.004, STROKE_TOLERANCE FLATTEN_TOLERANCE*0.25, MAX_CURVE_TURN 0.02, MAX_DASHES 4e6, FINE_PERIOD 1/16 (dashes finer than this become a tone; stroke/overlap.rs checks subpath boxes do not overlap, COMPARISONS_PER_BOX 64). stroke/rows.rs: curves whose hull is fully above or below the drawn rows become chords (same bytes by construction, tested).
Emits Line{f32} into the rasterizer; emission order feeds the coverage sorts, so keep it. Stable sorts with total_cmp. Closures used as emit sinks: pass a &mut Vec<Line> instead.


Proof: stroke.rs stroke_curve_matches_exact, stroke_random_cases_match_exact, sharp_cubic_stroke_matches_exact; rows.rs a_stroke_in_bands_is_the_same_with_and_without_chords; line-list dumps versus Rust.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: ARC_TOLERANCE=0.004, STROKE_TOLERANCE=super::flatten::FLATTEN_TOLERANCE * 0.25, MAX_CURVE_TURN=0.02, MAX_DASHES=4_000_000, FINE_PERIOD=1.0 / 16.0, MAX_CURVE_SEGMENTS=1_000_000, POINTS=8, COMPARISONS_PER_BOX=64
statics: []
libm: {'hypot': 4, 'atan2': 6, 'acos': 2, 'cos': 5, 'sin': 5}
sorts:
   fast/stroke.rs:672 shifted.sort_by(|x, y| x.0.total_cmp(&y.0));
   fast/stroke.rs:690 dots.sort_by(f64::total_cmp);
   fast/stroke.rs:1700 scratch.candidates.sort_by(|a, b| a.0.total_cmp(&b.0));
   fast/stroke.rs:1751 .sort_by(|x, y| x.0.total_cmp(&y.0).then_with(|| x.1.total_cmp(&y.1)));
   fast/stroke.rs:1788 scratch.dots.sort_by(f64::total_cmp);
   fast/stroke.rs:1931 spans.sort_by(|x, y| x.0.total_cmp(&y.0));
   fast/stroke/overlap.rs:21 boxes.sort_by(|a, b| a[axis].total_cmp(&b[axis]));
parallel: []
other: {}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::Rect::new', 'crate::geom::{Matrix, Point, Rect}', 'crate::geom::{Matrix, Point}', 'crate::render::fast::coverage::Region', 'crate::scene', 'crate::scene::{LineCap, LineJoin, PathRef, Segment, StrokeStyle}', 'super::flatten::emit_clipped', 'super::flatten::{Line, Region}', 'super::{cubic_end_dir, cubic_leaf_length, stroke_cubic_points, unit_from}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/stroke.rs
```rust
pub struct Tone(pub f32);
pub fn stroke(path: PathRef<'_>, style: &StrokeStyle, to_device: &Matrix, region: &Region, out: &mut Vec<Line>) -> Result<Tone, Error>
```
// src/render/fast/stroke/overlap.rs
```rust
pub(super) type Bounds = [f64; 4];
pub(super) fn any_overlap(boxes: &mut [Bounds]) -> bool
```
// src/render/fast/stroke/rows.rs
```rust
pub(super) struct Rows<'a> { pub(super) to_device: &'a Matrix, pub(super) region: &'a Region, pub(super) margin: f64, }
pub(super) fn cubic_points([p0, c1, c2, p3]: [Point; 4], rows: Option<Rows<'_>>, half_width: f64, max_scale: f64, out: &mut Vec<Point>, tangents: &mut Vec<Point>, lengths: &mut Vec<f64>)
```


## Unit 12: fast-paint  [medium]

Files: fast/shade.rs, fast/shade_smooth.rs, fast/image.rs, fast/image_masked.rs, fast/mesh/mod.rs
Production lines: 1656. Test lines: 834 (test files: fast/shade_tests.rs, fast/mesh/block_tests.rs, fast/mesh/tests.rs)

Depends on: fast-compositing, fast-draw (DrawCtx), raster-coverage, src/shading (Shading, VertexSource), src/function (BatchFunction, Axis, bend_bound), src/scene (images), src/pool, mesh-accel (only the try_render facade, stubbable)

shade.rs: function/axial/radial colour at pixel centres, evaluated in batches (BATCH_POINTS 4096) through function.batch(). shade_smooth.rs: BLOCK 8 blocks, subsampled when Function::bend_bound allows; blocks are page-aligned so bands agree. image.rs: area-weighted average when a pixel covers several samples, nearest inside one, edge coverage; image_masked.rs averages premultiplied by the own mask. mesh/mod.rs: draw_mesh 8x8 subsamples per pixel, per-band triangle binning (parallel_map), validate_scene used by plan; VertexSource is a trait with several packed encodings -> in Blood use an enum plus match, or generate the function per encoding.
Sample counts and batch splits matter only if a batch function is order dependent (it should not be).


Proof: shade_tests.rs, mesh/tests.rs (thirty_random_folded_mesh_cases_match_exact, ...), mesh/block_tests.rs; PPM cmp on shading and image pages.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: BATCH_POINTS=4096, THRESHOLD=0.05, BLOCK=8, TOLERANCE=1.0 / 255.0, LEAST_GRID=2, MAX_PIECES=4096, POINTS=8, MIN_TONE_GAP=64.0, EDGE_COVER=0.5 / MIN_TONE_GAP + 1e-4, MESH_SS=8, MESH_SAMPLES=(MESH_SS * MESH_SS) as usize, CHUNK=65_536, INV255=1.0 / 255.0
statics: []
libm: {}
sorts:
parallel: ['pool::parallel_map@fast/mesh/mod.rs:233', 'pool::parallel_map@fast/mesh/mod.rs:261']
other: {'Arc': 11}
uses: ['accel::MeshTimings', 'crate::error::Error', 'crate::function::Axis', 'crate::geom', 'crate::geom::Matrix', 'crate::geom::Point', 'crate::geom::Rect', 'crate::geom::{Matrix, Point, Rect}', 'crate::geom::{Matrix, Point}', 'crate::image::Image', 'crate::pool', 'crate::scene', 'crate::scene::ImageAlpha', 'crate::scene::MatrixId', 'crate::scene::{Blend, ImageId, StateId}', 'crate::scene::{Blend, Op, Scene, ShadingId, State}', 'crate::scene::{Blend, ShadingId, StateId}', 'crate::shading', 'crate::shading::ShadingKind', 'crate::shading::{MeshVertex, ShadingKind, VertexSource}', 'crate::shading::{Shading, ShadingKind}', 'crate::view::View', 'super::band::BandWorker', 'super::canvas::intersect', 'super::clip::ClipMask', 'super::draw::{DrawCtx, MaskMul}', 'super::flatten::Region', 'super::image::{Footprint, ImagePixel, cells, clipped_area, footprint}', 'super::image_masked::sample_masked', 'super::mask::MaskData', 'super::plan::matrix_bits', 'super::shade::ShadePaint']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/shade.rs
```rust
pub(super) struct ShadePaint { pub(super) shading_id: ShadingId, pub(super) inv_device: crate::geom::Matrix, pub(super) to_domain: Option<crate::geom::Matrix>, }
[impl BandWorker<'_>] pub(super) fn draw_shade(&mut self, shading_id: ShadingId, to_node: crate::scene::MatrixId, state_id: StateId, dctx: &DrawCtx<'_>) -> Result<(), Error>
[impl BandWorker<'_>] pub(super) fn paint_shade_slabs(&mut self, paint: &ShadePaint, bounds: Region, grid: usize, clip: &super::clip::ClipMask, mask: Option<&std::sync::Arc<MaskData>>) -> Result<(), Error>
```
// src/render/fast/shade_smooth.rs
```rust
[impl BandWorker<'_>] pub(super) fn paint_shade_blocks(&mut self, paint: &ShadePaint, bounds: Region, most: usize, clip: &ClipMask, mask: Option<&Arc<MaskData>>) -> Result<(), Error>
```
// src/render/fast/image.rs
```rust
pub(super) fn clipped_area(poly: &[Point], [x0, x1, y0, y1]: [f64; 4]) -> f64
pub(super) struct ImagePixel { pub color: [f32; 3], pub coverage: f32, }
pub(super) struct Footprint { pub poly: [Point; 4], pub area: f64, pub bounds: [f64; 4], }
pub(super) fn footprint(inv: &Matrix, col: i32, row_abs: i32) -> Option<Footprint>
pub(super) fn cells(low: f64, high: f64, count: usize) -> (usize, usize)
pub(super) fn sample_pixel(inv: &Matrix, bytes: &[u8], width: usize, height: usize, col: i32, row_abs: i32) -> Option<ImagePixel>
[impl BandWorker<'_>] pub(super) fn draw_image(&mut self, image_id: ImageId, to_node: crate::scene::MatrixId, state_id: StateId, dctx: &DrawCtx<'_>) -> Result<(), Error>
```
// src/render/fast/image_masked.rs
```rust
pub(super) fn sample_masked(inv: &Matrix, bytes: &[u8], (width, height): (usize, usize), mask: &ImageAlpha, col: i32, row_abs: i32) -> Option<ImagePixel>
```
// src/render/fast/mesh/mod.rs
```rust
pub(super) fn try_render(scene: &Scene, view: &View) -> Result<Option<Image>, Error>
pub(super) struct Mesh(accel::MeshAccel);
pub(super) enum Under<'a> { Clear, Solid([f32; 3]), Tone([f32; 3], &'a Image), Over(&'a Image), }
[impl Mesh] pub(super) fn render(&mut self, scene: &Scene, view: &View, under: Under) -> Result<Option<Image>, Error>
pub(super) fn recognize_ops(scene: &Scene, ops: &[Op], view: &View) -> Result<Option<Mesh>, Error>
pub fn render_timed(scene: &Scene, view: &View, times: &mut MeshTimings) -> Result<Option<Image>, Error>
pub(super) struct MeshKey { pub shading: ShadingId, pub device: [u64; 6], }
pub(super) struct MeshPartition { pub bands: Vec<Vec<u32>>, pub device: Vec<[f32; 2]>, }
pub(super) fn validate_scene(scene: &Scene) -> Result<(), Error>
[impl BandWorker<'_>] pub(super) fn draw_mesh(&mut self, shading_id: ShadingId, op_to_device: Matrix, state: &State, clip: &ClipMask, mask: Option<&Arc<MaskData>>, hint: Option<Region>) -> Result<(), Error>
```


## Unit 13: fast-plan-dispatch  [medium]

Files: mod.rs, fast.rs, fast/plan.rs, fast/bbox.rs, fast/knockout.rs
Production lines: 1925. Test lines: 1381 (test files: fast/tests.rs, fast/validos_tests.rs)

Depends on: raster-coverage, fast-compositing, fast-draw, fast-glyphs-rects, fast-paint, exact-core (knockout), stream-image, nest, all accelerations (stubbable), src/scene, src/function, src/shading, src/pool, src/view, src/image, src/error, src/document, src/pages

plan::prepare_with: mesh::validate_scene; node_weights (topological; cycle -> Invalid "ciclo en el grafo de nodos"; OP_BUDGET 50_000_000 -> Unsupported); root knockout -> Unsupported; GlyphBBoxes::from_scene (areas wanted if any run scale < 1.2); function.batch() per shading; precompute_tables; band_for (COSTLY_BAND_HEIGHT 4 for costly shading without a cheap type-1 probe, else 16; 32 for small pages); Expander (MAX_DEPTH 300, contexts interned by matrix bits, clip links, groups -> Step::GroupStart/End); bbox::compute_boxes (parallel above 2000 steps); prepare_stroke_fast (axis-aligned grid strokes without clip); check_tilings (MAX_CELLS 100_000, MOSAIC_MESSAGE); layout_bands (parallel when no groups and > 50000 steps; the result must keep step order).
Note that band height can change bytes wherever something is band-relative: copy the same selection rule.
knockout.rs: needed() then exact with 64 samples.
Shared: Plan is built once, read by all band workers (&Plan).


Proof: fast/tests.rs, validos_tests.rs (tolerance versus exact); error cases (cycle, budget, mosaic); PPM cmp over the corpora with accelerations disabled needs a Rust build with the same accelerations stubbed (a temporary local patch outside REPO) to isolate the general path.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: SMALL_PAGE_BAND_HEIGHT=32, BACKDROP_TASK=1 << 15, MAX_DEPTH=300, OP_BUDGET=50_000_000, MAX_CELLS=100_000, BAND_HEIGHT=16, COSTLY_BAND_HEIGHT=4, BUDGET_MESSAGE="la escena expandida supera 50 millones , MOSAIC_MESSAGE="mosaico con celdas menores que el píxel, MAX_CELLS=1.5, MAX_INDEX=9_007_199_254_740_992.0, PARALLEL_BOX_STEPS=2_000, SAMPLES=64
statics: []
libm: {}
sorts:
parallel: ['pool::parallel_chunks@fast.rs:242', 'pool::thread_count@fast/plan.rs:694', 'pool::thread_count@fast/plan.rs:695', 'pool::parallel_map@fast/plan.rs:700', 'pool::thread_count@fast/plan.rs:813', 'pool::parallel_map@fast/plan.rs:926', 'pool::thread_count@fast/plan.rs:1092', 'pool::thread_count@fast/plan.rs:1093', 'pool::parallel_map@fast/plan.rs:1097', 'pool::parallel_map@fast/bbox.rs:293', 'pool::parallel_map@fast/bbox.rs:324']
other: {'Mutex': 4, 'HashMap': 13, 'Arc': 9}
uses: ['crate::document::Document', 'crate::error::Error', 'crate::function::BatchFunction', 'crate::geom', 'crate::geom::Rect', 'crate::geom::{Matrix, Rect}', 'crate::image::Image', 'crate::pages::PageInfo', 'crate::pool', 'crate::pool::parallel_chunks', 'crate::pool::thread_count', 'crate::render', 'crate::render::Options', 'crate::render::{Mode, Options, exact}', 'crate::scene', 'crate::scene::Blend::Normal', 'crate::scene::PathData', 'crate::scene::Scene', 'crate::scene::ShadingId', 'crate::scene::State', 'crate::scene::{Blend, ClipId, FillRule, NodeId, Op, Paint, Scene, StateId, TilingId}', 'crate::scene::{Op, Paint, PathData, PathId, PathRef, Scene, StrokeStyle}', 'crate::shading::ShadingKind', 'crate::shading::ShadingKind::Axial', 'crate::shading::ShadingKind::FunctionBased', 'crate::shading::ShadingKind::LatticeMesh', 'crate::shading::ShadingKind::Radial', 'crate::view::View', 'mesh::{MeshTimings, render_timed as render_mesh_timed}', 'super::PhaseTimes', 'super::bbox', 'super::canvas::pixel_box', 'super::clip::{CLIP_EMPTY, CLIP_NONE, ClipLink, ClipSource, ResolvedClip}', 'super::clip::{CLIP_EMPTY, CLIP_NONE}', 'super::flatten::Region', 'super::glyphs::GlyphBBoxes', 'super::mesh::{self, MeshKey, MeshPartition}', 'super::plan::Context', 'super::plan::{Plan, Step, intersect_bounds, op_state}', 'super::rect_stroke::{self, RectStroke}', 'super::tiny::invertible']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/mod.rs
```rust
pub enum Mode { Exact { samples: u32, seed: u32 }, Fast, }
[impl Mode] pub fn exact(samples: u32) -> Self
pub struct Options { pub mode: Mode, }
pub fn render(scene: &Scene, view: &View, options: &Options) -> Result<Image, Error>
```
// src/render/fast.rs
```rust
pub struct PhaseTimes { pub prepare: Duration, pub draw: Duration, }
pub(crate) fn warm_up()
pub(crate) fn render_streaming(doc: &crate::document::Document, page: &crate::pages::PageInfo, raws: &[&[u8]], view: &View) -> Result<Option<Image>, Error>
pub fn render_timed(scene: &Scene, view: &View, _options: &Options) -> Result<(Image, PhaseTimes), Error>
pub(crate) fn render_over(scene: &Scene, view: &View, base: &Image) -> Option<Image>
pub fn render(scene: &Scene, view: &View, _options: &Options) -> Result<Image, Error>
pub fn bench_stream_phases(scene: &Scene, view: &View) -> Result<Option<(Image, f64, f64)>, Error>
pub(crate) fn render_shrink_streaming(doc: &crate::document::Document, page: &crate::pages::PageInfo, raws: &[&[u8]], view: &View) -> Option<Image>
pub fn bench_row_sum(bytes: &[u8]) -> [u64; 3]
```
// src/render/fast/plan.rs
```rust
pub(super) const MAX_DEPTH: usize = 300;
pub(super) const OP_BUDGET: u64 = 50_000_000;
pub(super) const MAX_CELLS: u128 = 100_000;
pub(super) const BAND_HEIGHT: usize = 16;
pub(super) const BUDGET_MESSAGE: &str = "la escena expandida supera 50 millones de operaciones";
pub(super) const MOSAIC_MESSAGE: &str = "mosaico con celdas menores que el píxel";
pub(super) struct MaskPlan { pub state: StateId, pub node_to_device: Matrix, }
pub(super) struct GroupPlan { pub isolated: bool, pub blend: Blend, pub alpha: f32, pub mask: Option<MaskPlan>, pub clip: u32, pub bounds: Option<Rect>, pub in_cell: bool, pub depth: u16, }
pub(super) struct Context { pub node_to_device: Matrix, pub in_cell: bool, pub depth: u16, pub bounds: Option<Rect>, }
pub(super) enum Step { Draw { op: Op, ctx: u32, clip: u32 }, GroupStart { group: u32 }, GroupEnd { group: u32 }, }
pub(super) struct Plan { pub steps: Vec<Step>, pub contexts: Vec<Context>, pub groups: Vec<GroupPlan>, pub clip_links: Vec<ClipLink>, pub boxes: Vec<Region>, pub bands: Vec<Vec<u32>>, pub band_height: usize, pub small: bool, pub width: u32, pub height: u32, pub glyph_bbox: GlyphBBoxes, pub batches: Vec<Option<BatchFunction>>, pub mesh_cache: Mutex<HashMap<MeshKey, Arc<MeshPartition>>>, pub stroke_fast: HashMap<u32, Arc<RectStroke>>, pub nest: super::nest::Model, }
[impl Plan] pub(super) fn samples_once(&self, shading: crate::scene::ShadingId, to_domain: &Matrix) -> bool
pub(super) fn matrix_bits(m: &Matrix) -> [u64; 6]
pub(super) fn intersect_bounds(a: Option<Rect>, b: Option<Rect>) -> Option<Rect>
pub(super) fn rect_bits(r: &Rect) -> [u64; 4]
pub(super) fn op_state(op: &Op) -> StateId
pub(super) fn node_weights(scene: &Scene, nest: &super::nest::Model) -> Result<Vec<u64>, Error>
pub(super) fn cells_over_interval(p_min: f64, p_max: f64, b0: f64, b1: f64, step: f64) -> Result<(i64, i64), Error>
pub(super) fn relayout(plan: &mut Plan, band_height: usize)
pub(super) fn prepare(scene: &Scene, view: &View, band_height: usize) -> Result<Plan, Error>
pub(super) fn prepare_with(scene: &Scene, view: &View, band_height: usize, nest: super::nest::Model) -> Result<Plan, Error>
pub(super) fn grid_matrix(m: &Matrix) -> bool
pub(super) fn build_rect_stroke(scene: &Scene, op: &Op, node_to_device: &Matrix, in_cell: bool, has_bounds: bool, band_count: usize, band_height: usize, width: u32, height: u32, path_override: Option<&crate::scene::PathData>) -> Option<Arc<RectStroke>>
pub(super) fn build_spilled_rect_stroke(scene: &Scene, op: &Op, node_to_device: &Matrix, spill: rect_stroke::GridSpill, rest: &crate::scene::PathData, band_count: usize, band_height: usize, _width: u32, height: u32) -> Option<Arc<RectStroke>>
pub(super) fn route_compact_bands(boxes: &[[u16; 4]], band_count: usize, band_height: usize) -> Vec<Vec<u32>>
```
// src/render/fast/bbox.rs
```rust
pub(super) fn simple_op_box(glyph_bbox: &GlyphBBoxes, scene: &Scene, op: &Op, view: &View, path_override: Option<(PathId, &PathData)>) -> Region
pub(super) fn compute_boxes(plan: &Plan, scene: &Scene, view: &View) -> Vec<Region>
pub(super) fn compute_simple_boxes_compact(scene: &Scene, glyph_bbox: &GlyphBBoxes, view: &View) -> Vec<[u16; 4]>
```
// src/render/fast/knockout.rs
```rust
pub(super) fn needed(scene: &Scene) -> bool
pub(super) fn render(scene: &Scene, view: &View) -> Result<Image, Error>
pub(super) fn render_timed(scene: &Scene, view: &View) -> Result<(Image, PhaseTimes), Error>
```


## Unit 14: nest  [medium]

Files: fast/nest/mod.rs, fast/nest/model.rs, fast/nest/area.rs, fast/nest/eval.rs, fast/nest/leaf.rs, fast/nest/pieces.rs, fast/nest/raster.rs, fast/nest/paint.rs
Production lines: 2397. Test lines: 2146 (test files: fast/nest/tests.rs, fast/nest/tests_bounds.rs, fast/nest/tests_footprint.rs, fast/nest/tests_hostile.rs, fast/nest/tests_raster.rs, fast/nest/tests_texture.rs)

Depends on: fast-compositing (BandWorker, ClipMask, masks), raster-coverage, raster-strips, fast-plan-dispatch, src/scene, src/geom, src/error

Model::build(scene) compiles tilings whose cells are rectangles, rectangle strokes and periodic child tilings into a grid of slots; returns None for curves, rotations, transparency, gaps. Plan carries the model; BandWorker::paint_tiling_coverage tries paint_nest then paint_tiling_cells. Each pixel descends while it spans <= 6 cells (STOP_AREA 36) then takes the cell mean; leaf.rs tabulates pixel colour by footprint and phase (MAX_TABLES 256, only the first 256 keys get a table: tests require identical bytes in any order); raster.rs row prefix sums (SIDE 128, HEIGHT 64); area.rs clips the footprint polygon against pieces.
Concurrency: Mutex<HashMap> + OnceLock + AtomicU64 (Relaxed, READY bit). Whether a key got a table depends on first come first served: the any-order test says output is equal either way; verify that in Blood too.


Proof: nest/tests*.rs (matches_slow_port family, more_keys_than_tables_give_the_same_bytes_in_any_order, raster and texture tests); PPM cmp on singularidad_babel.pdf.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_DEPTH=128, MAX_CUTS=256, STOP_AREA=36.0, LUT_SIZE=512, AMBIGUOUS=0x8000, STRIP_ROWS=16, MAX_SIDE=64.0, MAX_SKEW=144.0, PIXEL_WORK=4096, TEXTURE_WORK=1 << 19, RASTER_WORK=16, MAX_TILES=1e12, MAX_VERTICES=16, EMPTY=Polygon {, HULL_MARGIN=1.0 / 256.0, BLOCK_TABLES=32, MIN_GRID=32, MAX_GRID=96, NODES_PER_SIDE=10.0, MIN_WIDTH=1.0 / 16.0, MIN_WIDTH_PERIODIC=1.0 / 8.0, MAX_TABLES=256, QUANTA=1e7, READY=1 << 63, CHANNEL_MAX=(1 << 21) - 1, SCANNED=256, SIDE=128, HEIGHT=64, SMALLEST=16, MAX_ROWS=1024.0, MAX_TURNS=64.0, MIN_ROWS=2.0, TEXELS=8.0, MIN_SPAN=1.0 / 8.0, TEXTURED_CELLS=192, LEVELS=2, SMALLEST_PIXEL=[1.0 / 64.0, 1.0 / 16.0], STRIDE=SIDE + 1, BLOCK_WIDTH=16
statics: ['fast/nest/model.rs:156 pub rows: Vec<OnceLock<Vec<u8>>>,', 'fast/nest/model.rs:195 let rows = (0..period.1.div_ceil(STRIP_ROWS)).map(|_| OnceLock::new());', 'fast/nest/raster.rs:45 levels: [OnceLock<Option<Box<Raster>>>; LEVELS],']
libm: {}
sorts:
   fast/nest/model.rs:480 out.sort_by(f64::total_cmp);
   fast/nest/pieces.rs:66 found.sort_unstable();
parallel: []
other: {'HashMap': 7, 'HashSet': 3, 'Arc': 16, 'Mutex': 5, 'AtomicU64': 3}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::Matrix', 'crate::geom::{Matrix, Point, Rect}', 'crate::render::fast', 'crate::render::fast::band::BandWorker', 'crate::render::fast::clip::ClipMask', 'crate::render::fast::coverage::Coverage', 'crate::render::fast::flatten::Region', 'crate::render::fast::mask::MaskData', 'crate::scene', 'crate::scene::{Blend, FillRule, LineJoin, MatrixId, NodeId, Op, Paint, PathId, Scene, Segment, StateId,StrokeId, TilingId,}', 'crate::scene::{Blend, TilingId}', 'model::Model', 'super::area::{Coverage, PIXEL_WORK, Polygon, affordable, walkable}', 'super::area::{MAX_VERTICES, Polygon, TEXTURE_WORK}', 'super::eval::{Block, Instance}', 'super::leaf::{MAX_TABLES, Table, TableKey}', 'super::leaf::{self, MIN_WIDTH, MIN_WIDTH_PERIODIC, Table}', 'super::model::Cell', 'super::model::{Cell, Model, STOP_AREA, Slot}', 'super::model::{Cell, Slot}', 'super::model::{STRIP_ROWS, Strips}', 'super::pieces::Piece', 'super::pieces::{Piece, SCANNED}', 'super::pieces::{Piece, pieces}', 'super::raster::MIN_SPAN', 'super::raster::{Rasters, TEXTURED_CELLS}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/nest/model.rs
```rust
pub(super) enum Slot { Solid([f32; 3]), Child(u32), }
pub(super) struct Child { pub cell: u32, pub inv: Matrix, pub det_abs: f64, pub mean: [f32; 3], pub stop_area: f64, }
pub(super) const STOP_AREA: f64 = 36.0;
pub(super) struct Axis {  }
[impl Axis] pub fn index(&self, value: f64) -> usize
pub(super) struct Cell { pub bbox: Rect, pub step_x: f64, pub step_y: f64, pub inv_step_x: f64, pub inv_step_y: f64, pub xs: Vec<f64>, pub ys: Vec<f64>, pub axis_x: Axis, pub axis_y: Axis, pub slots: Vec<Slot>, pub pieces: Vec<Piece>, pub owner: Vec<u32>, pub rasters: Rasters, pub children: Vec<Child>, pub mean: [f32; 3], pub area: f64, }
pub struct Model { pub(super) cells: Vec<Cell>, pub(super) tables: Mutex<HashMap<TableKey, Arc<Table>>>, }
pub(super) type StripKey = (u32, [u64; 6]);
pub(super) struct Strips { pub period: (usize, usize), pub rows: Vec<OnceLock<Vec<u8>>>, }
pub(super) const STRIP_ROWS: usize = 16;
[impl Model] pub(super) fn strips(&self, key: StripKey, period: (usize, usize)) -> Arc<Strips>
[impl Model] pub(super) fn table(&self, key: TableKey, make: impl FnOnce() -> Table) -> Arc<Table>
[impl Model] pub fn build(scene: &Scene) -> Model
[impl Model] pub fn is_empty(&self) -> bool
[impl Model] pub(in crate::render::fast) fn root(&self, tiling: TilingId) -> Option<u32>
```
// src/render/fast/nest/area.rs
```rust
pub(super) const PIXEL_WORK: u32 = 4096;
pub(super) const TEXTURE_WORK: u32 = 1 << 19;
pub(super) const MAX_VERTICES: usize = 16;
pub(super) fn walkable(cell: &Cell, from: (f64, f64), side: (f64, f64)) -> bool
pub(super) fn affordable(cell: &Cell, one: (f64, f64), other: (f64, f64)) -> bool
pub(super) struct Polygon {  }
[impl Polygon] pub fn parallelogram((x, y): (f64, f64), [a, b, c, d]: [f64; 4]) -> Self
[impl Polygon] pub fn rectangle([x0, y0, x1, y1]: Box4) -> Self
[impl Polygon] pub fn map(&mut self, f: impl Fn((f64, f64)) -> (f64, f64))
[impl Polygon] pub fn points(&self) -> &[(f64, f64)]
pub(super) struct Coverage<'a> {  }
[impl<'a> Coverage<'a>] pub fn mean(cells: &'a [Cell], index: u32, area: f64, polygon: &Polygon, work: &mut u32) -> [f64; 3]
```
// src/render/fast/nest/eval.rs
```rust
pub struct Instance<'a> {  }
[impl<'a> Instance<'a>] pub fn new(model: &'a Model, root: u32, pattern_to_device: &Matrix) -> Option<Self>
[impl<'a> Instance<'a>] pub fn period(&self, m: &Matrix) -> Option<(usize, usize)>
[impl<'a> Instance<'a>] pub fn render_block(&self, block: &mut Block<'_>, x0: i32, y0: i32, x1: i32, y1: i32)
pub struct Block<'a> {  }
[impl<'a> Block<'a>] pub fn new(out: &'a mut [u8], stride: usize, x_base: i32, y_base: i32) -> Self
```
// src/render/fast/nest/leaf.rs
```rust
pub(super) const MIN_WIDTH: f64 = 1.0 / 16.0;
pub(super) const MIN_WIDTH_PERIODIC: f64 = 1.0 / 8.0;
pub(super) const MAX_TABLES: usize = 256;
pub(super) type TableKey = (u32, [i64; 4]);
pub(super) fn key(index: u32, cell: &Cell, footprint: [f64; 4]) -> TableKey
pub(super) fn footprint_of((_, quanta): TableKey, cell: &Cell) -> [f64; 4]
pub(super) fn width_squared(cell: &Cell, [a, b, c, d]: [f64; 4]) -> f64
pub(super) fn grid_for(width: f64) -> usize
pub(super) struct Table {  }
[impl Table] pub fn new(footprint: [f64; 4], grid: usize) -> Self
[impl Table] pub fn color(&self, cell: &Cell, (px, py): (f64, f64), integrate: impl Fn((f64, f64), [f64; 4]) -> [f64; 3]) -> [f32; 3]
```
// src/render/fast/nest/pieces.rs
```rust
pub(super) struct Piece { pub rect: [f64; 4], pub slot: Slot, }
pub(super) fn pieces(xs: &[f64], ys: &[f64], slots: &[Slot]) -> (Vec<Piece>, Vec<u32>)
pub(super) const SCANNED: usize = 256;
[impl Cell] pub(super) fn near(&self, [x0, y0, x1, y1]: [f64; 4], out: &mut Vec<Piece>) -> bool
```
// src/render/fast/nest/raster.rs
```rust
pub(super) const MIN_SPAN: f64 = 1.0 / 8.0;
pub(super) const TEXTURED_CELLS: usize = 192;
pub(super) struct Rasters { pub enabled: bool, }
[impl Rasters] pub fn get(&self, cells: &[Cell], cell: &Cell, area: f64) -> Option<&Raster>
pub(super) struct Raster {  }
[impl Raster] pub fn color(&self, cell: &Cell, polygon: &Polygon, span: f64) -> Option<[f64; 3]>
```
// src/render/fast/nest/paint.rs
```rust
[impl BandWorker<'_>] pub(in crate::render::fast) fn paint_tiling_coverage(&mut self, tiling_id: TilingId, shape_cov: Coverage, shape_region: Region, alpha_base: f32, blend: Blend, node_to_device: Matrix, depth: usize, clip: &ClipMask, mask: Option<&Arc<MaskData>>) -> Result<(), Error>
[impl BandWorker<'_>] pub(in crate::render::fast) fn paint_nest(&mut self, tiling_id: TilingId, (shape, region): (&Coverage, &Region), alpha_base: f32, blend: Blend, node_to_device: Matrix, clip: &ClipMask, mask: Option<&Arc<MaskData>>) -> Result<bool, Error>
```


## Unit 15: stream-image  [hard]

Files: fast/stream_image.rs, fast/stream_image/over_budget.rs, fast/stream_image/placed.rs
Production lines: 1770. Test lines: 1091 (test files: fast/stream_image/placed_tests.rs, fast/stream_image/predicted_tests.rs)

Depends on: src/filters (inflate_predicted, Predictor), src/flate, src/source, src/content/deferred, src/content/image_budget (AreaReducer), src/scene, src/view, src/image, src/pool, fast-plan-dispatch (render_layer path), fast-paint (image drawing)

materialize / materialize_exact turn ImageData::Flate into pixels (FAST_MEMORY_LIMIT 512 MB, FAST_TOTAL_LIMIT 256 MB, EXACT_LIMIT 1 GB). over_budget.rs: several images that do not fit are read serially and area-averaged, never below twice the drawn size. placed.rs: an image too large to decode is averaged directly to page pixels with edge coverage as mask. recognize/render_alone/render_layer stream a first-op image through fixed point weights (WEIGHT_BITS 26), all sums integer, independent of chunk order.
thread_local ROW_SCRATCH; Mutex-guarded accumulators; flate::clear_pools to release memory (Blood never frees: plan explicit regions/arenas, this is the biggest memory consumer).


Proof: stream_image.rs tests (random_flate_images_match_memory_path / exact mode, thread_counts_produce_identical_images, over 1 GB rejection), placed_tests.rs, predicted_tests.rs; singularidad_gigapixel.pdf cmp.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: WEIGHT_BITS=26, WEIGHT_ONE=1 << WEIGHT_BITS, WEIGHT_SCALE=WEIGHT_ONE as f64, MAX_SOURCE_DIM=1 << (WEIGHT_BITS + 1), NARROW_LIMIT=(u32::MAX as u64 - 1024) / 255, _=assert!(255u64 * 4 * WEIGHT_ONE * WEIGHT, FAST_MEMORY_LIMIT=512 << 20, FAST_TOTAL_LIMIT=256 << 20, EXACT_LIMIT=1 << 30, FALLBACK_PIXELS=1 << 22, SUM_CHUNK_BYTES=48_000_000
statics: ['fast/stream_image.rs:306 thread_local! {', 'fast/stream_image.rs:307 static ROW_SCRATCH: RefCell<Vec<u64>> = const { RefCell::new(Vec::new()) };']
libm: {}
sorts:
parallel: []
other: {'HashMap': 3, 'Arc': 10, 'Mutex': 6}
uses: ['crate::content::deferred::drawn_sizes', 'crate::content::image_budget', 'crate::content::image_budget::{self, AreaReducer, Shrink}', 'crate::error::Error', 'crate::filters', 'crate::filters::{Predictor, inflate_predicted}', 'crate::filters::{self, Filter}', 'crate::flate::clear_pools', 'crate::flate::inflate_chunks', 'crate::flate::inflate_parallel_limited', 'crate::geom', 'crate::geom::Matrix', 'crate::geom::{Matrix, Point}', 'crate::image::Image', 'crate::scene', 'crate::scene::{Blend, ImageData, ImageSource, Op, Scene}', 'crate::scene::{ImageAlpha, ImageData, ImageSource, Op, Scene}', 'crate::scene::{ImageData, ImageSource, Scene}', 'crate::source::Source', 'crate::view::View', 'super::expected_bytes', 'super::{AxisMap, FALLBACK_PIXELS, Front, expected_bytes, run_reduction}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/stream_image.rs
```rust
pub(crate) fn sum_row_bench(bytes: &[u8]) -> [u64; 3]
pub(super) struct StreamJob {  }
pub(super) fn recognize(scene: &Scene, view: &View) -> Result<Option<StreamJob>, Error>
[impl StreamJob] pub(super) fn render_alone(self) -> Result<Image, Error>
[impl StreamJob] pub(super) fn render_alone_timed(self) -> Result<(Image, f64, f64), Error>
[impl StreamJob] pub(super) fn render_layer(self) -> Result<Vec<f32>, Error>
pub(crate) fn materialize(scene: &Scene, view: &View) -> Result<Option<Scene>, Error>
pub(crate) fn materialize_exact(scene: &Scene) -> Result<Option<Scene>, Error>
```
// src/render/fast/stream_image/over_budget.rs
```rust
pub(super) struct Plan {  }
[impl Plan] pub(super) fn shrink(&self, index: usize) -> Shrink
pub(super) fn plain(image: &ImageSource) -> bool
pub(super) fn crowded(scene: &Scene, view: &View, limit: u64) -> Result<Option<Plan>, Error>
pub(super) fn load(image: &ImageSource, shrink: Shrink) -> Result<ImageSource, Error>
```
// src/render/fast/stream_image/placed.rs
```rust
pub(super) fn place(target: &mut Scene, index: usize, view: &View) -> Result<bool, Error>
```


## Unit 16: subpixel  [medium]

Files: fast/subpixel.rs
Production lines: 1522. Test lines: 35 (inline test modules)

Depends on: fast-plan-dispatch (Plan, rect stroke binning), fast-glyphs-rects, fast-draw (tiny.rs), raster-coverage, src/scene, src/pool, src/view, src/image

try_prepare: single node, root without group/bbox, >= MIN_OPS 20000, all states plain, all paints Rgb, only Fill/Stroke/Glyphs; eligible() repeats it on a Plan. SUB 16, UNIT 1023, WHITE 0x3FFF_FFFF, DITHER tables, ONE 1<<14 fixed point. StreamBands is the incremental API the stream path feeds.
Parallel: parallel_map / parallel_chunks over bands, Mutex per band; op order within a band is page order.


Proof: tiny/subpixel behaviour through fast/tests.rs; PPM cmp on pages with >= 20000 flat ops (text and hairlines), 1 versus N threads.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: LABEL_MAX=0.15, MIN_OPS=20_000, SIMPLE_BAND_HEIGHT=16, SUB=16, UNIT=1023.0, WHITE=0x3FFF_FFFF, DITHER={, ONE=1 << 14, DITHER_FIXED={, MAX_GENERAL_STROKE_POINTS=1 << 14
statics: []
libm: {}
sorts:
parallel: ['pool::parallel_map@fast/subpixel.rs:140', 'pool::parallel_chunks@fast/subpixel.rs:186', 'pool::parallel_chunks@fast/subpixel.rs:347']
other: {'HashMap': 4, 'Arc': 7, 'Mutex': 9}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::{Matrix, Point, Rect}', 'crate::image::Image', 'crate::pool', 'crate::scene', 'crate::scene::MatrixId', 'crate::scene::PaintId', 'crate::scene::PathData', 'crate::scene::PathId', 'crate::scene::PathRef', 'crate::scene::RunId', 'crate::scene::StrokeId', 'crate::scene::{Blend, FillRule, Op, Paint, RunGlyph, Scene}', 'crate::view::View', 'super::flatten::{Line, Region}', 'super::font_glyphs::FontStore', 'super::glyphs::{GlyphBBoxes, GlyphCache, GlyphKey, LabelPiece, TINY_GLYPH_MAX}', 'super::plan::Plan', 'super::rect_stroke::{Corner, RectF, RectStroke, ring_axis, ring_cells, ring_coverage}', 'super::tiny::{SmallGrid, SubGrid, invertible, polygon_small_grid, polygon_subgrid}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/subpixel.rs
```rust
pub(super) const MIN_OPS: usize = 20_000;
pub(super) const SIMPLE_BAND_HEIGHT: usize = 16;
pub(super) struct SimplePlan {  }
pub(super) fn try_prepare(scene: &Scene, view: &View) -> Result<Option<SimplePlan>, Error>
pub(super) fn render_simple(scene: &Scene, plan: &SimplePlan, view: &View) -> Result<Image, Error>
pub(super) fn eligible(scene: &Scene, plan: &Plan) -> bool
pub(super) fn render(scene: &Scene, plan: &Plan, view: &View) -> Result<Image, Error>
pub(super) struct BandBuffer {  }
[impl BandBuffer] pub(super) fn new(width: usize, band_top: i32, band_h: usize) -> Self
[impl BandBuffer] pub(super) fn finish(&self, width: usize) -> Vec<u8>
pub(super) const MAX_GENERAL_STROKE_POINTS: usize = 1 << 14;
pub(super) fn general_stroke_fits(data: crate::scene::PathRef<'_>) -> bool
pub(super) struct StreamBands {  }
[impl StreamBands] pub(super) fn new(view: &View, first: usize, end: usize, stride: usize, band_height: usize) -> Self
[impl StreamBands] pub(super) fn use_fonts(&mut self, fonts: Arc<FontStore>)
[impl StreamBands] pub(super) fn draw_chunk(&mut self, scene: &Scene, ops: &[Op], boxes: &[Region], glyph_bbox: &GlyphBBoxes, strokes: &[Option<Arc<RectStroke>>], view: &View, offsets: &[u32], band_ops: &[u32], path_override: Option<(crate::scene::PathId, &crate::scene::PathData)>) -> Result<(), Error>
[impl StreamBands] pub(super) fn finish(mut self) -> Vec<(usize, Vec<u8>)>
```


## Unit 17: dots  [medium]

Files: fast/dots/mod.rs, fast/dots/paint.rs, fast/dots/parse.rs, fast/dots/quick.rs, fast/dots/state.rs
Production lines: 1558. Test lines: 528 (test files: fast/dots/tests.rs)

Depends on: src/flate (Decoder, inflate_chunks_windowed), src/digits (swar_digits), src/content/state (DeviceSpace), src/pauses, src/pool, src/view, src/image, src/geom

Gate: first PREFIX 64 KB must yield >= 200 segments, sides <= 1<<14. Any unsupported operator -> None (whole page redone by stream). Parallel inflate with BTreeMap reordering (IN_FLIGHT 48 MB, MAX_AHEAD 128 MB); state applied in content order; discs/capsules painted into per-colour layers of 8x8 samples per pixel (TILE 64, AtomicU64 words, fetch_or: commutative). parse.rs operand reader and quick.rs (8 digits per u64, unaligned loads) must give the same numbers as the general lexer (POW10 division order matters for float bits). hypot for radius.
MIN_RADIUS 0.71. pause_at is a test hook.


Proof: dots/tests.rs (dense_content_does_not_depend_on_the_thread_count), paint.rs piled_discs test; PPM cmp on large dot pages (generate >= 32 MB content).


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: PREFIX=64 << 10, MIN_PREFIX_SEGMENTS=200, IN_FLIGHT=48 << 20, MAX_CARRY=1 << 20, MAX_CHUNK=16 << 20, MAX_AHEAD=128 << 20, MAX_SIDE=1 << 14, SAMPLES=8, MIN_RADIUS=0.71, TILE=64, MAX_TILES=8192, NO_DUST=u8::MAX, MAX_DIGITS=15, MAX_ITEMS=1 << 14, MAX_NAME=127, POW10=[, POW10=[1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7], MAX_RADIUS=64.0, MAX_LENGTH=256.0, MAX_LAYERS=64, MAX_SAVED=256, MAX_PATH=4096
statics: ['fast/dots/paint.rs:57 tiles: Vec<OnceLock<Option<Tile>>>,', 'fast/dots/paint.rs:60 dust: Vec<OnceLock<Option<Dust>>>,', 'fast/dots/paint.rs:92 tiles: (0..count).map(|_| OnceLock::new()).collect(),', 'fast/dots/paint.rs:93 dust: (0..count).map(|_| OnceLock::new()).collect(),']
libm: {'hypot': 2}
sorts:
parallel: ['pool::parallel_map@fast/dots/mod.rs:307']
other: {'BTreeMap': 3, 'VecDeque': 3, 'Arc': 11, 'Mutex': 3, 'AtomicBool': 6, 'AtomicU8': 3, 'AtomicU64': 3, 'AtomicUsize': 3}
uses: ['crate::content::state::DeviceSpace', 'crate::digits::swar_digits', 'crate::flate::Decoder::new', 'crate::flate::inflate_chunks_windowed', 'crate::geom', 'crate::geom::Matrix', 'crate::geom::{Matrix, Point}', 'crate::image::Image', 'crate::pauses', 'crate::pauses::{Point, pause_at}', 'crate::pool::parallel_map', 'crate::view::View', 'paint::{Canvas, Layer, SAMPLES}', 'parse::{MAX_ITEMS, Parsed, Unsupported}', 'state::{Spec, State}', 'super::paint::{Canvas, Layer, MIN_RADIUS, SAMPLES, SampleRect, capsule, disc}', 'super::parse::is_white', 'super::parse::{Item, Op, Parsed, Unsupported}', 'super::quick']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/dots/mod.rs
```rust
pub(super) fn render(raws: &[&[u8]], view: &View) -> Option<Image>
```
// src/render/fast/dots/paint.rs
```rust
pub(super) const SAMPLES: i64 = 8;
pub(super) const MIN_RADIUS: f64 = 0.71;
pub(super) struct SampleRect { pub(super) x0: i64, pub(super) y0: i64, pub(super) x1: i64, pub(super) y1: i64, }
[impl SampleRect] pub(super) fn intersect(self, other: SampleRect) -> SampleRect
pub(super) struct Canvas { pub(super) width: usize, pub(super) height: usize, pub(super) failed: AtomicBool, }
pub(super) struct Layer { pub(super) color: [f32; 3], }
[impl Canvas] pub(super) fn new(width: usize, height: usize) -> Self
[impl Canvas] pub(super) fn bounds(&self) -> SampleRect
[impl Canvas] pub(super) fn layer(&self, color: [f32; 3]) -> Layer
[impl Layer] pub(super) fn coverage(&self, x: usize, y: usize) -> u64
[impl Layer] pub(super) fn shown(&self, x: usize, y: usize) -> u64
pub(super) fn disc(canvas: &Canvas, layer: &Layer, clip: SampleRect, c: [f64; 2], r: f64)
pub(super) fn capsule(canvas: &Canvas, layer: &Layer, clip: SampleRect, p: [f64; 2], q: [f64; 2], r: f64)
```
// src/render/fast/dots/parse.rs
```rust
pub(super) const MAX_ITEMS: usize = 1 << 14;
pub(super) enum Op { Save, Restore, Concat([f64; 6]), Width(f64), Cap(u8), StrokeSpace(DeviceSpace), StrokeColor([f32; 4], u8), StrokeDevice(DeviceSpace, [f32; 4]), Move(f64, f64), Line(f64, f64), Close, Rect(f64, f64, f64, f64), Clip, EndPath, Stroke, }
pub(super) enum Item { Segments(usize, usize), Op(Op), }
pub(super) struct Parsed { pub(super) segments: Vec<[f64; 4]>, pub(super) items: Vec<Item>, }
pub(super) struct Unsupported;
pub(super) fn is_white(b: u8) -> bool
pub(super) fn segment(data: &[u8], pos: usize) -> Option<([f64; 4], usize)>
pub(super) fn parse(data: &[u8]) -> Result<Parsed, Unsupported>
pub(super) fn parse_up_to(data: &[u8], max_items: usize) -> Result<(Parsed, usize), Unsupported>
pub(super) fn split_points(data: &[u8]) -> Option<(usize, usize)>
```
// src/render/fast/dots/quick.rs
```rust
pub(super) fn segment(data: &[u8], pos: usize) -> Option<([f64; 4], usize)>
```
// src/render/fast/dots/state.rs
```rust
pub(super) struct Spec {  }
pub(super) struct State { pub(super) layers: Vec<Arc<Layer>>, }
[impl Spec] pub(super) fn paint(&self, canvas: &Canvas, segments: &[[f64; 4]]) -> bool
[impl State] pub(super) fn new(canvas: &Canvas, page_to_pixel: Matrix) -> Self
[impl State] pub(super) fn run(&mut self, canvas: &Canvas, parsed: &Parsed, jobs: &mut Vec<(Spec, usize, usize)>) -> Result<(), Unsupported>
```


## Unit 18: stream  [hard]

Files: fast/stream.rs, fast/stream/tail.rs
Production lines: 1051. Test lines: 1610 (test files: fast/stream/direct_tests.rs, fast/stream/embedded_tests.rs)

Depends on: subpixel, fast-plan-dispatch (plan, bbox, render_over), fast-glyphs-rects (font_glyphs, rect_stroke), src/content/parallel, builder, deferred, optional, src/handoff, src/pauses, src/pool, src/document, src/pages, src/scene, src/view

fits_streaming: no page group, invertible CTM, sides <= u16::MAX. GlyphBBoxes::winansi static; band height 16; tries Reader::Direct unless TESEO_NO_DIRECT or optional content, then Reader::General; after EARLY_BLOCKS 4 requires >= EARLY_MIN_OPS 1000; needs subpixel::MIN_OPS overall. The direct reader's unfinished tail (tail_after 8 MB) is built with content::Builder and painted by fast::render_over (tail.rs). Declines -> None -> full Scene.
Concurrency: std::thread::scope, Inbox queues (QUEUE_PER_WORKER 4), Signal condvar, AbortOnPanic Drop, PreparedChunk Drop returns its Scene to ScenePool = Arc<Mutex<Vec<Scene>>>; WORKER_STACK_SIZE 64 MB. Threads < 2 -> serial twin: port the serial twin first, it gives the same bytes.


Proof: stream/direct_tests.rs (direct_matches_general_*, at 1/4/10 threads and several block sizes), embedded_tests.rs, stream.rs abort tests; PPM cmp on >= 32 MB pages.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: WORKER_STACK_SIZE=64 * 1024 * 1024, QUEUE_PER_WORKER=4, SPIN=Duration::ZERO, MAX_FILL_POINTS=1 << 14, EARLY_BLOCKS=4, EARLY_MIN_OPS=1000, SPILL_POINTS=1 << 16
statics: []
libm: {}
sorts:
parallel: ['pool::thread_count@fast/stream.rs:650', 'thread::scope@fast/stream.rs:962']
other: {'VecDeque': 3, 'Arc': 17, 'Mutex': 3, 'impl Drop': 2, 'env::var_os': 1}
uses: ['crate::content::builder::Builder', 'crate::content::deferred::resolve', 'crate::content::optional', 'crate::content::parallel', 'crate::content::parallel::OutputChunk', 'crate::content::parallel::STREAM_BLOCK', 'crate::content::parallel::Tail', 'crate::content::parallel::render', 'crate::content::parallel::render::new_scene_pool', 'crate::content::parallel::render::return_scene', 'crate::content::parallel::render::stream_accepted_serial', 'crate::content::parallel::render::{OpenPath, Phase, ScenePool, add_phase, reset_phases}', 'crate::content::parallel::stream_direct_serial', 'crate::content::parallel::{DirectEnd, DirectSource, OutputChunk, Tail}', 'crate::content::parallel::{stream_accepted, stream_direct}', 'crate::content::resources::ResourceScopeId', 'crate::document::Document', 'crate::error::Error', 'crate::handoff::Signal', 'crate::image::Image', 'crate::pages::PageInfo', 'crate::pauses', 'crate::pauses::{Point, pause_at}', 'crate::pool::thread_count', 'crate::render::fast::render_over', 'crate::scene', 'crate::scene::VERB_LINE', 'crate::scene::{Blend, Op, Paint, PathData, PathId, Scene, VERB_CUBIC, VERB_MOVE}', 'crate::view::View', 'super::bbox', 'super::flatten::Region', 'super::font_glyphs::FontStore', 'super::glyphs::GlyphBBoxes', 'super::plan', 'super::rect_stroke::{GridSpill, RectStroke}', 'super::subpixel::{self, MIN_OPS, SIMPLE_BAND_HEIGHT, StreamBands}', 'super::tiny::invertible']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/stream.rs
```rust
pub(super) fn render_streaming(doc: &Document, page: &PageInfo, raws: &[&[u8]], view: &View) -> Result<Option<Image>, Error>
pub(crate) struct StreamTuning { pub(crate) threads: usize, pub(crate) direct: bool, pub(crate) block: usize, pub(crate) min_ops: usize, pub(crate) early_min_ops: usize, pub(crate) tail_after: usize, }
pub(crate) fn render_streaming_tuned(doc: &Document, page: &PageInfo, raws: &[&[u8]], view: &View, tuning: StreamTuning) -> (Option<Image>, bool)
```
// src/render/fast/stream/tail.rs
```rust
pub(super) fn paint_tail(doc: &Document, page: &PageInfo, view: &View, base: &Image, tail: Tail) -> Option<Image>
```


## Unit 19: shrink  [medium]

Files: fast/shrink.rs, fast/shrink/band.rs, fast/shrink/band/multi.rs, fast/shrink/polygon.rs, fast/shrink/program.rs, fast/shrink/shape.rs, fast/shrink/stream.rs
Production lines: 2437. Test lines: 533 (test files: fast/shrink/tests.rs, fast/shrink/tests/limits.rs)

Depends on: raster-coverage (flatten), src/content/parallel, src/scene, src/geom, src/pool, src/view, src/image, src/document, src/pages

Gate: scene.clips.len() >= MIN_CLIPS 256, only plain fills and clips. program.rs turns the Scene into Clip/Restore/Fill steps; band.rs keeps the live clip per subrow (SUBROWS 4, BAND_ROWS 16) as Simple -> Multi -> General representations (enum, never goes back). Caps MAX_EDGES 1<<22, MAX_PIECES 1<<21, MAX_WORK 1<<18: hitting one makes render return None and the dispatch falls through, so identical caps are part of identity. shape.rs CIRCLE_TOLERANCE 0.02, ARC_SAMPLES 8, hypot. render_over draws on white and on black when the backdrop is not uniform (used by layers). stream.rs builds the Program from parallel content parse for 4-32 MB content.
sort_unstable_by on x only over (x, direction) pairs (polygon.rs ~348, shape.rs ~342): with equal x and opposite directions the order can change whether one or two pieces come out (and so Cut::One vs Cut::Many), so reproduce Rust's order. polygon.rs ~236 `balanced` only sums levels, so ties are harmless there.


Proof: shrink/tests.rs and tests/limits.rs; PPM cmp on pergamino/abismo-like pages.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: BAND_ROWS=16, MIN_CLIPS=256, MAX_PIECES=1 << 21, MAX_EDGES=1 << 22, MAX_WORK=1 << 18, STRAIGHT=1.0e-18, ROOT=u32::MAX, SUBROWS=4, CIRCLE_TOLERANCE=0.02, ARC_SAMPLES=8, MAX_ARCS=16
statics: []
libm: {'hypot': 1}
sorts:
   fast/shrink/polygon.rs:236 turns.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
   fast/shrink/polygon.rs:348 self.crossings.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
   fast/shrink/shape.rs:342 cross.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
parallel: ['pool::parallel_chunks@fast/shrink.rs:150', 'pool::parallel_chunks@fast/shrink/program.rs:137', 'pool::thread_count@fast/shrink/stream.rs:197']
other: {'Mutex': 6, 'AtomicBool': 2, 'AtomicUsize': 7, 'Arc': 7}
uses: ['crate::content::parallel::OutputChunk', 'crate::content::parallel::render::{OpenPath, new_scene_pool, prefix_has_clip, return_scene, stream_accepted_lazy,stream_accepted_lazy_serial,}', 'crate::document::Document', 'crate::geom', 'crate::geom::Matrix', 'crate::geom::{Matrix, Point}', 'crate::image::Image', 'crate::pages::PageInfo', 'crate::pool', 'crate::render::fast::flatten', 'crate::render::fast::flatten::Region', 'crate::render::fast::flatten::{self, Line, Region}', 'crate::render::fast::shrink::polygon::{Cut, Edge, LiveBox, MAX_WORK, Marks, Polygon, Relation,}', 'crate::render::fast::shrink::shape::Shape', 'crate::scene', 'crate::scene::Scene', 'crate::scene::{Blend, ClipId, FillRule, Op, Paint, PathData, PathId, Scene}', 'crate::scene::{Blend, ClipId, Op, Paint, Scene}', 'crate::scene::{FillRule, PathBuilder, PathData, PathRef, Segment}', 'crate::scene::{FillRule, PathId, PathRef, Scene, Segment}', 'crate::scene::{Op, Scene}', 'crate::view::View', 'multi::{Multi, Scratch}', 'program::Program', 'super::BAND_ROWS', 'super::polygon::{Edge, MAX_EDGES}', 'super::polygon::{LiveBox, Relation}', 'super::polygon::{self, Edge, Polygon}', 'super::program::{Program, Step}', 'super::program::{self, Program}', 'super::shape::inside', 'super::shape::{Outlines, Shape}', 'super::shape::{SUBROWS, Shape, Spans, sample_y}', 'super::{MIN_CLIPS, render_program}', 'super::{Pixels, Rgb, Simple}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/shrink.rs
```rust
pub struct Shrink<'a> {  }
pub fn recognize<'a>(scene: &'a Scene, view: &View) -> Option<Shrink<'a>>
pub(super) fn recognize_ops<'a>(scene: &'a Scene, ops: &[Op], view: &View) -> Option<Shrink<'a>>
pub(crate) fn recognize_with<'a>(scene: &'a Scene, view: &View, min_clips: usize) -> Option<Shrink<'a>>
[impl Shrink<'_>] pub fn render(&self) -> Option<Image>
[impl Shrink<'_>] pub(super) fn render_over(&self, under: &Image) -> Option<Image>
```
// src/render/fast/shrink/band.rs
```rust
pub(super) fn draw(scene: &Scene, program: &Program, top: usize, width: usize, out: &mut [u8], paper: Rgb) -> bool
```
// src/render/fast/shrink/band/multi.rs
```rust
pub(super) struct Scratch {  }
[impl Scratch] pub(super) fn relate(&mut self, polygon: &Polygon, edges: &[Edge], live: &LiveBox) -> Relation
[impl Simple] pub(super) fn live(&self, ys: &[f32]) -> LiveBox
[impl Simple] pub(super) fn polygon_clip(&mut self, polygon: &Polygon, edges: &[Edge], ys: &[f32], work: &mut Scratch, pixels: &mut Pixels) -> bool
pub(super) struct Multi { pub(super) color: Rgb, }
[impl Multi] pub(super) fn from_simple(simple: &Simple, ys: &[f32]) -> Self
[impl Multi] pub(super) fn len(&self) -> usize
[impl Multi] pub(super) fn segments(&self) -> impl Iterator<Item = (usize, f32, f32)>
[impl Multi] pub(super) fn live(&self) -> Option<LiveBox>
[impl Multi] pub(super) fn clip(&mut self, shape: &Shape, edges: &[Edge], work: &mut Scratch, pixels: &mut Pixels) -> bool
[impl Multi] pub(super) fn clip_rows(&mut self, rows: &[Vec<(f32, f32)>], work: &mut Scratch, pixels: &mut Pixels)
```
// src/render/fast/shrink/polygon.rs
```rust
pub(super) const MAX_EDGES: usize = 1 << 22;
pub(super) const MAX_WORK: usize = 1 << 18;
pub(super) struct Edge { pub y0: f32, pub y1: f32, pub x0: f32, pub slope: f32, pub dir: i32, }
pub(super) struct Polygon { pub start: u32, pub len: u32, pub rule: FillRule, pub bbox: [f32; 4], }
pub(super) struct LiveBox { pub left: f32, pub right: f32, pub top: f32, pub bottom: f32, }
pub(super) enum Relation { Covers, Misses, Crosses, }
[impl Edge] pub fn at(&self, y: f32) -> f32
pub(super) fn build(data: PathRef<'_>, to_device: &Matrix, page: &Region, rule: FillRule, lines: &mut Vec<Line>, edges: &mut Vec<Edge>, used: &AtomicUsize) -> Option<Polygon>
[impl Polygon] pub fn edges<'a>(&self, all: &'a [Edge]) -> &'a [Edge]
[impl Polygon] pub fn relate(&self, all: &[Edge], live: &LiveBox, near: &mut Vec<Edge>, turns: &mut Vec<(f32, i32)>) -> Relation
pub(super) struct Marks {  }
pub(super) enum Cut { One(f32, f32), Many, }
[impl Marks] pub fn scan(&mut self, edges: &[Edge], ys: &[f32], lo: &[f32], hi: &[f32])
[impl Marks] pub fn untouched(&self, lo: &[f32], hi: &[f32], rule: FillRule) -> bool
[impl Marks] pub fn cut(&mut self, i: usize, (lo, hi): (f32, f32), y: f32, edges: &[Edge], rule: FillRule, pieces: &mut Vec<(f32, f32)>) -> Cut
```
// src/render/fast/shrink/program.rs
```rust
pub(super) const ROOT: u32 = u32::MAX;
pub(super) enum Step { Save(u32), Restore(u32), Clip(u32), Fill { shape: u32, color: [f32; 3], alpha: f32, }, }
pub(super) struct Program { pub steps: Vec<Step>, pub shapes: Vec<Shape>, pub edges: Vec<Edge>, }
pub(super) fn build_from_stream(clip_parents: &[Option<ClipId>], clip_shapes: &[u32], fills: &[([f32; 3], f32, Option<ClipId>, u32)], shapes: Vec<Shape>, edges: Vec<Edge>) -> Option<Program>
pub(super) fn build(scene: &Scene, ops: &[Op], view: &View, strict: bool) -> Option<Program>
```
// src/render/fast/shrink/shape.rs
```rust
pub(super) const SUBROWS: usize = 4;
pub(super) enum Shape { Empty, Rect { x0: f32, y0: f32, x1: f32, y1: f32, }, Circle { cx: f64, cy: f64, r: f64, }, Polygon(Polygon), Path { path: PathId, to_device: Matrix, rule: FillRule, }, }
pub(super) struct Outlines { pub edges: Vec<Edge>, }
[impl Outlines] pub fn new(width: u32, height: u32) -> Self
[impl Outlines] pub fn sharing(width: u32, height: u32, used: Arc<AtomicUsize>) -> Self
[impl Shape] pub fn new(scene: &Scene, path: PathId, to_device: &Matrix, rule: FillRule, outlines: &mut Outlines) -> Self
[impl Shape] pub(super) fn from_ref(data: PathRef<'_>, path: PathId, to_device: &Matrix, rule: FillRule, outlines: &mut Outlines) -> Self
pub(super) struct Spans { pub rows: Vec<Vec<(f32, f32)>>, }
pub(super) fn sample_y(top: usize, row: usize) -> f64
[impl Spans] pub fn compute(&mut self, scene: &Scene, edges: &[Edge], shape: &Shape, region: &Region)
pub(super) fn inside(winding: i32, rule: FillRule) -> bool
```
// src/render/fast/shrink/stream.rs
```rust
pub(crate) fn render_streaming(doc: &Document, page: &PageInfo, raws: &[&[u8]], view: &View) -> Option<Image>
```


## Unit 20: density  [medium]

Files: fast/density.rs, fast/density/check.rs, fast/density/line.rs, fast/density/zones.rs
Production lines: 1509. Test lines: 800 (test files: fast/density/tests.rs, fast/density/zones/touched_tests.rs)

Depends on: layers (Paper), src/scene, src/geom, src/view, src/image, src/pool

Gate: single opaque NonZero fill, >= MIN_NEEDLES 4096, <= 4M pixels, needle base <= 0.5 px, width ratio <= 0.1, octant dominance <= 0.4, check.rs passes (MAX_SEGMENT_DIFFERENCE 0.34, MAX_MEAN_DIFFERENCE 0.23). Path is first reduced to the loops that paint (back-and-forth bridges cancel, degenerate cubics become lines). UNIT 16384 fixed point per cell (line.rs DDA), coverage 1-exp(-area) with f32 exp. zones.rs computes exact union in tiles where the random-overlap hypothesis is bad.
Parallel: parallel_chunks with Mutex merge; integer sums, so order free.


Proof: density/tests.rs, zones/touched_tests.rs, line.rs the_unclamped_interior_adds_the_same_cells; PPM cmp on singularidad_ovillo.pdf.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MIN_NEEDLES=4096, MAX_PIXELS=1 << 22, MAX_BASE=0.5, MIN_LENGTH=0.05, MAX_WIDTH_RATIO=0.1, MAX_DOMINANCE=0.4, UNIT=16384.0, LEVEL_SHIFT=3, LEVELS_PER_AREA=UNIT / (1 << LEVEL_SHIFT) as f32, JOB=8192, SLOTS=6, BAND=64, LINES=32, SEGMENT=512, MIN_INK=0.1, FLOOR=0.001, MAX_SEGMENT_DIFFERENCE=0.34, MAX_MEAN_DIFFERENCE=0.23, POINTS=8, QUIET=0.05, FRAC=4_294_967_296.0, TILE=16, SUB=8, SAMPLES=TILE * SUB, FULL=(SUB * SUB) as u32, MAX_SIDES=8, SPARSE=48, BINS=32, WINDOW=3, ONE_DIRECTION=0.8, TWO_DIRECTIONS=0.92, MAX_ENTRIES=1 << 22, CHUNK=4096
statics: []
libm: {'powi': 2, 'exp': 2, 'ln': 2}
sorts:
parallel: ['pool::parallel_chunks@fast/density.rs:276', 'pool::parallel_chunks@fast/density.rs:591', 'pool::parallel_chunks@fast/density/zones.rs:328', 'pool::parallel_chunks@fast/density/zones.rs:359']
other: {'AtomicBool': 2, 'Mutex': 11}
uses: ['crate::geom', 'crate::geom::Point', 'crate::geom::{Matrix, Point}', 'crate::image::Image', 'crate::pool', 'crate::render::fast::layers::Paper', 'crate::scene::{Blend, ClipId, FillRule, Op, Paint, PathRef, Scene, VERB_CLOSE, VERB_CUBIC, VERB_LINE,VERB_MOVE,}', 'crate::view::View', 'line::Line', 'super::Grid', 'super::{Grid, Sheets, UNIT}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/density.rs
```rust
pub struct Density {  }
pub fn recognize(scene: &Scene, view: &View) -> Option<Density>
pub(super) fn recognize_ops(scene: &Scene, ops: &[Op], clip: Option<ClipId>, view: &View) -> Option<Density>
[impl Density] pub fn render(&self) -> Image
[impl Density] pub(super) fn render_over(&self, paper: Paper<'_>) -> Image
```
// src/render/fast/density/check.rs
```rust
pub(super) const MAX_SEGMENT_DIFFERENCE: f64 = 0.34;
pub(super) const MAX_MEAN_DIFFERENCE: f64 = 0.23;
pub(super) struct Samples {  }
[impl Samples] pub(super) fn push(&mut self, tri: &[crate::geom::Point; 3], grid: Grid)
[impl Samples] pub(super) fn merge(&mut self, other: &Samples)
pub(super) struct Statistic { pub(super) segment: f64, pub(super) mean: f64, }
[impl Statistic] pub(super) fn passes(self) -> bool
pub(super) fn compare_by(samples: &Samples, sheets: &[Sheets], grid: Grid, segments: &[usize]) -> Vec<Statistic>
pub(super) fn compare(samples: &Samples, sheets: &[Sheets], grid: Grid) -> Statistic
```
// src/render/fast/density/line.rs
```rust
pub(super) struct Line { pub(super) v: f64, pub(super) slope: f64, pub(super) weight: f64, pub(super) fall: f64, }
[impl Line] pub(super) fn partial(self, cells: &mut [u32], a: f64, b: f64, column: usize, major: usize, minor: usize)
[impl Line] pub(super) fn run(self, cells: &mut [u32], columns: Range<usize>, major: usize, minor: usize)
```
// src/render/fast/density/zones.rs
```rust
pub(super) const TILE: usize = 16;
pub(super) const FULL: u32 = (SUB * SUB) as u32;
pub(super) const MAX_SIDES: usize = 8;
pub(super) struct Loops { pub(super) needles: Vec<[f32; 6]>, pub(super) corners: Vec<[f32; 2]>, pub(super) ends: Vec<u32>, }
[impl Loops] pub(super) fn needle(&mut self, p: &[Point; 3], axis: (f64, f64), grid: Grid)
[impl Loops] pub(super) fn shape(&mut self, p: &[Point]) -> Option<()>
pub(super) struct Exact {  }
[impl Exact] pub(super) fn tile(&self, column: usize, row: usize) -> Option<&[u8; TILE * TILE]>
pub(super) fn resolve(loops: &[Loops], grid: Grid) -> Option<Exact>
```


## Unit 21: hatch-recognize  [hard]

Files: fast/hatch/mod.rs, fast/hatch/center.rs, fast/hatch/torus.rs, fast/hatch/cache.rs
Production lines: 1998. Test lines: 1480 (test files: fast/hatch/tests.rs)

Depends on: hatch-fast, hatch-fallback, src/scene, src/geom, src/view, src/image, src/pool

Family detection: <= 3 families, MAX_PERIOD_PX 1/500, ANGLE_TOLERANCE 1e-9, FREQUENCY_TOLERANCE 1e-12, RELATION_LIMIT 64, GAP_TOLERANCE 0.002. center.rs: pixel-centre model (arena ref_guiones) when all strips are >= 1 px. torus.rs: closed-form triple strip intersection. cache.rs: colour cache keyed by strip trio and delta bin (DELTA_BINS 1024) so results do not depend on thread order. mod.rs legacy subrows (SUBROWS_CANDIDATES chosen once through OnceLock). render_recognizing starts pool threads that wait on a gate while recognition runs.
Drawing has three models: center, fast (needs phases_synchronized), fallback; plus legacy.


Proof: hatch/tests.rs (synthetic_families_match_exact_mode, byte_identical_with_one_thread_and_all, torus_area_matches_fine_grid, a_hatch_inside_a_page_form...); PPM cmp on singularidad_guiones.pdf and variants.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_FAMILIES=3, SUBROWS_CANDIDATES=[2, 4, 8, 16, 32, 64, 128, 256], SUBROWS_ERROR_TARGET=3.2, MAX_PERIOD_PX=1.0 / 500.0, RELATION_LIMIT=64.0, SPAN_AVERAGE_LIMIT=0.05, GAP_TOLERANCE=0.002, ANGLE_TOLERANCE=1e-9, FREQUENCY_TOLERANCE=1e-12, MIN_STRIP_WIDTH=1.0, CONTIGUOUS=1e-9, DELTA_BINS=1024, EMPTY_KEY=(u16::MAX as u128) << 96, NO_STRIP=u32::MAX
statics: ['fast/hatch/mod.rs:43 subrows: OnceLock<usize>,', 'fast/hatch/mod.rs:200 subrows: OnceLock::new(),']
libm: {'hypot': 8}
sorts:
   fast/hatch/mod.rs:1224 strips.sort_by(|a, b| a.lo.total_cmp(&b.lo));
parallel: ['pool::thread_count@fast/hatch/mod.rs:355', 'pool::parallel_chunks@fast/hatch/mod.rs:357']
other: {'Mutex': 1}
uses: ['cache::{ColorCache, DELTA_BINS, NO_STRIP, color_key}', 'crate::geom', 'crate::geom::{Matrix, Point}', 'crate::image::Image', 'crate::pool', 'crate::scene', 'crate::scene::PaintId', 'crate::scene::PathId', 'crate::scene::StateId', 'crate::scene::StrokeId', 'crate::scene::{Blend, ClipId, LineCap, Op, Paint, Scene, Segment}', 'crate::view::View', 'super::{Family, Hatch}', 'torus::{torus_covariation_average, torus_intersection}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/hatch/mod.rs
```rust
pub struct Hatch {  }
pub fn recognize_and_render(scene: &Scene, view: &View) -> Option<Image>
pub fn recognize(scene: &Scene, view: &View) -> Option<Hatch>
pub(super) fn recognize_ops(scene: &Scene, ops: &[Op], clip: Option<ClipId>, view: &View) -> Option<Hatch>
[impl Hatch] pub(super) fn render_over(mut self, under: &Image) -> Image
[impl Hatch] pub fn render(&self) -> Image
pub(super) fn clip_chain_covers(scene: &Scene, clip: Option<ClipId>, view: &View) -> bool
```
// src/render/fast/hatch/center.rs
```rust
pub(super) const MIN_STRIP_WIDTH: f64 = 1.0;
pub(super) fn eligible(families: &[Family]) -> bool
pub(super) struct Center {  }
[impl Center] pub(super) fn new(hatch: &Hatch) -> Self
[impl Center] pub(super) fn render_row(&self, row: usize, out: &mut [u8])
```
// src/render/fast/hatch/torus.rs
```rust
pub(super) fn uniform_sum_cdf(t: f64, a: f64, b: f64) -> f64
pub(super) fn torus_intersection(p0: f64, p1: f64, p2: f64, delta: f64) -> f64
pub(super) fn torus_covariation_primitive(p0: f64, p1: f64, p2: f64, delta: f64) -> f64
pub(super) fn torus_covariation_average(p0: f64, p1: f64, p2: f64, delta_start: f64, span: f64) -> f64
```
// src/render/fast/hatch/cache.rs
```rust
pub(super) const DELTA_BINS: usize = 1024;
pub(super) const NO_STRIP: u32 = u32::MAX;
pub(super) fn color_key(s0: u32, s1: u32, s2: u32, bin: u16) -> u128
pub(super) struct ColorCache {  }
[impl ColorCache] pub(super) fn with_capacity(expected: usize) -> Self
[impl ColorCache] pub(super) fn get(&self, key: u128) -> Option<[f32; 3]>
[impl ColorCache] pub(super) fn insert(&mut self, key: u128, value: [f32; 3])
```


## Unit 22: hatch-fast  [medium]

Files: fast/hatch/fast.rs
Production lines: 1049. Test lines: 11 (inline test modules)

Depends on: hatch-recognize, hatch-fallback (declared here via #[path]), src/pool, src/sys (threads wait/spin_wait), src/view, src/image

Per row and subrow: ink area and first harmonic per tilted family, multilinear base colour plus toroidal covariation (COVARIANCE_SCALE 0.99). DYNAMIC_BAND_ROWS 8 claimed by workers (Latecomers, AtomicUsize), Gate with Mutex+Condvar and AtomicBool spin, GateGuard Drop. FILL_BLOCK 4 manual vector blocks: keep the same evaluation order.


Proof: hatch/tests.rs synchronized_phases_use_coverage_path_and_match_exact, render_while_recognizing_matches_one_thread; PPM cmp.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: EPS=1e-12, COVARIANCE_SCALE=0.99, NONE_STRIP=u32::MAX, RIGHT_ONLY=4, DYNAMIC_BAND_ROWS=8, MARGIN=2, TAIL=FILL_BLOCK + 4, FILL_BLOCK=4
statics: []
libm: {'sin': 4, 'cos': 3}
sorts:
   fast/hatch/fast.rs:641 cuts[..cut_count].sort_by(|a, b| a.total_cmp(b));
parallel: ['pool::thread_count@fast/hatch/fast.rs:175', 'pool::run_workers@fast/hatch/fast.rs:181', 'pool::thread_count@fast/hatch/fast.rs:236', 'pool::Latecomers@fast/hatch/fast.rs:249', 'pool::scoped@fast/hatch/fast.rs:250']
other: {'Arc': 5, 'Mutex': 3, 'AtomicUsize': 2, 'Condvar': 1, 'AtomicBool': 1, 'sys::threads': 2, 'impl Drop': 1}
uses: ['crate::image::Image', 'crate::pool', 'crate::sys::threads::spin_wait', 'crate::sys::threads::wait', 'crate::view::View', 'super::{Hatch, MAX_FAMILIES, Relation}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/hatch/fast.rs
```rust
pub(super) fn render_fast(hatch: &Hatch) -> Image
pub(super) fn phases_synchronized(hatch: &Hatch) -> bool
pub(super) fn render_center(hatch: &Hatch) -> Image
pub(super) fn render_recognizing(view: &crate::view::View, recognize: impl FnOnce() -> Option<Hatch>) -> Option<Image>
```


## Unit 23: hatch-fallback  [medium]

Files: fast/hatch/fast_fallback.rs
Production lines: 1611. Test lines: 4 (inline test modules)

Depends on: hatch-recognize, src/pool, src/image

Boundaries are swept in order and the colour composed once per cell; cuts sorted with stable sort_by total_cmp. Parallel chunks over rows with Mutex-held buffers.


Proof: hatch/tests.rs (non synchronized cases), finish_row_bytes; PPM cmp on guiones pages with incommensurate periods.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: EPS=1e-12, COVARIANCE_SCALE=0.99, NONE_STRIP=u32::MAX
statics: []
libm: {}
sorts:
   fast/hatch/fast_fallback.rs:1302 cuts[..cut_count].sort_by(|a, b| a.total_cmp(b));
parallel: ['pool::thread_count@fast/hatch/fast_fallback.rs:161', 'pool::parallel_chunks@fast/hatch/fast_fallback.rs:186']
other: {'Mutex': 3}
uses: ['crate::image::Image', 'crate::pool', 'crate::render::fast::hatch', 'super::super::{Hatch, MAX_FAMILIES, Relation, Strip, find_active}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/hatch/fast_fallback.rs
```rust
pub(in crate::render::fast::hatch) fn render_fast(hatch: &Hatch) -> Image
```


## Unit 24: mandelbrot  [medium]

Files: fast/mandelbrot.rs, fast/mandelbrot/lanes.rs, fast/mandelbrot/steps.rs, fast/mandelbrot/tiles.rs
Production lines: 1050. Test lines: 377 (inline test modules)

Depends on: layers (Paper, clip_covers_view), src/function (mandelbrot_plan), src/shading, src/scene, src/pool, src/pauses, src/sys (threads::wait), src/view, src/image, src/error

Recognition: function.batch().mandelbrot_plan() (semantic match of the compiled loop), up to MAX_FORMS 8. Cardioid and period-2 disc painted black directly; lanes (LANES 8, STEPS 4) with TOLERANCE 1e-2 candidate cycles confirmed by attracting_cycle (Newton, CYCLE_RESIDUAL 1e-24); tiles.rs LEVELS [8,1], states in AtomicU32. COLOR_TABLE 2048; sin_cos_full is a hand polynomial: copy coefficients and order. cos/sin of sample offsets come from libm. steps.rs: stage barrier by completed jobs with abort on death.
Errors: Some(Err) propagates to the page.


Proof: mandelbrot.rs render_matches_scalar_loop_on_every_kind_of_domain, late_escaping_pixels, boundary ring; lanes_match_scalar_loop; PPM cmp on singularidad_oraculo.pdf.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_FORMS=8, TAU=std::f64::consts::TAU, LANES=8, STEPS=4, TOLERANCE=1e-2, TOLERANCE_DROP=1e-3, TOLERANCE_FLOOR=1e-13, MULTIPLIER_LIMIT=0.999, CYCLE_RESIDUAL=1e-24, NEWTON_STEPS=8, LOW_MANTISSA=((1 << 52) - 1) >> 2, PREPASS_STEPS=8, LEVELS=[8, 1], COLOR_TABLE=2048, COLOR_ROWS=8, UNKNOWN=0, WHITE=1, BLACK=2, ESCAPED=3
statics: []
libm: {'cos': 1, 'sin': 1}
sorts:
parallel: ['pool::thread_count@fast/mandelbrot/tiles.rs:262', 'pool::Latecomers@fast/mandelbrot/tiles.rs:312', 'pool::scoped@fast/mandelbrot/tiles.rs:313']
other: {'AtomicUsize': 3, 'Condvar': 3, 'Mutex': 5, 'sys::threads': 1, 'AtomicU32': 3}
uses: ['crate::error::Error', 'crate::geom::Matrix', 'crate::image::Image', 'crate::pauses', 'crate::pauses::{Point, pause_at}', 'crate::pool', 'crate::render::fast::layers', 'crate::render::fast::layers::Paper', 'crate::render::fast::layers::{Paper, clip_covers_view}', 'crate::scene', 'crate::scene::{Blend, ClipId, Op, Scene}', 'crate::shading::ShadingKind', 'crate::sys::threads::wait', 'crate::view::View', 'super::lanes::{Lanes, Outcome, Point, Prepass}', 'super::steps::Steps', 'super::{RenderParams, color_from_count_into, in_main_components}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/mandelbrot.rs
```rust
pub(super) struct RenderParams {  }
pub(super) fn try_render(scene: &Scene, view: &View) -> Option<Result<Image, Error>>
pub(super) fn recognize_ops(scene: &Scene, ops: &[Op], clip: Option<ClipId>, view: &View) -> Option<RenderParams>
pub(super) fn render(params: &RenderParams, paper: Paper<'_>) -> Result<Image, Error>
```
// src/render/fast/mandelbrot/lanes.rs
```rust
pub(super) const LANES: usize = 8;
pub(super) struct Point { pub(super) tag: u32, pub(super) c: (f64, f64), }
[impl Point] pub(super) fn new(tag: u32, cx: f64, cy: f64) -> Self
pub(super) enum Outcome { Escaped(u32), Black, }
pub(super) struct Lanes {  }
[impl Lanes] pub(super) fn new(threshold: u32) -> Self
[impl Lanes] pub(super) fn run(&mut self, mut next: impl FnMut() -> Option<Point>, mut done: impl FnMut(u32, Outcome))
pub(super) struct Prepass {  }
[impl Prepass] pub(super) fn new(threshold: u32) -> Self
[impl Prepass] pub(super) fn push(&mut self, point: Point, survivors: &mut Vec<Point>, done: &mut impl FnMut(u32, Outcome))
[impl Prepass] pub(super) fn flush(&mut self, survivors: &mut Vec<Point>, done: &mut impl FnMut(u32, Outcome))
```
// src/render/fast/mandelbrot/steps.rs
```rust
pub(super) struct Steps<const N: usize> {  }
[impl<const N: usize> Steps<N>] pub(super) fn claim(&self, step: usize) -> usize
[impl<const N: usize> Steps<N>] pub(super) fn finish(&self, step: usize, count: usize, total: usize) -> bool
[impl<const N: usize> Steps<N>] pub(super) fn abort_on_panic(&self) -> AbortOnPanic<'_, N>
pub(super) struct AbortOnPanic<'a, const N: usize>(&'a Steps<N>);
```
// src/render/fast/mandelbrot/tiles.rs
```rust
pub(super) fn render(params: &RenderParams, rgb: &mut [u8], paper: Paper<'_>)
pub(super) fn render_with_threads(params: &RenderParams, rgb: &mut [u8], threads: usize, paper: Paper<'_>)
```


## Unit 25: layers  [medium]

Files: fast/layers.rs, fast/layers/form.rs
Production lines: 956. Test lines: 907 (test files: fast/layers/tests.rs, fast/layers/tests/pieces.rs, fast/layers/tests/recognizers.rs)

Depends on: fast-compositing, fast-plan-dispatch, stream-image, density, shrink, hatch-recognize, mandelbrot, mesh-accel, src/scene, src/geom, src/view, src/image

Gate: root >= 2 ops, no bbox, not isolated/knockout group; peel up to MAX_PIECES 4 plain ops below and above; cores: density or oracle (single op), shrink, hatch, mesh. Paint order P, core on P's paper (Paper::Color or Paper::Image), then S. form.rs unwraps a single no-op Form for hatches. DEEP_CLIPS 32, EDGE 1e-6, hypot.
Blood: Scene is cloned and edited (HashMaps to remap ids); without freeing, keep an eye on memory.


Proof: layers/tests.rs and tests/{pieces,recognizers}.rs (composed_matches_general); PPM cmp on mixed pages.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_PIECES=4, DEEP_CLIPS=32, WHITE=Paper::Color([1.0; 3]), EDGE=1e-6
statics: []
libm: {'hypot': 2}
sorts:
parallel: []
other: {'HashMap': 13}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::{Matrix, Point, Rect}', 'crate::image::Image', 'crate::render::fast::hatch', 'crate::scene', 'crate::scene::Clip', 'crate::scene::FillRule::NonZero', 'crate::scene::MatrixId', 'crate::scene::PathBuilder::new', 'crate::scene::RunId', 'crate::scene::{Blend, ClipId, Node, Op, Paint, PaintId, PathId, Scene, Segment, State, StateId,}', 'crate::scene::{Blend, Op, Scene}', 'crate::view::View', 'super::{MAX_PIECES, peel}', 'super::{band, density, hatch, mandelbrot, mesh, plan, shrink, stream_image}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/layers.rs
```rust
pub(crate) enum Paper<'a> { Color([f32; 3]), Image(&'a [u8]), }
[impl<'a> Paper<'a>] pub(crate) const WHITE: Paper<'static> = Paper::Color([1.0; 3]);
[impl<'a> Paper<'a>] pub(super) fn of(under: &'a Image) -> Self
[impl<'a> Paper<'a>] pub(crate) fn uniform(self) -> Option<[f32; 3]>
[impl<'a> Paper<'a>] pub(crate) fn uniform_bytes(self) -> Option<[u8; 3]>
[impl<'a> Paper<'a>] pub(crate) fn bytes(self, index: usize) -> [u8; 3]
pub(super) fn uniform_color(rgb: &[u8]) -> Option<[u8; 3]>
pub(super) fn render(scene: &Scene, view: &View) -> Result<Option<Image>, Error>
pub(super) fn clip_covers_view(scene: &Scene, id: ClipId, view: &View) -> bool
```
// src/render/fast/layers/form.rs
```rust
pub(super) fn page_hatch<'a>(scene: &'a Scene, view: &View) -> Option<(&'a [Op], View)>
pub(super) fn render(scene: &Scene, view: &View, ops: &[Op]) -> Result<Option<Image>, Error>
```


## Unit 26: memo-compile  [medium]

Files: fast/memo/mod.rs, fast/memo/analysis.rs, fast/memo/compile.rs, fast/memo/types.rs, fast/memo/layered.rs
Production lines: 1652. Test lines: 1278 (test files: fast/memo/tests.rs, fast/memo/layered_tests.rs, fast/memo/seam_tests.rs)

Depends on: memo-sample, pyramid-plan, exact-geometry, exact-stroke, exact-geometry (blend.rs), src/scene, src/shading, src/view, src/image, src/error

analysis.rs: >= 2 nodes, non-root isolated non-knockout group with bbox, effective repeats >= 2. compile.rs: pyramid first (when averaging is not allowed: leaf_count < MIN_LEAVES 256 with a non-Normal or masked template -> None), else layered stack, else textures. MAX_DEPTH 300, TEXEL_DENSITY 16, TEXTURE_MAX_EXTENT 80, MAX_TEXELS 8e6, MIN_TEXTURE_SIDE 64, MAX_PYRAMIDS 8, MAX_ATTEMPTS 32. layered.rs falls back to the general subset renderer for non-pyramid runs and renounces on non-Normal blends above content. MemoPlan stores a cloned Scene. Errors propagate.


Proof: memo/tests.rs, layered_tests.rs, seam_tests.rs; PPM cmp on fractal/infinito pages.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: TEXEL_DENSITY=16.0, TEXTURE_MAX_EXTENT=80.0, MAX_TEXELS=8_000_000, MIN_TEXTURE_SIDE=64.0, MAX_DEPTH=300, MAX_PYRAMIDS=8, MAX_ATTEMPTS=32
statics: []
libm: {'hypot': 1}
sorts:
parallel: []
other: {'VecDeque': 2, 'HashMap': 13, 'HashSet': 7, 'Arc': 17}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::Matrix', 'crate::geom::{Matrix, Point, Rect}', 'crate::geom::{Matrix, Rect}', 'crate::image::Image', 'crate::render::blend::blend', 'crate::render::exact::geometry', 'crate::render::exact::geometry::{FillShape, StrokeShape}', 'crate::scene', 'crate::scene::ClipId', 'crate::scene::LineCap::Butt', 'crate::scene::LineCap::Round', 'crate::scene::LineCap::Square', 'crate::scene::LineJoin::Bevel', 'crate::scene::LineJoin::Miter', 'crate::scene::LineJoin::Round', 'crate::scene::MatrixId', 'crate::scene::Op', 'crate::scene::PaintId', 'crate::scene::Scene', 'crate::scene::{Blend, ClipId, FillRule, Node, NodeId, Op, Paint, PathBuilder, PathId, Scene, Segment,ShadingId, StateId, StrokeId, StrokeStyle,}', 'crate::scene::{Blend, FillRule}', 'crate::scene::{Blend, NodeId, Op, Paint, Scene, ShadingId, StateId}', 'crate::scene::{Blend, Op, Paint, Scene}', 'crate::shading::ShadingKind', 'crate::shading::ShadingKind::Axial', 'crate::shading::ShadingKind::FunctionBased', 'crate::shading::ShadingKind::LatticeMesh', 'crate::shading::ShadingKind::Radial', 'crate::view::View', 'pyramid::Timings as MemoTimings', 'super::analysis::{Layout, analyze}', 'super::pyramid', 'super::render::render_general_subset', 'super::types::{ClipData, CompiledOp, CompiledState, MaskNode, MaskUse, MemoPlan, NodePlan, ShadeEval,SimpleMask,}', 'super::types::{TextureSpec, norm}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/memo/mod.rs
```rust
pub struct Memo {  }
pub fn recognize(scene: &Scene, view: &View) -> Option<Memo>
[impl Memo] pub fn render(&self) -> Result<Image, Error>
[impl Memo] pub fn render_timed(&self) -> Result<(Image, MemoTimings), Error>
```
// src/render/fast/memo/analysis.rs
```rust
pub(super) const TEXEL_DENSITY: f64 = 16.0;
pub(super) const TEXTURE_MAX_EXTENT: f64 = 80.0;
pub(super) const MAX_TEXELS: u64 = 8_000_000;
pub(super) struct Layout { pub(super) before: Vec<Op>, pub(super) after: Vec<Op>, pub(super) span: Vec<Op>, pub(super) node_ids: Vec<NodeId>, pub(super) node_index: Vec<usize>, pub(super) textures: Vec<Option<TextureSpec>>, }
pub(super) fn analyze(scene: &Scene, view: &View) -> Option<Layout>
```
// src/render/fast/memo/compile.rs
```rust
pub(super) fn compile(scene: &Scene, view: &View) -> Option<MemoPlan>
```
// src/render/fast/memo/types.rs
```rust
pub(super) type Sample = [f32; 4];
pub(super) struct ClipData { pub(super) shape: Option<Arc<FillShape>>, pub(super) fast: Option<Arc<super::point_shape::FastFill>>, pub(super) rule: FillRule, pub(super) inv: Matrix, }
pub(super) struct MaskUse { pub(super) mask: usize, pub(super) inv: Matrix, }
pub(super) struct CompiledState { pub(super) clips: Vec<ClipData>, pub(super) blend: Blend, pub(super) alpha: f32, pub(super) mask: Option<MaskUse>, }
pub(super) struct ShadeEval { pub(super) shading: usize, pub(super) to_shade: Matrix, pub(super) to_domain: Matrix, pub(super) bbox: Option<Rect>, }
pub(super) enum CompiledOp { Child { child: usize, inv: Matrix, placed: Rect, state: CompiledState, }, Fill { shape: Arc<FillShape>, inv: Matrix, rule: FillRule, color: [f32; 3], state: CompiledState, }, Stroke { shape: Arc<StrokeShape>, inv: Matrix, color: [f32; 3], state: CompiledState, }, Shade { eval: ShadeEval, state: CompiledState, }, }
pub(super) struct TextureSpec { pub(super) width: u32, pub(super) height: u32, }
pub(super) struct Texture { pub(super) bbox: Rect, pub(super) width: u32, pub(super) height: u32, pub(super) dx: f64, pub(super) dy: f64, pub(super) data: Vec<Sample>, }
[impl Texture] pub(super) fn lookup(&self, p: Point) -> Sample
pub(super) struct NodePlan { pub(super) bbox: Rect, pub(super) ops: Vec<CompiledOp>, pub(super) texture: Option<TextureSpec>, }
pub(super) struct MaskNode { pub(super) bbox: Option<Rect>, pub(super) simple: Option<SimpleMask>, pub(super) ops: Vec<CompiledOp>, }
pub(super) struct SimpleMask { pub(super) eval: ShadeEval, pub(super) alpha: f32, }
pub(super) struct MemoPlan { pub(super) nodes: Vec<NodePlan>, pub(super) root_ops: Vec<CompiledOp>, pub(super) masks: Vec<MaskNode>, pub(super) before: Vec<crate::scene::Op>, pub(super) after: Vec<crate::scene::Op>, pub(super) pyramid: Option<super::pyramid::Plan>, pub(super) stack: Option<super::layered::Stack>, }
pub(super) fn composite(pixel: &mut Sample, source: [f32; 3], alpha: f32, mode: Blend)
pub(super) fn luminance(pixel: &Sample) -> f32
pub(super) fn norm(matrix: &Matrix) -> f64
```
// src/render/fast/memo/layered.rs
```rust
pub(super) struct Stack {  }
pub(super) fn compile(scene: &Scene, view: &View) -> Option<Stack>
pub(super) fn render(scene: &Scene, view: &View, stack: &Stack) -> Result<Image, Error>
```


## Unit 27: memo-sample  [medium]

Files: fast/memo/point_shape.rs, fast/memo/eval.rs, fast/memo/texture.rs, fast/memo/render.rs
Production lines: 1707. Test lines: 88 (inline test modules)

Depends on: memo-compile (types), exact-geometry, exact-stroke, src/function, src/scene, src/pool, src/sys (grid_cells2), src/view, src/image

point_shape.rs copies exact-mode flattening (same tolerance and subdivision) and adds a grid of local edges plus left winding. eval.rs evaluates compiled ops and masks at a point; texture.rs builds sample textures (parallel_map); render.rs: 16..256 samples per pixel (INITIAL 16, BATCH 16), stop at STDERR 0.6, R2 offsets 0.7548776662466927 / 0.5698402909980532. The stopping rule is float-exact sensitive: keep accumulation order.
Uses a stable sort on events by x.


Proof: point_shape.rs grid_matches_direct_winding; memo/tests.rs random_repeated_groups_match_exact; PPM cmp.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: FLATTEN_FRACTION=2e-6, MAX_FLATTEN_DEPTH=40, DEFAULT_CELLS=Cells {, INITIAL_SAMPLES=16, SAMPLE_BATCH=16, MAX_SAMPLES=256, STDERR_TOLERANCE=0.6, R2_ALPHA_X=0.7548776662466927, R2_ALPHA_Y=0.5698402909980532
statics: []
libm: {'hypot': 1}
sorts:
   fast/memo/point_shape.rs:487 events.sort_by(|a, b| a.0.total_cmp(&b.0));
parallel: ['pool::parallel_map@fast/memo/texture.rs:58', 'pool::parallel_map@fast/memo/render.rs:199']
other: {'sys::grid_cells2': 1}
uses: ['crate::error::Error', 'crate::function::BatchFunction', 'crate::geom', 'crate::geom::Matrix', 'crate::geom::Point', 'crate::geom::Point::new', 'crate::geom::Rect', 'crate::geom::{Matrix, Point}', 'crate::geom::{Point, Rect}', 'crate::image::Image', 'crate::pool', 'crate::render::exact::geometry', 'crate::render::exact::geometry::FillShape', 'crate::render::exact::geometry::Run', 'crate::render::exact::geometry::StrokeShape', 'crate::render::exact::geometry::{Run, Scratch as GeomScratch}', 'crate::scene', 'crate::scene::Scene', 'crate::scene::{Blend, Op, Scene}', 'crate::scene::{FillRule, Scene}', 'crate::scene::{FillRule, Segment}', 'crate::shading::ShadingKind::Axial', 'crate::shading::ShadingKind::FunctionBased', 'crate::shading::ShadingKind::LatticeMesh', 'crate::shading::ShadingKind::Radial', 'crate::sys::grid_cells2', 'crate::view::View', 'super::eval::{Scratch, eval_mask, eval_node_point, rect_contains}', 'super::eval::{Scratch, eval_node_point}', 'super::texture::build_textures', 'super::types::MemoPlan', 'super::types::{ClipData, CompiledOp, MemoPlan, Sample, Texture, composite}', 'super::types::{CompiledOp, MaskUse, MemoPlan, Sample, ShadeEval, Texture, composite, luminance,}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/memo/point_shape.rs
```rust
pub(super) fn path_bbox(segments: &[Segment]) -> Option<Rect>
pub(super) struct Cells { pub(super) min: usize, pub(super) max: usize, }
pub(super) const DEFAULT_CELLS: Cells = Cells { min: 4096, max: 65536, };
pub(super) struct FastFill {  }
[impl FastFill] pub(super) fn build(segments: &[Segment]) -> Self
[impl FastFill] pub(super) fn build_with(segments: &[Segment], min_tolerance: f64, cells: Cells) -> Self
[impl FastFill] pub(super) fn contains_all(&self, points: &[crate::geom::Point], rule: FillRule) -> [u64; 2]
[impl FastFill] pub(super) fn contains_mask(&self, points: &[crate::geom::Point], mask: [u64; 2], rule: FillRule) -> [u64; 2]
[impl FastFill] pub(super) fn bounds(&self) -> Option<Rect>
[impl FastFill] pub(super) fn contains(&self, p: Point, rule: FillRule) -> bool
```
// src/render/fast/memo/eval.rs
```rust
pub(super) struct Scratch { pub(super) geom: GeomScratch, pub(super) ranges: Vec<Range<usize>>, pub(super) temp: Vec<Range<usize>>, }
pub(super) fn rect_contains(rect: &Rect, p: Point) -> bool
pub(super) fn shade_color(scene: &Scene, eval: &ShadeEval, p: Point) -> Option<[f32; 3]>
pub(super) fn eval_mask(scene: &Scene, plan: &MemoPlan, built: &[Option<Texture>], mask_use: MaskUse, p: Point, scratch: &mut Scratch) -> f32
pub(super) fn eval_ops_into(ops: &[CompiledOp], p: Point, scene: &Scene, plan: &MemoPlan, built: &[Option<Texture>], scratch: &mut Scratch, canvas: &mut Sample)
pub(super) fn eval_node_point(scene: &Scene, plan: &MemoPlan, built: &[Option<Texture>], node_idx: usize, p: Point, scratch: &mut Scratch) -> Sample
```
// src/render/fast/memo/texture.rs
```rust
pub(super) fn build_textures(scene: &Scene, plan: &MemoPlan) -> Result<BuiltTextures, Error>
```
// src/render/fast/memo/render.rs
```rust
pub(super) fn render_general_subset(scene: &Scene, view: &View, ops: &[Op], background: Option<&[u8]>) -> Result<Image, Error>
pub(super) fn render(scene: &Scene, view: &View, plan: &MemoPlan) -> Result<Image, Error>
```


## Unit 28: pyramid-plan  [medium]

Files: fast/memo/pyramid/mod.rs, fast/memo/pyramid/plan.rs, fast/memo/pyramid/leaf.rs
Production lines: 1103. Test lines: 0

Depends on: memo-compile (types), memo-sample (point_shape), exact-geometry, exact-stroke, pyramid-points, pyramid-lod, src/font, src/function (FunctionKind), src/scene, src/shading

plan.rs: compile / compile_parts require each level to apply the same placement list (same_matrix, same_rect, same_parent_op...). MAX_LEVELS 64, MIN_LEAVES 256. leaf.rs: LeafModelDef (fill/stroke/shade/glyph shapes) with ShapeCache; FLATTEN_PX 0.02, COARSE_FRACTION 3e-4. mod.rs chooses lod::render_timed when cacheable, else the point estimator.


Proof: memo/tests.rs through the dispatcher; compare chosen strategy (log in both) and PPM.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_LEVELS=64, MIN_LEAVES=256, FLATTEN_PX=0.02, COARSE_FRACTION=3e-4, SMALL_SHAPE_PX=64.0, SMALL_CELLS=Cells { min: 64, max: 256 }
statics: []
libm: {'powi': 1, 'hypot': 1}
sorts:
parallel: []
other: {'HashMap': 10, 'Arc': 14}
uses: ['crate::font', 'crate::function::FunctionKind', 'crate::geom', 'crate::geom::Rect', 'crate::geom::{Matrix, Rect}', 'crate::render::exact::geometry::StrokeShape', 'crate::scene', 'crate::scene::FillRule', 'crate::scene::Paint::Rgb', 'crate::scene::PaintId', 'crate::scene::ShadingId', 'crate::scene::SoftMask', 'crate::scene::StrokeId', 'crate::scene::StrokeStyle', 'crate::scene::{Blend, Node, NodeId, Op, Paint, Scene, Segment, StateId}', 'crate::scene::{FillRule, NodeId, Op, PathId, Scene, Segment}', 'crate::shading::ShadingKind', 'crate::view::View', 'lod::{cacheable, render_over}', 'plan::{MIN_LEAVES, Plan, compile, compile_parts}', 'render::Timings', 'render::{render_plan, render_timed}', 'super::MAX_LEVELS', 'super::leaf::{self, LeafModelDef, ShapeCache}', 'super::plan::{self, MaskDef, PyState}', 'super::super::point_shape::FastFill', 'super::super::point_shape::{Cells, DEFAULT_CELLS, FastFill, path_bbox}', 'super::super::types::ShadeEval', 'super::super::types::norm', 'super::super::types::{ClipData, ShadeEval, norm}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/memo/pyramid/mod.rs
```rust
pub(super) const MAX_LEVELS: usize = 64;
```
// src/render/fast/memo/pyramid/plan.rs
```rust
pub(crate) struct MaskDef { pub bbox: Option<Rect>, pub to_domain: Matrix, pub cx: f64, pub cy: f64, pub inv_r1: f64, pub n: f64, pub alpha: f32, }
pub(crate) struct MaskRef { pub mask: usize, pub to_mask_node: Matrix, }
pub(crate) struct PyState { pub clips: Vec<ClipData>, pub blend: Blend, pub alpha: f32, pub mask: Option<MaskRef>, }
pub(crate) struct TemplateOp { pub inv: Matrix, pub placed: Rect, pub state: PyState, }
pub(crate) struct BottomOp { pub leaf: usize, pub inv: Matrix, pub placed: Rect, }
pub(crate) struct GlyphShape { pub(super) inv: Matrix, pub(super) bbox: Option<Rect>, pub(super) fast: Arc<FastFill>, }
pub(crate) enum RootKind { Glyphs { shapes: Vec<GlyphShape>, bbox: Option<Rect>, color: [f32; 3], }, Fill { fast: Arc<FastFill>, inv: Matrix, rule: crate::scene::FillRule, color: [f32; 3], }, Stroke { shape: Arc<crate::render::exact::geometry::StrokeShape>, inv: Matrix, color: [f32; 3], }, Shade { eval: ShadeEval, }, }
pub(crate) struct RootOp { pub(super) state: PyState, pub(super) kind: RootKind, }
pub(crate) const MIN_LEAVES: u64 = 256;
pub(crate) struct Plan { pub top_inv: Matrix, pub root_inv: Matrix, pub device_to_root: Matrix, pub base_bbox: Rect, pub template: Vec<TemplateOp>, pub bottom: Vec<BottomOp>, pub leaves: Vec<LeafModelDef>, pub masks: Vec<MaskDef>, pub template_count: usize, pub joins: Vec<bool>, pub root_before: Vec<RootOp>, pub root_after: Vec<RootOp>, }
[impl Plan] pub(crate) fn leaf_count(&self) -> u64
[impl Plan] pub(crate) fn averaging_allowed(&self) -> bool
pub(super) fn mask_index(scene: &Scene, node_id: NodeId, masks: &mut Vec<MaskDef>, map: &mut HashMap<usize, usize>) -> Option<usize>
pub(super) fn compile_state(scene: &Scene, state_id: StateId, stroke: bool, clip_shapes: Option<&mut ShapeCache>, masks: &mut Vec<MaskDef>, map: &mut HashMap<usize, usize>) -> Option<PyState>
pub(crate) fn compile(scene: &Scene, view: &View, layout: &super::super::analysis::Layout) -> Option<Plan>
pub(crate) fn compile_parts(scene: &Scene, view: &View, span: &Op, before: &[Op], after: &[Op]) -> Option<Plan>
```
// src/render/fast/memo/pyramid/leaf.rs
```rust
pub(super) struct ShapeCache {  }
pub(crate) enum LeafKindDef { Fill { fast: Arc<FastFill>, inv: Matrix, rule: FillRule, color: [f32; 3], }, Stroke { shape: Arc<StrokeShape>, inv: Matrix, color: [f32; 3], }, Shade { eval: ShadeEval, }, }
pub(crate) struct LeafOpDef { pub(super) kind: LeafKindDef, pub(super) state: PyState, pub(super) bounds: Option<crate::geom::Rect>, }
pub(crate) struct LeafModelDef { pub(super) content_bounds: Rect, pub(super) ops: Vec<LeafOpDef>, }
[impl ShapeCache] pub(super) fn with_device_scale(device_scale: f64) -> Self
[impl ShapeCache] pub(super) fn set_device_scale(&mut self, device_scale: f64)
[impl ShapeCache] pub(super) fn fill(&mut self, scene: &Scene, path: PathId, to_node: &Matrix) -> Option<Arc<FastFill>>
[impl ShapeCache] pub(super) fn build_fill(&self, segments: &[Segment], to_node: &Matrix) -> FastFill
[impl ShapeCache] pub(super) fn stroke(&mut self, scene: &Scene, path: PathId, style: crate::scene::StrokeId, to_node: &Matrix) -> Option<Arc<StrokeShape>>
pub(super) fn compile_leaf(scene: &Scene, node_id: NodeId, cache: &mut ShapeCache, masks: &mut Vec<MaskDef>, map: &mut HashMap<usize, usize>) -> Option<LeafModelDef>
```


## Unit 29: pyramid-points  [hard]

Files: fast/memo/pyramid/render.rs, fast/memo/pyramid/deferred.rs
Production lines: 2221. Test lines: 0

Depends on: pyramid-plan, pyramid-tiled, memo-sample (eval, types), exact-geometry, exact-stroke, src/function, src/scene, src/pool, src/view, src/image, src/error

render.rs: DEFAULT_SAMPLES 96, DEFAULT_SEED 0 (env override), build_pixel_tree prunes by boxes, per-sample composite, push_pixel_bytes. deferred.rs records events per sample then evaluates shadings in batches (CHUNK_PIXELS 128, event codes EV_*). powf used in colour paths: system libm.


Proof: memo tests versus exact; PPM cmp at 1 and 96 samples.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: DEFAULT_SAMPLES=96, DEFAULT_SEED=0, MAX_PRUNE_BRANCH=64, _=assert!(DEFAULT_SAMPLES > 0), EV_OP=0, EV_SHADE=1, EV_PUSH=2, EV_POP=3, EV_FACTOR=4, EV_CHAIN=5, CHUNK_PIXELS=128, MAX_DEPTH=super::MAX_LEVELS + 2
statics: []
libm: {'powf': 1}
sorts:
parallel: ['pool::parallel_map@fast/memo/pyramid/render.rs:1378']
other: {'env::var': 1}
uses: ['crate::error::Error', 'crate::function::BatchFunction', 'crate::geom', 'crate::geom::Point', 'crate::geom::{Matrix, Point, Rect}', 'crate::image::Image', 'crate::pool', 'crate::render::exact::geometry::Run', 'crate::render::exact::geometry::Scratch', 'crate::render::exact::geometry::Scratch as GeomScratch', 'crate::render::exact::geometry::StrokeShape', 'crate::scene', 'crate::scene::{Blend, FillRule, Op, Scene}', 'crate::scene::{Blend, FillRule, Scene}', 'crate::shading::ShadingKind::Axial', 'crate::shading::ShadingKind::FunctionBased', 'crate::shading::ShadingKind::LatticeMesh', 'crate::shading::ShadingKind::Radial', 'crate::view::View', 'super::leaf::{LeafKindDef, LeafModelDef}', 'super::plan::{Plan, PyState, RootKind, RootOp}', 'super::plan::{Plan, RootKind}', 'super::render::{EvalCtx, Prefix, PruneChild, PruneNode, RunState, Worker, accumulate_sample, build_pixel_tree,eval_clips, exact_stroke_run, frac, hash_rx, hash_ry, hash_unit, mask_value, pixel_prefix,push_pixel_bytes, rect_contains, state_alpha, transform_run,}', 'super::super::eval::shade_color', 'super::super::types::{Sample, composite}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/memo/pyramid/render.rs
```rust
pub struct Timings { pub draw_ms: f64, pub after_ms: f64, pub samples: u32, pub seed: u32, pub leaf_ms: f64, pub levels_ms: f64, pub root_ms: f64, pub page_ms: f64, }
pub(super) fn frac(x: f64) -> f64
pub(super) fn hash_unit(h: u64) -> f64
pub(super) fn hash_ry(row: u32, seed: u32) -> u64
pub(super) fn hash_rx(row: u32, col: u32, seed: u32) -> u64
pub(super) struct RunState { pub(super) origin: Point, pub(super) dir: Point, pub(super) t: f64, }
[impl RunState] pub(super) fn point(&self) -> Point
[impl RunState] pub(super) fn transform(&self, m: &Matrix) -> Self
pub(super) fn rect_contains(rect: &Rect, p: Point) -> bool
pub(super) struct Prefix { pub(super) empty: bool, pub(super) depth: u8, pub(super) check_top: bool, pub(super) path: [u8; super::MAX_LEVELS], }
pub(super) struct Tile { pub(super) p: [Point; 4], }
pub(super) fn rect_prefix(plan: &Plan, x0: f64, y0: f64, x1: f64, y1: f64) -> (Prefix, Tile)
pub(super) fn pixel_prefix(plan: &Plan, col: usize, row: usize) -> (Prefix, Tile)
pub(super) struct PruneNode { pub(super) level: u16, pub(super) start: u32, pub(super) count: u32, }
pub(super) struct PruneChild { pub(super) op: u8, pub(super) flags: u8, pub(super) child: u32, pub(super) dir: Point, }
pub(super) struct Worker { pub(super) geom: GeomScratch, pub(super) ranges: Vec<std::ops::Range<usize>>, pub(super) nodes: Vec<PruneNode>, pub(super) edges: Vec<PruneChild>, pub(super) prefix_dirs: Vec<Point>, }
pub(super) struct EvalCtx<'a> { pub(super) scene: &'a Scene, pub(super) plan: &'a Plan, pub(super) width: usize, pub(super) prune: bool, pub(super) batches: &'a [Option<BatchFunction>], }
pub(super) fn transform_run(run: RunState, m: &Matrix) -> RunState
pub(super) fn mask_value(masks: &[super::plan::MaskDef], mask: super::plan::MaskRef, run: RunState) -> f32
pub(super) fn state_alpha(state: &PyState, run: RunState, masks: &[super::plan::MaskDef]) -> f32
pub(super) fn exact_stroke_run(shape: &crate::render::exact::geometry::StrokeShape, run: RunState, worker: &mut Worker, ranges: &mut Vec<std::ops::Range<usize>>) -> bool
pub(super) fn eval_clips(state: &PyState, run: RunState, worker: &mut Worker, ranges: &mut Vec<std::ops::Range<usize>>) -> bool
pub(super) fn eval_base_point(scene: &Scene, plan: &Plan, p: Point, worker: &mut Worker, ranges: &mut Vec<std::ops::Range<usize>>, out: &mut Sample)
pub(super) fn eval_root_op(op: &RootOp, page: RunState, out: &mut Sample, ctx: &EvalCtx<'_>, worker: &mut Worker, ranges: &mut Vec<std::ops::Range<usize>>)
pub(super) fn build_pixel_tree(ctx: &EvalCtx<'_>, prefix: &Prefix, tile: &Tile, root_dir: Point, nodes: &mut Vec<PruneNode>, edges: &mut Vec<PruneChild>, prefix_dirs: &mut Vec<Point>) -> Option<u32>
pub(super) fn accumulate_sample(sample: &[f32; 4], sums: &mut [f64; 3])
pub(super) fn push_pixel_bytes(sums: &[f64; 3], inv: f64, out: &mut Vec<u8>)
pub(crate) fn render_plan(scene: &Scene, view: &View, _before: &[Op], _after: &[Op], plan: &Plan) -> Result<Image, Error>
pub(crate) fn render_timed(scene: &Scene, view: &View, _before: &[Op], _after: &[Op], plan: &Plan) -> Result<(Image, Timings), Error>
```
// src/render/fast/memo/pyramid/deferred.rs
```rust
pub(super) fn render_row_batched(ctx: &EvalCtx<'_>, row: u32, samples: u32, seed: u32) -> Option<Vec<u8>>
```


## Unit 30: pyramid-tiled  [hard]

Files: fast/memo/pyramid/tiled.rs
Production lines: 1688. Test lines: 0

Depends on: pyramid-points, pyramid-plan, memo-sample (types), exact-geometry, src/scene, src/geom

Tree pruned once per horizontal tile (TILE_COLS 8, BLOCK_COLS 1024), samples of a pixel descend with lane masks, masked events replayed on active lanes. MAX_LANES 128 with Mask = [u64; 2] (plain pairs of u64), MAX_PIXEL_EVENTS 1024 then fall back. I did not verify byte equality with render.rs; treat it as required until a cmp proves a scalar run gives the same bytes.


Proof: PPM cmp with and without it on deep repeated-group pages.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: MAX_LANES=128, MAX_PIXEL_EVENTS=1024, NO_OFF=u32::MAX, TILE_COLS=8, BLOCK_COLS=1024, EV_OP=0, EV_SHADE=1, EV_PUSH=2, EV_POP=3, EV_FACTOR=4
statics: []
libm: {'powf': 2}
sorts:
parallel: []
other: {}
uses: ['crate::geom', 'crate::geom::Rect', 'crate::geom::{Matrix, Point}', 'crate::render::exact::geometry::Run', 'crate::render::exact::geometry::Scratch', 'crate::scene', 'crate::scene::{Blend, FillRule}', 'super::leaf::{LeafKindDef, LeafModelDef}', 'super::plan::{BottomOp, MaskRef, Plan, PyState, RootKind, RootOp}', 'super::render::{EvalCtx, Prefix, PruneChild, PruneNode, accumulate_sample, build_pixel_tree, frac, hash_rx,hash_ry, hash_unit, push_pixel_bytes, rect_contains, rect_prefix,}', 'super::super::types::{Sample, composite}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/memo/pyramid/tiled.rs
```rust
pub(super) fn render_row_tiled(ctx: &EvalCtx<'_>, row: u32, samples: u32, seed: u32) -> Option<Vec<u8>>
```


## Unit 31: pyramid-lod  [hard]

Files: fast/memo/pyramid/lod.rs, fast/memo/pyramid/lod/disjoint.rs, fast/memo/pyramid/lod/texel.rs
Production lines: 1504. Test lines: 291 (test files: fast/memo/pyramid/lod/disjoint_tests.rs)

Depends on: pyramid-plan, pyramid-points, exact-geometry (blend.rs), src/sys (F4), src/scene, src/geom, src/pool, src/view, src/image

One texture per level from the leaf up, level composed by bilinear resampling of the level below at each placement; top level sampled onto the page. SUPERSAMPLE 2/3/4, MIN_SIDE 32, MAX_SIDE 4096, PAGE_BLOCK_ROWS 8. lod/disjoint.rs adds differences instead of `over` for touching non-overlapping copies. texel.rs: premultiplied RGBA F4 blend (mul_add fused on aarch64). powf/powi/hypot. pool::run_workers with Mutex-held results; check row independence.


Proof: lod/disjoint_tests.rs, texel.rs lane_blends_match_the_general_formula, memo/tests.rs lod_cache_*; PPM cmp with fractal/infinito.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: SUPERSAMPLE=2.0, FINE_SUPERSAMPLE=3.0, RESOLVED_SUPERSAMPLE=4.0, RESOLVED_PAGE_SAMPLES=2, RESOLVED_BASE_PX=4.0, RESOLVED_MAX_SIDE=2048.0, SMALL_PAGE_SAMPLES=4, SMALL_PAGE_BUDGET=1 << 18, MIN_SIDE=32, MAX_SIDE=4096.0, BASE_SAMPLES_PER_SIDE=128.0, PAGE_BLOCK_ROWS=8, TEXTURE_BLOCK_ROWS=4, PARALLEL_ROWS=64, ROOT_SAMPLES=4, ROOT_PROBES=[(1, 0), (3, 1), (0, 2), (2, 3)], TOUCH=1e-3, MOST_COPIES=4096, EMPTY=[0.0; 4]
statics: []
libm: {'mul_add': 5, 'powf': 1, 'powi': 1, 'hypot': 3}
sorts:
parallel: ['pool::thread_count@fast/memo/pyramid/lod.rs:922', 'pool::run_workers@fast/memo/pyramid/lod.rs:940']
other: {'sys::F4': 2, 'Mutex': 2}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::{Matrix, Point, Rect}', 'crate::geom::{Point, Rect}', 'crate::image::Image', 'crate::pool', 'crate::render::blend::blend', 'crate::scene', 'crate::scene::Blend', 'crate::scene::{Blend, Scene}', 'crate::sys::F4', 'crate::view::View', 'super::plan::{MaskRef, Plan, RootKind, RootOp}', 'super::render::{EvalCtx, RunState, Timings, Worker, eval_base_point, eval_root_op}', 'super::super::plan::TemplateOp', 'super::super::super::types::Sample', 'super::super::types::Sample', 'texel::{EMPTY, Texel, over, premultiplied, scaled}']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/memo/pyramid/lod.rs
```rust
pub(crate) fn cacheable(plan: &Plan) -> bool
pub(super) fn render_timed(scene: &Scene, view: &View, plan: &Plan) -> Option<Result<(Image, Timings), Error>>
pub(crate) fn render_over(scene: &Scene, view: &View, plan: &Plan, below: Option<&[u8]>) -> Option<Result<Image, Error>>
```
// src/render/fast/memo/pyramid/lod/disjoint.rs
```rust
pub(in super::super) fn joins(bbox: &Rect, template: &[TemplateOp]) -> Vec<bool>
```
// src/render/fast/memo/pyramid/lod/texel.rs
```rust
pub(super) type Texel = [f32; 4];
pub(super) const EMPTY: Texel = [0.0; 4];
pub(super) fn over(dst: &mut Texel, src: Texel, mode: Blend)
pub(super) fn scaled(texel: Texel, factor: f32) -> Texel
pub(super) fn premultiplied(straight: Sample) -> Sample
```


## Unit 32: mesh-visibility  [medium]

Files: fast/mesh/geometry.rs, fast/mesh/vertex_cache.rs
Production lines: 1230. Test lines: 33 (inline test modules)

Depends on: src/shading (packed vertices, VertexSource, coord_table), src/geom, src/pool, src/sys (edge_hits16), src/scene (ShadingId)

geometry.rs: transform (parallel_chunks), tile rasterization into visibility buffers, TILE_MAX 64, side from env TESEO_TILE via static OnceLock, block culling (CHUNK 32, BLOCK_FAN 8), ROWS 8 x COLS 16. vertex_cache.rs: direct-mapped per-thread cache of decoded vertices (pure cache).


Proof: mesh/block_tests.rs and mesh/tests.rs; PPM cmp on singularidad_malla.pdf.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: CHUNK=32, BLOCK_CELLS=GROUP_CELLS, BLOCK_FAN=8, TILE_MAX=64, ROWS=8, COLS=16
statics: ['fast/mesh/geometry.rs:317 static SIDE: std::sync::OnceLock<usize> = std::sync::OnceLock::new();']
libm: {}
sorts:
parallel: ['pool::thread_count@fast/mesh/geometry.rs:33', 'pool::parallel_chunks@fast/mesh/geometry.rs:41', 'pool::thread_count@fast/mesh/geometry.rs:361', 'pool::parallel_chunks@fast/mesh/geometry.rs:362']
other: {'Mutex': 3, 'env::var': 1, 'sys::edge_hits16': 1}
uses: ['crate::geom::Matrix', 'crate::pool', 'crate::pool::parallel_chunks', 'crate::pool::thread_count', 'crate::scene::ShadingId', 'crate::shading::MeshVertex', 'crate::shading::{CompactVertices, CoordTable, GROUP_CELLS, MeshVertex, PACKED_VERTEX_BYTES, PackedVertices,SPAN, VertexSource, coord_table, raw_xy,}', 'crate::sys::edge_hits16']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/mesh/geometry.rs
```rust
pub(super) struct GeomSpec { pub shading: ShadingId, pub device: Matrix, pub inv_device: Matrix, pub cols: usize, pub rows: usize, }
pub(super) fn transform_into<V: VertexSource + ?Sized>(vertices: &V, cols: usize, rows: usize, matrix: &Matrix, out: &mut [[f32; 2]])
pub(super) trait DevicePoints: Sync {
pub(super) struct AxisPoints<'a> {  }
[impl<'a> AxisPoints<'a>] pub(super) fn new(packed: &'a PackedVertices, m: &Matrix) -> Option<Self>
pub(super) struct CompactAxisPoints<'a> {  }
[impl<'a> CompactAxisPoints<'a>] pub(super) fn new(compact: &'a CompactVertices, m: &Matrix) -> Option<Self>
pub(super) const TILE_MAX: usize = 64;
pub(super) fn tile_side() -> usize
pub(super) struct MeshBlocks {  }
[impl MeshBlocks] pub(super) fn build<D: DevicePoints + ?Sized>(device: &D, cols: usize, rows: usize) -> Self
[impl MeshBlocks] pub(super) fn root_extent(&self) -> Option<(f64, f64)>
[impl MeshBlocks] pub(super) fn touches_pixel<D: DevicePoints + ?Sized>(&self, device: &D, col: usize, row: usize, stack: &mut Vec<(u8, u32)>) -> bool
pub(super) fn rasterize_corner_tile<D: DevicePoints + ?Sized>(blocks: &MeshBlocks, device: &D, (c0, r0, tw, th): (usize, usize, usize, usize), width: usize, height: usize, stack: &mut Vec<(u8, u32)>, out: &mut [u32])
pub(super) struct BBox {  }
pub(super) struct RefineScratch {  }
[impl RefineScratch] pub(super) fn new() -> Self
pub(super) fn refine_tile<D: DevicePoints + ?Sized>(blocks: &MeshBlocks, device: &D, (c0, r0, tw, th): (usize, usize, usize, usize), width: usize, pixels: &[u32], offsets: &[[f32; 2]], scratch: &mut RefineScratch, out: &mut [u32])
```
// src/render/fast/mesh/vertex_cache.rs
```rust
pub(super) struct VertexCache {  }
[impl VertexCache] pub(super) fn new(geoms: usize) -> Self
[impl VertexCache] pub(super) fn pair(&mut self, geom: usize, (row, col, index): (usize, usize, usize), decode: impl FnOnce() -> (MeshVertex, MeshVertex)) -> (MeshVertex, MeshVertex)
[impl VertexCache] pub(super) fn one(&mut self, geom: usize, (row, col, index): (usize, usize, usize), decode: impl FnOnce() -> MeshVertex) -> MeshVertex
```


## Unit 33: mesh-accel  [hard]

Files: fast/mesh/accel.rs, fast/mesh/program.rs, fast/mesh/tiles.rs
Production lines: 2015. Test lines: 0

Depends on: mesh-visibility, fast-paint (validate_scene), exact-geometry (blend.rs), src/shading, src/scene, src/pool, src/sys (fold4_u32), src/view, src/image, src/error

accel.rs: recognize (only shadings and groups, budget 20_000, at least one shade), Under::{Clear,Solid,Tone,Over} so layers can put it over a paper. program.rs: compiled ops/groups/masks evaluated per sample. tiles.rs: base pass per tile (corner visibility, evaluate, mark folds FOLD_CELL_JUMP 64 / CORNER_COLOR_JUMP 24), refine pass REFINE_SAMPLES 16 with a PLASTIC 1.3247179572447460 sequence. Results per corner and sample are tile independent, so TESEO_TILE should not change bytes (verify). Parallel: parallel_chunks with Mutex.


Proof: mesh/tests.rs (*_match_exact); PPM cmp on malla pages at several widths, 1 and N threads, two TESEO_TILE values.


Extracted from production code (constants, statics, libm calls, sorts, parallel sites, sync/sys use, imports):

```
consts: REFINE_SAMPLES=16, PLASTIC=1.324_717_957_244_746, FOLD_CELL_JUMP=64, CORNER_COLOR_JUMP=24.0
statics: []
libm: {}
sorts:
parallel: ['pool::thread_count@fast/mesh/tiles.rs:123', 'pool::parallel_chunks@fast/mesh/tiles.rs:131', 'pool::thread_count@fast/mesh/tiles.rs:284', 'pool::parallel_chunks@fast/mesh/tiles.rs:292']
other: {'HashMap': 3, 'Mutex': 10, 'sys::fold4_u32': 1}
uses: ['crate::error::Error', 'crate::geom', 'crate::geom::Point', 'crate::geom::{Matrix, Point, Rect}', 'crate::image::Image', 'crate::pool', 'crate::render::blend::blend', 'crate::scene', 'crate::scene::Blend', 'crate::scene::MatrixId', 'crate::scene::PathId', 'crate::scene::StateId', 'crate::scene::{Blend, ClipId, NodeId, Op, Scene, Segment, ShadingId, SoftMask}', 'crate::shading::{CompactVertices, MeshVertex, MeshVertices, PACKED_VERTEX_BYTES, ShadingKind, VertexTables,}', 'crate::sys::fold4_u32', 'crate::view::View', 'super::accel::{PreparedGeom, SceneGeoms}', 'super::geometry::{AxisPoints, CompactAxisPoints, GeomSpec, MeshBlocks, RefineScratch, rasterize_corner_tile,refine_tile, transform_into,}', 'super::geometry::{GeomSpec, RefineScratch, TILE_MAX, tile_side}', 'super::program::{CGroup, CMask, CNode, COp, CShade, CompiledProgram, GeometrySource, RectClip, SampleScratch,}', 'super::program::{CShade, CompiledProgram, SampleScratch, evaluate, evaluate_simple, simple_flat,}', 'super::tiles::TilePage', 'super::validate_scene', 'super::vertex_cache::VertexCache']
```


Signatures visible outside their file (pub, pub(crate), pub(super)):

// src/render/fast/mesh/accel.rs
```rust
pub(super) struct MeshAccel {  }
pub(super) fn recognize(scene: &Scene, view: &View) -> Result<Option<MeshAccel>, Error>
pub(super) fn recognize_ops(scene: &Scene, ops: &[Op], view: &View) -> Result<Option<MeshAccel>, Error>
[impl MeshAccel] pub(super) fn is_normal(&self) -> bool
[impl MeshAccel] pub(super) fn single_shade(&self) -> bool
[impl MeshAccel] pub(super) fn set_backdrop(&mut self, backdrop: Option<[f32; 3]>)
pub struct MeshTimings { pub transform: f64, pub visibility: f64, pub refine: f64, pub compose: f64, pub refined_pixels: usize, }
[impl MeshTimings] pub fn total(&self) -> f64
[impl MeshAccel] pub(super) fn render(&self, scene: &Scene, view: &View) -> Result<(Image, MeshTimings), Error>
pub(super) struct PreparedGeom<'s> {  }
[impl<'s> PreparedGeom<'s>] pub(super) fn rasterize_corners(&self, tile: (usize, usize, usize, usize), size: (usize, usize), stack: &mut Vec<(u8, u32)>, out: &mut [u32])
[impl<'s> PreparedGeom<'s>] pub(super) fn refine(&self, tile: (usize, usize, usize, usize), width: usize, pixels: &[u32], offsets: &[[f32; 2]], scratch: &mut RefineScratch, out: &mut [u32])
[impl<'s> PreparedGeom<'s>] pub(super) fn touches_pixel(&self, col: usize, row: usize, stack: &mut Vec<(u8, u32)>) -> bool
pub(super) struct SceneGeoms<'a> {  }
```
// src/render/fast/mesh/program.rs
```rust
pub(super) struct RectClip { pub inv: Matrix, pub rect: Rect, }
pub(super) struct CShade { pub geom: usize, pub alpha: f32, pub blend: Blend, pub clips: Vec<RectClip>, pub shading_bbox: Option<Rect>, pub shading_inv: Matrix, pub mask: Option<Box<CMask>>, }
pub(super) struct CMask { pub node: CNode, pub single: Option<CShade>, }
pub(super) struct CGroup { pub child: CNode, pub alpha: f32, pub blend: Blend, pub clips: Vec<RectClip>, pub mask: Option<Box<CMask>>, pub has_group: bool, pub isolated: bool, }
pub(super) enum COp { Shade(CShade), Group(CGroup), }
pub(super) struct CNode { pub bbox: Option<Rect>, pub inv_device: Matrix, pub ops: Vec<COp>, }
pub(super) struct CompiledProgram { pub root: CNode, pub geom_count: usize, pub flat: Option<Vec<CShade>>, pub backdrop: Option<[f32; 3]>, }
[impl CompiledProgram] pub fn is_normal(&self) -> bool
[impl CompiledProgram] pub fn single_shade(&self) -> bool
pub(super) trait GeometrySource: Sync {
pub(super) struct Canvas { pub rgba: [f32; 4], pub own_alpha: f32, pub track_own: bool, }
pub(super) struct SampleScratch { pub(super) vertices: VertexCache, }
[impl SampleScratch] pub fn new(geom_count: usize) -> Self
pub(super) fn simple_flat(program: &CompiledProgram) -> Option<&[CShade]>
pub(super) fn evaluate_simple<G: GeometrySource>(flat: &[CShade], vis: &[Vec<u32>], sample_index: usize, source: &G, p_dev: Point, scratch: &mut SampleScratch) -> [f32; 3]
pub(super) fn evaluate<G: GeometrySource>(program: &CompiledProgram, vis: &[Vec<u32>], sample_index: usize, source: &G, p_dev: Point, scratch: &mut SampleScratch) -> [f32; 3]
```
// src/render/fast/mesh/tiles.rs
```rust
pub(super) struct TilePage<'a> {  }
[impl<'a> TilePage<'a>] pub(super) fn new(program: &'a CompiledProgram, geoms: &[GeomSpec], prepared: &'a [PreparedGeom<'a>], source: &'a SceneGeoms<'a>, width: usize, height: usize) -> Self
[impl<'a> TilePage<'a>] pub(super) fn base_pass(&self, offsets: &[[f32; 2]]) -> (Vec<u8>, Vec<Vec<u32>>, [f64; 3])
[impl<'a> TilePage<'a>] pub(super) fn refine_pass(&self, flagged: &[Vec<u32>], offsets: &[[f32; 2]], rgb: &mut [u8])
```
