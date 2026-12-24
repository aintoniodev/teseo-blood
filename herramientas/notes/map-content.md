# map-content: PDF operators to Scene, fonts, color, text

REPO = /tmp/teseo-blood/viejo. All paths below are under REPO/src.

What was done: production code of the area was read; line counts come from
`/tmp/teseo-blood/spikes/map-content/units.py` (inline `#[cfg(test)]` blocks and test files count as tests).
The signature lists at the end of each unit are extracted by `spikes/map-content/sigs.py` (attributes and
comments dropped, long ones truncated with `...`); check the source before relying on a derive.
NOT done: no Rust test was run, no oracle binary was built (REPO/target/release has no `teseo` yet), no Blood
code was compiled. Statements about Blood come from reading /tmp/blood-src/repo.

Area totals: 26,918 production lines, 8,044 test lines. No dependencies in Cargo.toml (all in-tree).
In this area there is no `unsafe`, no `mul_add`, no `thread_local`, no production `catch_unwind`, no explicit SIMD.

## 0. Units

| unit | prod | test | difficulty |
|---|---|---|---|
| scene-model | 1491 | 399 | medium |
| pdf-state | 1349 | 532 | medium |
| builder-resources | 2315 | 56 | hard |
| lexing | 1266 | 202 | medium |
| interp-core | 2520 | 1922 | hard |
| painting-page | 1616 | 737 | hard |
| image-decode | 1792 | 736 | medium |
| image-deferred | 827 | 503 | medium |
| parallel-chunks | 2143 | 387 | hard |
| parallel-streaming | 1441 | 256 | hard |
| parallel-direct | 2298 | 177 | hard |
| font-outlines | 1204 | 191 | medium |
| font-charstrings | 1596 | 0 | medium |
| pdf-fonts | 1815 | 1164 | medium |
| fonts-unembedded | 1597 | 332 | easy |
| text-extraction | 1648 | 450 | medium |

Suggested order: scene-model, lexing, pdf-state (needs `function`), font-outlines + font-charstrings,
fonts-unembedded + pdf-fonts, image-decode, builder-resources + interp-core + painting-page (these three are
one cycle: port the types first, then grow together), image-deferred, parallel-chunks, parallel-streaming,
parallel-direct, text-extraction. The serial path (no parallel/*) is a complete, correct renderer input:
port it first and add the three parallel paths as optimizations that must reproduce it.

Type cycles to declare up front (one shared "types" module):
- `scene::ImageData::Pending(Arc<content::deferred::PendingImage>)`: Scene refers to deferred.
- `fonts::Type3Font.resources: content::resources::FormResources`, and `content::resources` calls `fonts::load`.
- `content::builder::Builder` has fields from interp, embedded_text, meshes, soft_mask, optional.
- `content::interp::Exec` methods are spread over interp.rs, interp/shading_pattern.rs, embedded_text.rs,
  images.rs (several `impl Builder` blocks in different files).

## 1. The Scene type (read by both renderers; all of scene.rs)

`Scene` is a flat set of tables; everything refers by `u32` newtype ids that are plain indices
(`NodeId, PathId, StateId, ClipId, ShadingId, ImageId, StrokeId, GlyphId, MatrixId, PaintId, TilingId, RunId`;
derive Debug, Clone, Copy, Eq, Hash, Ord; `index()`, `From<u32>`).

```
Scene { root: NodeId, nodes: Vec<Node>, paths: PathStore, states: Vec<State>, clips: Vec<Clip>,
        shadings: Vec<shading::Shading>, images: Vec<ImageSource>, strokes: Vec<StrokeStyle>,
        matrices: Vec<Matrix>, paints: Vec<Paint>, tilings: Vec<Tiling>, runs: Vec<GlyphRun>,
        glyphs: Vec<RunGlyph>, lost_text: LostText }            // all pub, Clone
```
`Scene::new()`: one empty root node, `matrices = [identity]`, everything else empty. Invariant used by
merge and by the parallel redo: `matrices[0]` is the identity and is never remapped.

- `Node { bbox: Option<Rect>, group: Option<Group>, ops: Vec<Op> }`; `Group { isolated, knockout }`.
- `Op` (compile-time assert size <= 24 bytes), painted in order:
  - `Fill{path, to_node: MatrixId, rule: FillRule, paint: PaintId, state: StateId}`
  - `Stroke{path, to_node: MatrixId, style: StrokeId, paint, state}`
  - `Shade{shading, to_node: MatrixId, state}` (area limited only by the clip)
  - `Image{image, to_node: MatrixId, state}`: unit square; first sample row at y=1;
    `row = floor((1-y)*h)`, `col = floor(x*w)`
  - `Glyphs{run: RunId, state}`
  - `Child{node: NodeId, to_node: MatrixId, state}` (form, pattern cell, annotation, soft-mask group)
- `State { clip: Option<ClipId>, blend: Blend, fill_alpha: f32, stroke_alpha: f32, soft_mask: Option<SoftMask> }`,
  Default alphas 1.0.
- `Clip { parent: Option<ClipId>, path: PathId, to_node: Matrix, rule }`: a linked list, intersection of all.
  `to_node` is a full Matrix here (not an id).
- `SoftMask { node: NodeId, to_node: Matrix, params: Option<Arc<MaskParams>> }`; `is_blank()` = no params and
  `to_node` not invertible.
- `Paint::Rgb([f32;3])` (already converted to sRGB-ish f32) or `Paint::Tiling(TilingId)`.
  `Tiling { cell: NodeId, to_node: Matrix, bbox: Rect, x_step: f64, y_step: f64 }`.
  Shading patterns do not exist in the Scene: they are lowered to clip + `Shade`, or for strokes to a
  luminosity soft mask whose node strokes in white (interp/shading_pattern.rs).
- `StrokeStyle { width: f64, cap: LineCap, join: LineJoin, miter_limit: f64, dash: Vec<f64>, dash_phase: f64 }`.
- `GlyphRun { to_node: Matrix, paint: PaintId, glyphs: Range<u32> }`, `RunGlyph { glyph: GlyphId, x: f32 }`
  (size 8, asserted). `x` is in em units along the baseline. Runs are used ONLY for non-embedded Helvetica
  with WinAnsi/Standard encoding; `GlyphId` is a glyph of the bundled LiberationSans (`font::outline`).
  Every other font becomes `Fill`/`Stroke` ops of glyph outlines (content/embedded_text.rs).
- `PathStore { verbs: Vec<u8>, points: Vec<Point>, spans: Vec<PathSpan{verbs: Range, points: Range}> }`,
  verbs `MOVE=0, LINE=1, CUBIC=2 (3 points), CLOSE=3`. `PathRef<'a>{verbs:&[u8], points:&[Point]}` is a view.
  `bbox` = f64::min/max over every point including controls.
- `PathBuilder::curve_to` (used by the interpreter) stores a Bezier as a LINE when both controls lie on the
  chord in order, only if there is a previous point and the last verb is not CLOSE. Test is EXACT:
  `cx*dy == cy*dx` and `0 <= a <= b <= len2` with `along = cx*dx + cy*dy`; zero chord needs `c1==from && c2==from`.
  `cubic_to` stores as given. `close()` is a no-op on an empty path or after CLOSE.
- `append_path` (crate) joins two path pieces across a parallel chunk seam. A NaN x in the first cubic control
  means "use the inherited current point" (`v` operator at a seam). NaN payload is irrelevant, only `is_nan`.
- `ImageSource { width, height, interpolate, data: ImageData }`:
  `Rgb(Arc<[u8]>)` | `Flate{source: Source, range, predictor}` (compressed bytes decoded by the renderer, band
  by band) | `Pending(Arc<PendingImage>)` (never reaches a renderer: `deferred::resolve` replaces it) |
  `Masked{rgb, alpha: ImageAlpha{width,height,interpolate,replaces_soft_mask,data}}`.
  `decoded()` returns `(&[u8], Option<&ImageAlpha>)`; `ImageAlpha::at(x,y) -> f32` nearest, `v as f32/255.0`.
- `LostText { chars: u64, fonts: BTreeSet<String> }` (max 8 names of <=64 bytes, control chars removed,
  "sin nombre" if empty). `warnings()` produces the Spanish stderr line; it is user-visible output.
- `MaskParams { alpha: bool, backdrop: [u32;3] (f32 bits), transfer: Option<Arc<[u32]>> (4097 f32 bits) }`.
  Manual Hash samples the table every 512 entries; Eq compares everything.
  `value(color, alpha) -> f32`: `alpha` or `lum(color) + (1-alpha.clamp(0,1))*lum(backdrop)`,
  `lum = 0.30*r + 0.59*g + 0.11*b` in f32 in that order, clamped, then linear interpolation in the table.
- `validate()` checks every id/range and that the node graph has no cycle (iterative DFS; nodes with >= 50,000
  ops are checked on scoped threads). Error strings are Spanish and part of output.

Who reads it: render/fast/* and render/exact.rs (both), pliego/es (input.rs reads Scene ops, ImageData),
content/deferred (rewrites images and ops), content/parallel/merge (rewrites ids). render/fast/stream_image
mutates `scene.images[i].data` in place (Flate -> Rgb).

## 2. How content/parallel shares the document between threads

- Threads receive `&'d Document` (plain shared borrow) through `std::thread::scope` (64 MiB stacks,
  `run_tasks`) or through the crate pool. Document must be Sync. Its mutable interior that content touches:
  `objstm_cache: Mutex<ObjStreamCache>`, `image_masks: MaskCache` (two Mutexes, holds `Weak<[u8]>`),
  `substitutes: Arc<AtomicUsize>` (live substituted-font count, decremented by Drop of `fonts::standard::Slot`).
  Everything else is read-only (source, xref, trailer, crypt).
- `Obj`, `Dict`, `Stream` are cloned freely; payloads are `Arc` (`Arc<Dict>`, `Arc<Stream>`, `Arc<[u8]>`).
- Each worker owns a whole `Builder` (its own Scene, caches, fonts, patterns). Nothing in Builder is shared.
  Fonts are therefore loaded once per chunk builder (each gets its own `Arc<PdfFont>` and glyph cache);
  except `parallel/direct`, where `res::Resources { Mutex<Tables{builder, fonts}> }` is shared by all
  interpreter threads and fonts are `Arc<FontEntry>`.
- Results are moved back: `Mutex<Vec<(usize, T)>>` sorted by index (run_tasks), or
  `Pipeline<R>` with `Mutex<QueueState{ VecDeque<(index, Vec<u8>)>, HashMap<index, R>, counters, flags }>` plus
  three signals (work/space/results) from crate::handoff (spin then park, learned wake costs).
  Consumption is strictly in index order, so output order never depends on scheduling.
- Panics: run_tasks resumes the first worker panic; `AbortOnPanic` (Drop + `thread::panicking()`) marks the
  pipeline aborted so peers do not wait forever; `Mutex` poisoning is taken with `into_inner` in `fail()`.
  In Blood a trap kills the process (exit 101), so all of this collapses to "no recovery".

Determinism rules to preserve:
- Block and chunk boundaries never depend on the thread count (chunk_bytes = 6 MiB constant; stream blocks by
  constant limits). `TESEO_THREADS` (pool::thread_count) picks the path: 1 thread = serial.
- Parallel output is semantically equal to serial (`content::compare::same_scene`), but NOT table-identical:
  interning is per chunk and merge concatenates tables, so ids, table lengths and duplicates differ.
  Compare Rust-to-Blood Scene dumps only with the SAME thread count and path, or canonicalize first.
- HashMap iteration in this area never decides output order (drains are over independent ids, or take `min`).
  `Fallback` glyph numbers (order of first request, shared fonts in parallel/direct) can depend on scheduling;
  the outline for a given (text,width) does not.

## 3. Blood-wide concerns for this area

1. No refcounting, no Drop. `Arc<Dict|Stream|[u8]|[f64]|[u32]|PdfFont|Space|PathData|MaskParams|ExtGStateDef|
   FormDef|PendingImage>` become leaked or arena values (the brief's RawSlice trick), except where memory
   release is the point: image buffers (deferred budget, MaskCache `Weak`), recycled stream blocks
   (`spare`), ScenePool, prefetch caps (128 MiB), `Source::advise(DontNeed)`. Peak memory on the big arena
   pages depends on these; leaking is correct for output but may not be for memory limits.
2. Pointer identity as a key: `state::SharedSpace` (Eq/Hash on `Arc::as_ptr`, feeds paint/state dedup and
   NodeKey), `embedded_text` path cache keyed `(Arc::as_ptr(PdfFont), glyph)`, `text/walk` FontKey::Direct.
   Replace with an explicit unique id assigned at creation; keep "same object => same id, else different".
3. `derive(Hash, Eq)` over float BITS (keys use to_bits explicitly) vs `PartialEq` float `==` in the
   last-value fast paths of `intern_matrix/paint/tiling/state` (-0.0 == 0.0 there, not in the HashMap).
   Keep both policies or table contents change.
4. All sorts that matter are STABLE (`sort_by_key`): cmap ranges, CID metrics, ToUnicode ranges, then
   searched with `partition_point` taking the LAST candidate. Use a stable sort.
5. Integer wrapping is intentional in: lexer mantissa (u64), direct/lex SWAR, state::WordHasher,
   Type1 decrypt (u16), Type2 `random` (u32), CFF charset (u16), cmap format 4 (u16), ToUnicode base+offset
   (u16). The release profile has no overflow-checks, so any other overflow also wraps silently in Rust while
   Blood traps: hostile-input tests matter. Saturating ops are common and spelled out.
6. `f as int` saturates and maps NaN to 0 in both languages (skills/blood/references/language.md:456).
7. libm: `color::srgb_encode` uses `powf`, `deferred/footprint` `hypot` (decides image shrink size),
   `fonts/synthetic` `hypot` (glyph outlines), `text/walk` `hypot`. Blood's std math is its own
   implementation and std/math.blood says it can differ from libm in the last bit: call the system `pow` and
   `hypot` through FFI (not tested here). `f64.sqrt` is an intrinsic (std/num.blood:1183), safe.
8. f32 is used for colors, alpha, RunGlyph.x, mask values, CMYK (`1.0 - (c+k).min(1.0)`), jpx YCC
   (1.402, 0.344136, 0.714136, 1.772 then round). Do not widen intermediates to f64.
9. `Result` + `?` everywhere; `Error::{Syntax{offset,what}, Invalid, Unsupported, Missing, Io}`. Which variant
   matters: `Invalid` glyph -> empty outline; annotations swallow everything but `Io`; the parallel paths turn
   any error into NotReady/fallback so serial decides the message.
10. Closures and traits: `&mut dyn FnMut` row sinks (pixels, image_mask, footprint), generic `impl FnMut`
    on_chunk (stream_accepted*, stream_direct*), `trait BlockSink`, `Fn(usize)->T + Sync` in run_tasks,
    `font::outline_from_glyf(&dyn Fn(usize)->Result<&[u8]>)`. Const generics `Lexer<const B: bool>`,
    `execute_range<const SPEC: bool>`, `operator<SPEC,B>`: these are only for speed; a runtime bool keeps
    semantics.
11. Statics / lazy init (all must become explicit init or tables built at start): font.rs `FONT`,
    content/text.rs two `OnceLock<CodeTables>`, lexer/cut/direct class tables (const fn), encoding standard
    names, predefined 4 inflated tables + Japan1 CID list, standard.rs 2 TrueType fonts, system.rs font faces
    + `UNKNOWN` set (Mutex), text/unicode name map, render.rs phase counters (diagnostics only).
12. Embedded assets (`include_bytes!`): assets/liberation-sans/LiberationSans-Regular.ttf,
    assets/liberation-serif/TeseoSerif.ttf, assets/cmaps/{sjis,gbk,big5,uhc}.bin. I found no Blood
    equivalent in the guide; probably generate source with byte literals. Check early.
13. Recursion: nested forms up to MAX_DEPTH = 300 (`Exec` is boxed to limit stack), workers get 64 MiB
    stacks. Check Blood thread stack size.
14. System fonts (`fonts/system.rs`) make output machine-dependent for missing glyphs; `cfg!(test)` empties the
    search roots. Run oracle and port on the same machine, or disable both.

## 4. How to prove the port

- Black box: `teseo FILE SIDE_PX PREFIX PAGE...` (also `--exact --samples N --seed N`) and compare output
  files byte for byte on corpora under /tmp/teseo-blood/arena/pdf-arena/out* (read only, pick small
  files). Include stderr warnings (LostText, errors).
- Unit level (recommended, not tried): a scratch Rust crate outside REPO with a path dependency on teseo that
  dumps `build_scene` results as text with every float as hex bits (all Scene fields are pub; PathStore via
  `get(PathId).segments()`; MaskParams via `value`); the Blood side prints the same format. Also
  `page_text`, `PdfFont::outline`, `color::Space::to_rgb`.
- Rust tests to translate: see each unit. Most build tiny PDFs in memory, so they port as-is.
- `content/parallel/tests.rs` (random streams, cuts inside strings/arrays/comments/state) is the oracle for
  the three parallel paths: property = equals serial.

## 5. Units

### scene-model (1491 prod, 399 test)
Files: scene.rs (1094), soft_mask.rs (86), content/compare.rs (311).
Depends on: geom, shading (Shading inside Scene), content::deferred::PendingImage (type only), source::Source,
filters::Predictor, flate (decoded()), pool.
Notes: see section 1. `compare::same_scene(a,b)` compares semantically and bit-exactly ignoring ids
(follows ids into tables; compares shadings by `format!("{a:?}")` - in Blood write a structural equality for
Shading that treats floats by their Debug text, i.e. distinguishes -0.0 from 0.0 and NaN == NaN).
Intern tables are NOT here (builder). `add_*` return `len` before push.
Tests: inline tests in scene.rs (straight curves -> lines, path seam joins, validate errors). Compare
`curve_to` results on random collinear/near-collinear controls bit for bit.
Signatures:
```rust
// scene.rs
pub struct $name(pub u32);
pub fn index(self) -> usize
pub(crate) const VERB_MOVE: u8 = 0
pub(crate) const VERB_LINE: u8 = 1
pub(crate) const VERB_CUBIC: u8 = 2
pub(crate) const VERB_CLOSE: u8 = 3
pub enum Segment { Move(Point), Line(Point), Cubic(Point, Point, Point), Close, }
pub struct PathData { pub(crate) verbs: Vec<u8>, pub(crate) points: Vec<Point>, }
[PathData] pub fn is_empty(&self) -> bool
[PathData] pub fn segments(&self) -> Segments<'_>
[PathData] pub fn bbox(&self) -> Option<Rect>
[PathData] pub(crate) fn path_ref(&self) -> PathRef<'_>
pub struct PathBuilder { pub(crate) verbs: Vec<u8>, pub(crate) points: Vec<Point>, }
[PathBuilder] pub fn new() -> Self
[PathBuilder] pub fn move_to(&mut self, p: Point)
[PathBuilder] pub fn line_to(&mut self, p: Point)
[PathBuilder] pub fn cubic_to(&mut self, c1: Point, c2: Point, p: Point)
[PathBuilder] pub(crate) fn curve_to(&mut self, c1: Point, c2: Point, p: Point)
[PathBuilder] pub fn close(&mut self)
[PathBuilder] pub fn rect(&mut self, r: Rect)
[PathBuilder] pub fn finish(self) -> PathData
pub(crate) fn append_path( verbs: &mut Vec<u8>, points: &mut Vec<Point>, next_verbs: &[u8], next_points: &[Point], )
pub struct PathStore { pub(crate) verbs: Vec<u8>, pub(crate) points: Vec<Point>, pub(crate) spans: Vec<PathSpan>, }
pub(crate) struct PathSpan { pub(crate) verbs: Range<usize>, pub(crate) points: Range<usize>, }
[PathStore] pub fn new() -> Self
[PathStore] pub fn add(&mut self, path: PathData) -> PathId
[PathStore] pub(crate) fn add_slice(&mut self, verbs: &[u8], points: &[Point]) -> PathId
[PathStore] pub fn get(&self, id: PathId) -> Option<PathRef<'_>>
[PathStore] pub fn len(&self) -> usize
[PathStore] pub fn is_empty(&self) -> bool
pub struct PathRef<'a> { pub(crate) verbs: &'a [u8], pub(crate) points: &'a [Point], }
[PathRef<'a>] pub fn point_count(&self) -> usize
[PathRef<'a>] pub fn segments(&self) -> Segments<'a>
[PathRef<'a>] pub fn bbox(&self) -> Option<Rect>
pub struct Segments<'a> { verbs: &'a [u8], points: &'a [Point], vi: usize, pi: usize, }
pub enum FillRule { NonZero, EvenOdd, }
pub enum LineCap { Butt, Round, Square, }
pub enum LineJoin { Miter, Round, Bevel, }
pub enum Blend { Normal, Multiply, Screen, Overlay, Darken, Lighten, ColorDodge, ColorBurn, HardLight, SoftLight, Difference, Exclusion, Hue, Saturation, Color, Luminosity, }
pub struct StrokeStyle { pub width: f64, pub cap: LineCap, pub join: LineJoin, pub miter_limit: f64, pub dash: Vec<f64>, pub dash_phase: f64, }
pub struct Group { pub isolated: bool, pub knockout: bool, }
pub struct Tiling { pub cell: NodeId, pub to_node: Matrix, pub bbox: Rect, pub x_step: f64, pub y_step: f64, }
pub enum Paint { Rgb([f32; 3]), Tiling(TilingId), }
pub struct GlyphRun { pub to_node: Matrix, pub paint: PaintId, pub glyphs: Range<u32>, }
pub struct RunGlyph { pub glyph: GlyphId, pub x: f32, }
pub enum Op { Fill { path: PathId, to_node: MatrixId, rule: FillRule, paint: PaintId, state: StateId, }, Stroke { path: PathId, to_node: MatrixId, style: StrokeId, paint: PaintId, state: StateId, }, Shade { shading: ShadingId, to_node: MatrixId, state: StateId, }, Image { image: ImageId, to_node: MatrixId, state: StateId, }, Glyphs { run: RunId, state: StateId, }, Child { node: NodeId, to_node: MatrixId, state: StateId, }, }
pub struct Node { pub bbox: Option<Rect>, pub group: Option<Group>, pub ops: Vec<Op>, }
pub struct State { pub clip: Option<ClipId>, pub blend: Blend, pub fill_alpha: f32, pub stroke_alpha: f32, pub soft_mask: Option<SoftMask>, }
pub struct Clip { pub parent: Option<ClipId>, pub path: PathId, pub to_node: Matrix, pub rule: FillRule, }
pub struct SoftMask { pub node: NodeId, pub to_node: Matrix, pub params: Option<Arc<MaskParams>>, }
[SoftMask] pub fn is_blank(&self) -> bool
pub enum ImageData { Rgb(Arc<[u8]>), Flate { source: Source, range: Range<usize>, predictor: Option<Predictor>, }, Pending(Arc<crate::content::deferred::PendingImage>), Masked { rgb: Arc<[u8]>, alpha: ImageAlpha, }, }
pub struct ImageAlpha { pub width: u32, pub height: u32, pub interpolate: bool, pub replaces_soft_mask: bool, pub data: Arc<[u8]>, }
[ImageAlpha] pub(crate) fn at(&self, x: f64, y: f64) -> f32
pub struct ImageSource { pub width: u32, pub height: u32, pub interpolate: bool, pub data: ImageData, }
[ImageSource] pub(crate) fn decoded(&self) -> Result<(&[u8], Option<&ImageAlpha>), Error>
pub struct Scene { pub root: NodeId, pub nodes: Vec<Node>, pub paths: PathStore, pub states: Vec<State>, pub clips: Vec<Clip>, pub shadings: Vec<Shading>, pub images: Vec<ImageSource>, pub strokes: Vec<StrokeStyle>, pub matrices: Vec<Matrix>, pub paints: Vec<Paint>, pub tilings: Vec<Tiling>, pub runs: Vec<GlyphRun>, pub glyphs: Vec<RunGlyph>, pub lost_text: LostText, }
pub struct LostText { pub chars: u64, pub fonts: std::collections::BTreeSet<String>, }
[LostText] pub fn add(&mut self, name: &[u8])
[LostText] pub fn merge(&mut self, other: &mut Self)
[Scene] pub fn new() -> Self
[Scene] pub fn warnings(&self) -> Vec<String>
[Scene] pub fn add_node(&mut self, node: Node) -> NodeId
[Scene] pub fn add_path(&mut self, path: PathData) -> PathId
[Scene] pub(crate) fn add_path_slice(&mut self, verbs: &[u8], points: &[Point]) -> PathId
[Scene] pub fn add_state(&mut self, state: State) -> StateId
[Scene] pub fn add_clip(&mut self, clip: Clip) -> ClipId
[Scene] pub fn add_shading(&mut self, shading: Shading) -> ShadingId
[Scene] pub fn add_image(&mut self, image: ImageSource) -> ImageId
[Scene] pub fn add_stroke(&mut self, style: StrokeStyle) -> StrokeId
[Scene] pub fn add_matrix(&mut self, matrix: Matrix) -> MatrixId
[Scene] pub fn add_paint(&mut self, paint: Paint) -> PaintId
[Scene] pub fn add_tiling(&mut self, tiling: Tiling) -> TilingId
[Scene] pub fn add_run(&mut self, run: GlyphRun) -> RunId
[Scene] pub fn validate(&self) -> Result<(), Error>
// soft_mask.rs
pub const TRANSFER_SAMPLES: usize = 4097
pub struct MaskParams { alpha: bool, backdrop: [u32; 3], transfer: Option<Arc<[u32]>>, }
[MaskParams] pub fn new(alpha: bool, backdrop: [f32; 3], transfer: Option<Arc<[u32]>>) -> Option<Arc<Self>>
[MaskParams] pub fn value(&self, color: [f32; 3], alpha: f32) -> f32
[MaskParams] pub fn outside(&self) -> f32
[MaskParams] pub fn seed(&self, isolated: bool) -> Option<[f32; 3]>
// content/compare.rs
pub fn same_scene(a: &Scene, b: &Scene) -> bool
```

### pdf-state (1349 prod, 532 test)
Files: color.rs (440), content/state.rs (485), content/soft_mask.rs (172), content/optional.rs (192),
content/meshes.rs (60).
Depends on: document, syntax, function::Function, filters::Cap, shading, scene (scene-model), resources
helpers (builder-resources) for soft_mask.
Called from outside: color::Space by content/resources and soft_mask.
Invariants and floats:
- `Space::parse` nesting limit 4; `MAX_COMPONENTS` 32; Indexed table truncated to `(hival+1)*n` exactly.
  ICCBased prefers a compatible /Alternate, else by /N. CalGray/CalRGB = device. CMYK: k subtraction in f32.
- `to_rgb`: clamp in f64 to `bounds(i)`, then cast to f32. Indexed: `round()` of the clamped value, entry
  `low + byte/255.0*(high-low)`. Lab: f, XYZ, Bradford adapt to D65 (matrices with those literal digits,
  row dot product in order), XYZ->sRGB, `powf(1.0/2.4)`, result f32.
- `GraphicsState` defaults: line_width 1.0, miter 10.0, DeviceGray black fill/stroke, horizontal_scale 100.0,
  alphas 1.0; `dash: Arc<[f64]>`. `StrokeKey` stores dash inline if <= 4 (representation only).
  `clamp_unit(v) = v.clamp(0,1) as f32`.
- optional.rs: `OptionalContent::load(doc)` computes hidden OCGs; OCG/OCMD/VE, depth 32, 4096 nodes.
  `MarkedContent{depth, hidden_at}` is a counter, not a stack.
- soft_mask.rs: transfer table = `function.eval(i/4096.0) as f32`, clamped, stored as bits; cache by ref and
  by content, total 32 MiB.
- meshes.rs: page-wide vertex budget `MAX_PAGE_VERTICES`, per-object "room" remembered; carried across redo
  in parallel chunks.
Shared state: `SharedSpace(Arc<Space>)` identity (see 3.2).
Tests: color/tests.rs, content/soft_mask/tests.rs, inline tests in optional.rs.
Signatures:
```rust
// color.rs
pub const MAX_COMPONENTS: usize = 32
pub enum Space { Gray, Rgb, Cmyk, Lab(Lab), Indexed(Box<Indexed>), Tint(Box<Tint>), }
pub struct Lab { pub white: [f64; 3], pub range: [f64; 4], }
pub struct Indexed { pub base: Space, pub hival: u8, pub table: Vec<u8>, }
pub struct Tint { pub components: usize, pub kind: TintKind, }
pub enum TintKind { Nothing, All, Alternate { space: Space, transform: Function, }, }
[Space] pub fn parse(doc: &Document, raw: &Obj) -> Result<Space, Error>
[Space] pub fn components(&self) -> usize
[Space] pub fn bounds(&self, i: usize) -> (f64, f64)
[Space] pub fn default_decode(&self, i: usize, bits: u32) -> (f64, f64)
[Space] pub fn initial(&self) -> Vec<f64>
[Space] pub fn to_rgb(&self, components: &[f64]) -> Result<Option<[f32; 3]>, Error>
// content/state.rs
pub struct FontDefId(pub u32);
pub struct PatternDefId(pub u32);
pub enum DeviceSpace { Gray, Rgb, Cmyk, }
[DeviceSpace] pub fn components(self) -> usize
[DeviceSpace] pub fn initial_rgb(self) -> [f32; 3]
[DeviceSpace] pub fn to_rgb(self, components: &[f32]) -> [f32; 3]
pub struct SharedSpace(pub Arc<Space>);
pub enum ColorSpace { Device(DeviceSpace), Pattern(Option<DeviceSpace>), Special(SharedSpace), PatternSpecial(SharedSpace), }
[ColorSpace] pub fn initial_color(&self) -> Result<ColorValue, Error>
pub struct PatternColor { pub rgb: [f32; 3], pub space: DeviceSpace, }
pub struct PatternColorKey { pub rgb: [u32; 3], pub space: u8, }
[PatternColor] pub fn key(self) -> PatternColorKey
pub enum ColorValue { Rgb([f32; 3]), Pattern { def: PatternDefId, color: Option<PatternColor>, }, UnsetPattern, Invisible, }
pub enum ColorValueKey { Rgb([u32; 3]), Pattern { def: PatternDefId, color: Option<PatternColorKey>, }, UnsetPattern, Invisible, }
[ColorValue] pub fn from_tint(rgb: Option<[f32; 3]>) -> ColorValue
[ColorValue] pub fn key(self) -> ColorValueKey
pub fn clamp_unit(v: f64) -> f32
pub fn matrix_bits(m: Matrix) -> [u64; 6]
pub fn blend_code(blend: Blend) -> u8
pub fn parse_blend_name(name: &[u8]) -> Option<Blend>
pub fn line_cap_code(cap: LineCap) -> u8
pub fn parse_line_cap(n: i64) -> Result<LineCap, crate::error::Error>
pub fn line_join_code(join: LineJoin) -> u8
pub fn parse_line_join(n: i64) -> Result<LineJoin, crate::error::Error>
pub struct GraphicsState { pub ctm: Matrix, pub line_width: f64, pub line_cap: LineCap, pub line_join: LineJoin, pub miter_limit: f64, pub dash: Arc<[f64]>, pub dash_phase: f64, pub fill_space: ColorSpace, pub fill_color: ColorValue, pub stroke_space: ColorSpace, pub stroke_color: ColorValue, pub char_spacing: f64, pub word_spacing: f64, pub horizontal_scale: f64, pub leading: f64, pub font: Option<FontDefId>, pub font_size: f64, pub render_mode: i64, pub rise: f64, pub text_matrix: Matrix, pub text_line_matrix: Matrix, pub blend: Blend, pub fill_alpha: f32, pub stroke_alpha: f32, pub soft_mask: Option<crate::scene::SoftMask>, pub clip: Option<ClipId>, }
[GraphicsState] pub fn scene_state(&self) -> State
[GraphicsState] pub fn stroke_style(&self) -> StrokeStyle
pub struct StateKey { clip: Option<u32>, blend: u8, fill_alpha: u32, stroke_alpha: u32, soft_mask: Option<( u32, [u64; 6], Option<std::sync::Arc<crate::soft_mask::MaskParams>>, )>, }
pub fn state_key(state: &State) -> StateKey
pub struct ClipKey { parent: Option<u32>, path: u32, to_node: [u64; 6], rule: u8, }
pub fn clip_key(clip: &Clip) -> ClipKey
pub struct WordHasher(u64);
pub type StrokeMap<V> = std::collections::HashMap<StrokeKey, V, std::hash::BuildHasherDefault<WordHasher>>
pub struct StrokeKey { width: u64, cap: u8, join: u8, miter_limit: u64, dash: DashKey, dash_phase: u64, }
pub fn stroke_key(style: &StrokeStyle) -> StrokeKey
// content/soft_mask.rs
pub struct TransferTables { by_ref: HashMap<ObjRef, Arc<[u32]>>, bytes: usize, limit: usize, }
pub fn parse_soft_mask( doc: &Document, obj: &Obj, tables: &mut TransferTables, ) -> Result<SoftMaskAction, Error>
// content/optional.rs
pub struct OptionalContent { declared: bool, hidden: HashSet<ObjRef>, }
[OptionalContent] pub fn load(doc: &Document) -> Self
[OptionalContent] pub fn is_hidden(&self, doc: &Document, object: &Obj) -> bool
pub fn is_declared(doc: &Document) -> bool
pub struct MarkedContent { depth: u32, hidden_at: Option<u32>, }
[MarkedContent] pub fn begin(&mut self, hidden: bool)
[MarkedContent] pub fn end(&mut self)
[MarkedContent] pub fn hidden(&self) -> bool
// content/meshes.rs
pub(crate) struct MeshBudget { used: usize, rooms: HashMap<ObjRef, usize>, }
[MeshBudget] pub(crate) fn take( &mut self, doc: &Document, raw: &Obj, prefetched: Option<Shading>, ) -> Result<Shading, Error>
pub(crate) fn is_lattice(doc: &Document, value: &Obj) -> bool
```

### builder-resources (2315 prod, 56 test)
Files: content/resources.rs (953), content/builder.rs (1120), content/prefetch.rs (242).
Depends on: document, pages::PageInfo, syntax, filters, flate, source, pool, shading, scene-model, pdf-state,
pdf-fonts (fonts::load::load), fonts-unembedded (standard::load), image-decode (Shrink, jpx, masks),
image-deferred (placeholders), interp-core (execute_content, to build form and pattern nodes).
`resources.rs` lines ~1-105 (get_optional, required, as_number, as_integer, parse_*array) are used by fonts and
text too: port them first.
Invariants:
- `ResourceScopeId{Page, Indirect(ObjRef), Owner(ObjRef)}` keys per-scope caches of resolved names.
- Form nodes are memoized by `NodeKey` = (object, resources, ALL inherited state bits) so the same form under a
  different state builds a new node; pattern cells by (object, resources, color). A missed or extra key field
  changes output (stale color) or table layout.
- `active: Vec<ObjRef>` detects recursion; MAX_DEPTH 300.
- Interning policy (table contents depend on it): matrix/paint/tiling compare ONLY with the last one;
  state = last then HashMap; clip and stroke = HashMap.
- `form_inputs` resets ctm, text matrices and clip; a transparency group also resets blend/alpha/soft mask,
  otherwise the mask's to_node is composed with the inverse placement.
- `build_page_scene`: concatenates /Contents (bounded by STREAM_LIMIT), prefetches shadings if source > 1 MiB
  (pool::parallel_map; streams >= 8 MiB compressed two at a time), prefetches pattern streams/headers
  (>= 8 patterns, up to 4 threads with Mutex+Condvar queue, 16 MiB per stream / 128 MiB total; the total check
  races near the cap), `source.advise(DontNeed)` if total >= 8 MiB, then chooses serial / streaming / chunked.
  `raw_flate_contents` = the streaming eligibility test: non-empty /Contents, no declared optional content,
  every content stream has filter exactly FlateDecode and no (non-null) DecodeParms, total compressed
  >= 8 MiB (content.rs then applies its own 4 MiB / 32 MiB thresholds to what passes).
- `parse_font`: fonts::load::load first; else non-embedded Helvetica with WinAnsi/Standard -> glyph-run path;
  else fonts::standard::load.
- `parse_image_source(doc, dict, input, Option<Shrink>)`: MAX_IMAGE_BYTES = 3<<29; lazy Flate passthrough
  (`flate_range`, copies when encrypted); 1-bit gray unpack; masks.
Prefetch is an optimization: output must not depend on it (a sequential port is valid).
Drop: `CloseOnDrop` closes the queue.
Tests: content/tests.rs (interp-core), inline test in builder.rs.
Signatures:
```rust
// content/resources.rs
pub enum ResourceScopeId { Page, Indirect(ObjRef), Owner(ObjRef), }
pub fn get_optional(doc: &Document, dict: &Dict, key: &[u8]) -> Result<Option<Obj>, Error>
pub fn required(doc: &Document, dict: &Dict, key: &[u8], what: &'static str) -> Result<Obj, Error>
pub fn as_number(obj: &Obj, what: &str) -> Result<f64, Error>
pub fn as_integer(obj: &Obj, what: &str) -> Result<i64, Error>
pub fn parse_number_array(doc: &Document, obj: &Obj, what: &str) -> Result<Vec<f64>, Error>
pub fn parse_matrix_values(vals: &[f64], what: &str) -> Result<Matrix, Error>
pub fn parse_optional_matrix(doc: &Document, dict: &Dict, key: &[u8]) -> Result<Matrix, Error>
pub fn parse_rect_array(vals: &[f64], what: &str) -> Result<Rect, Error>
pub enum FormResources { Own { scope: ResourceScopeId, dict: Arc<Dict>, }, Inherit, }
pub struct FormDef { pub object: ObjRef, pub stream: Arc<Stream>, pub bbox: Option<Rect>, pub matrix: Matrix, pub group: Option<Group>, pub resources: FormResources, }
pub fn parse_form_def( doc: &Document, reference: ObjRef, stream: Arc<Stream>, ) -> Result<FormDef, Error>
pub enum PaintType { Colored, Uncolored, }
pub struct PatternHeader { pub object: ObjRef, pub stream: Arc<Stream>, pub stream_bbox: Rect, pub x_step: f64, pub y_step: f64, pub matrix: Matrix, pub paint_type: PaintType, pub resources: FormResources, }
pub enum ParsedPattern { Tiling(PatternHeader), Shading { shading: Obj, matrix: Matrix, ext_gstate: Option<Obj>, }, }
pub fn parse_pattern_header(doc: &Document, raw: &Obj) -> Result<ParsedPattern, Error>
pub fn parse_tiling_pattern_header( doc: &Document, reference: ObjRef, stream: Arc<Stream>, ) -> Result<PatternHeader, Error>
pub enum SoftMaskAction { None, Mask { form: ObjRef, params: Option<Arc<MaskParams>>, }, }
pub struct ExtGStateDef { pub line_width: Option<f64>, pub line_cap: Option<LineCap>, pub line_join: Option<LineJoin>, pub miter_limit: Option<f64>, pub dash: Option<(Vec<f64>, f64)>, pub fill_alpha: Option<f32>, pub stroke_alpha: Option<f32>, pub blend: Option<Blend>, pub soft_mask: Option<SoftMaskAction>, pub font: Option<(ObjRef, f64)>, pub ais_true: bool, }
pub fn parse_extgstate( doc: &Document, obj: &Obj, tables: &mut TransferTables, ) -> Result<ExtGStateDef, Error>
pub struct WidthsTable { pub first_char: i64, pub widths: Vec<f64>, }
pub struct FontDef { pub widths: Option<WidthsTable>, pub embedded: Option<Arc<PdfFont>>, pub standard_encoding: bool, }
pub fn parse_font(doc: &Document, raw: &Obj) -> Result<FontDef, Error>
pub fn parse_color_space_obj(doc: &Document, raw: &Obj) -> Result<ColorSpace, Error>
pub fn parse_color_space_name(name: &[u8]) -> Result<ColorSpace, Error>
pub fn parse_device_space(name: &[u8]) -> Result<DeviceSpace, Error>
pub(crate) fn parse_interpolate(doc: &Document, dict: &Dict) -> Result<bool, Error>
pub(crate) enum ImageInput<'a> { Stream(&'a Stream), Inline(&'a [u8]), }
[ImageInput<'_>] pub(crate) fn raw<'a>(&'a self, doc: &'a Document) -> Result<&'a [u8], Error>
[ImageInput<'_>] pub(crate) fn samples( &self, doc: &Document, dict: &Dict, expected: usize, ) -> Result<Vec<u8>, Error>
pub(crate) fn image_size(doc: &Document, dict: &Dict) -> Result<(u32, u32), Error>
pub(crate) fn parse_image_source( doc: &Document, dict: &Dict, input: ImageInput<'_>, shrink: Option<Shrink>, ) -> Result<ImageSource, Error>
pub(crate) fn image_header(doc: &Document, dict: &Dict) -> Result<((u32, u32), i64), Error>
pub(crate) fn lazy_rgb( doc: &Document, dict: &Dict, input: &ImageInput<'_>, (size, bits): ((u32, u32), i64), ) -> Result<bool, Error>
pub(crate) fn flate_range( doc: &Document, stream: &Stream, predictor: Option<Predictor>, ) -> Result<ImageData, Error>
pub(crate) fn large_predicted<'a>( doc: &Document, dict: &Dict, input: &ImageInput<'a>, size: (u32, u32), limit: u64, ) -> Result<Option<(&'a Stream, Predictor)>, Error>
// content/builder.rs
pub const MAX_DEPTH: usize = 300
pub struct ResourceTable { pub dict: Arc<Dict>, pub fonts: HashMap<Vec<u8>, FontDefId>, pub extgstates: HashMap<Vec<u8>, Arc<ExtGStateDef>>, pub patterns: Vec<(Vec<u8>, PatternDefId)>, pub colorspaces: HashMap<Vec<u8>, ColorSpace>, pub shadings: HashMap<Vec<u8>, ShadingId>, pub xobjects: HashMap<Vec<u8>, Obj>, }
pub enum PatternInfo { Tiling { object: ObjRef, stream: Arc<Stream>, bbox: Rect, x_step: f64, y_step: f64, matrix: Matrix, paint_type: PaintType, effective_scope: ResourceScopeId, }, Shading { ext_gstate: Option<Arc<ExtGStateDef>>, shading: ShadingId, matrix: Matrix, }, }
pub struct Builder<'d> { pub doc: &'d Document, pub scene: Scene, optional_content: Option<OptionalContent>, resource_tables: HashMap<ResourceScopeId, ResourceTable>, node_cache: HashMap<NodeKey, NodeId>, state_cache: HashMap<StateKey, StateId>, last_matrix: Option<(Matrix, MatrixId)>, last_paint: Option<(Paint, PaintId)>, last_tiling: Option<(Tiling, TilingId)>, last_state: Option<(State, StateId)>, clip_cache: HashMap<crate::content::state::ClipKey, ClipId>, transfers: super::soft_mask::TransferTables, stroke_cache: StrokeMap<StrokeId>, active: Vec<ObjRef>, forms: HashMap<ObjRef, Arc<FormDef>>, fonts: Vec<FontDef>, font_refs: HashMap<ObjRef, FontDefId>, patterns: Vec<PatternInfo>, shading_refs: HashMap<ObjRef, ShadingId>, image_refs: HashMap<ObjRef, ImageId>, pub(crate) stencil_refs: HashMap<(ObjRef, [u32; 3]), ImageId>, pub(crate) annotation_bytes: Option<usize>, prefetched_streams: HashMap<ObjRef, Vec<u8>>, prefetched_headers: HashMap<ObjRef, crate::content::resources::PatternHeader>, live_content: usize, prefetched_shadings: HashMap<ObjRef, crate::shading::Shading>, pub(crate) meshes: MeshBudget, pub(crate) text: crate::content::embedded_text::OutlineText, }
[Builder<'d>] pub fn new(doc: &'d Document) -> Self
[Builder<'d>] pub(crate) fn new_seeded( doc: &'d Document, fonts: Vec<FontDef>, patterns: Vec<PatternInfo>, scene: Scene, ) -> Self
[Builder<'d>] pub(crate) fn into_parts(self) -> (Scene, Vec<FontDef>, Vec<PatternInfo>)
[Builder<'d>] pub fn ensure_scope(&mut self, scope: ResourceScopeId, dict: Arc<Dict>)
[Builder<'d>] pub(crate) fn category_dict( &self, scope: ResourceScopeId, category: &[u8], ) -> Result<Option<Arc<Dict>>, Error>
[Builder<'d>] pub fn intern_matrix(&mut self, matrix: Matrix) -> MatrixId
[Builder<'d>] pub fn intern_paint(&mut self, paint: Paint) -> PaintId
[Builder<'d>] pub fn intern_tiling(&mut self, tiling: Tiling) -> TilingId
[Builder<'d>] pub fn intern_state(&mut self, state: State) -> StateId
[Builder<'d>] pub fn intern_clip( &mut self, parent: Option<ClipId>, path: PathId, to_node: Matrix, rule: crate::scene::FillRule, ) -> ClipId
[Builder<'d>] pub fn intern_stroke(&mut self, style: StrokeStyle) -> StrokeId
[Builder<'d>] pub fn get_font(&mut self, scope: ResourceScopeId, name: &[u8]) -> Result<FontDefId, Error>
[Builder<'d>] pub fn get_font_ref(&mut self, reference: ObjRef) -> Result<FontDefId, Error>
[Builder<'d>] pub fn font_def(&self, id: FontDefId) -> &FontDef
[Builder<'d>] pub fn get_extgstate( &mut self, scope: ResourceScopeId, name: &[u8], ) -> Result<Arc<ExtGStateDef>, Error>
[Builder<'d>] pub fn is_hidden(&mut self, object: &Obj) -> bool
[Builder<'d>] pub fn hidden_properties( &mut self, scope: ResourceScopeId, name: &[u8], ) -> Result<bool, Error>
[Builder<'d>] pub fn get_colorspace( &mut self, scope: ResourceScopeId, name: &[u8], ) -> Result<ColorSpace, Error>
[Builder<'d>] pub fn get_shading(&mut self, scope: ResourceScopeId, name: &[u8]) -> Result<ShadingId, Error>
[Builder<'d>] pub fn get_shading_from_obj(&mut self, raw: &Obj) -> Result<ShadingId, Error>
[Builder<'d>] pub fn get_xobject_raw(&mut self, scope: ResourceScopeId, name: &[u8]) -> Result<Obj, Error>
[Builder<'d>] pub fn get_form_def(&mut self, reference: ObjRef) -> Result<Arc<FormDef>, Error>
[Builder<'d>] pub fn get_image_id(&mut self, reference: ObjRef) -> Result<ImageId, Error>
[Builder<'d>] pub fn get_pattern_def( &mut self, scope: ResourceScopeId, name: &[u8], ) -> Result<PatternDefId, Error>
[Builder<'d>] pub fn pattern_info(&self, id: PatternDefId) -> &PatternInfo
[Builder<'d>] pub fn build_form_node( &mut self, def: &FormDef, caller_scope: ResourceScopeId, parent_state: &GraphicsState, placement: Matrix, depth: usize, ) -> Result<NodeId, Error>
[Builder<'d>] pub fn build_pattern_cell( &mut self, def_id: PatternDefId, color: Option<PatternColor>, depth: usize, ) -> Result<NodeId, Error>
[Builder<'d>] pub fn build_page_scene_with_options( mut self, page: &PageInfo, options: crate::content::ParallelOptions, ) -> Result<Scene, Error>
[Builder<'d>] pub fn build_page_scene_with_options_stats( mut self, page: &PageInfo, options: crate::content::ParallelOptions, ) -> Result<(Scene, crate::content::ParallelStats), Error>
[Builder<'d>] pub(crate) fn raw_flate_contents<'a>(&'a self, page: &PageInfo) -> Option<Vec<&'a [u8]>>
[Builder<'d>] pub fn build_page_scene(mut self, page: &PageInfo) -> Result<Scene, Error>
[Builder<'d>] pub fn apply_soft_mask_action( &mut self, state: &mut GraphicsState, scope: ResourceScopeId, action: &SoftMaskAction, ctm: Matrix, depth: usize, ) -> Result<(), Error>
// content/prefetch.rs
pub(super) type PrefetchedPatterns = (HashMap<ObjRef, Vec<u8>>, HashMap<ObjRef, PatternHeader>)
pub(super) fn prefetch_pattern_streams( doc: &Document, resources: &Arc<Dict>, ) -> Option<PrefetchedPatterns>
```

### lexing (1266 prod, 202 test)
Files: content/lexer.rs (755), content/operands.rs (234), content/inline.rs (277).
Depends on: error, syntax (inline.rs uses syntax::Lexer for the image dictionary), filters (trial decode).
Invariants:
- `Lexer<'a, const B: bool>` reads `&'a [Vec<u8>]` chunks as ONE stream (tokens may cross chunks);
  `B=true` = bounded range for parallel chunks with `boundary_bad` flag. Two entry points `next_common`
  (fast path) and `next` must agree (test `common_lexer_matches_general`).
- Numbers: <= 15 digits `mantissa as f64 / POW10[frac]` (exact), otherwise `str::parse::<f64>` (non-finite is
  a syntax error; a non-number is a Keyword). Blood needs a correctly rounded float parser. `-0` keeps sign.
- Names `#xx` decoding returns borrowed or owned (Cow). Literal strings: escapes, octal & 0xFF, CR/CRLF -> LF;
  odd hex padded.
- `OperandStack`: fixed ring of 64 keeping the LAST 64, `total` counts all; error texts "el operador {name}
  necesita {n} operandos y tiene {m}".
- inline.rs: `read(bytes, resolve)` expands abbreviations, finds the end by /Length, raw size, or searching
  `EI` followed by plausible content plus trial decode (max 8 trials). `may_contain(chunks)` looks for BI
  and disables chunk cuts.
Tokens borrow from the chunk (`Token<'a>{kind, offset}`): needs Blood views or (start,len).
Tests: inline tests in lexer.rs (number bits, strings/comments, multiple chunks), content/tests.rs.
Signatures:
```rust
// content/lexer.rs
pub enum TokenKind<'a> { Number(f64), Name(&'a [u8]), Literal(&'a [u8]), Hex(&'a [u8]), ArrayStart, ArrayEnd, DictStart, DictEnd, Keyword(&'a [u8]), }
pub struct Token<'a> { pub kind: TokenKind<'a>, pub offset: u64, }
pub struct Lexer<'a, const B: bool = false> { chunks: &'a [Vec<u8>], chunk: usize, pos: usize, offset_base: u64, limit: u64, total_len: u64, boundary_bad: bool, }
[Lexer<'a, false>] pub fn new(chunks: &'a [Vec<u8>]) -> Self
[Lexer<'a, true>] pub fn new_range(chunks: &'a [Vec<u8>], start: u64, end: u64) -> Self
[Lexer<'a, B>] pub fn boundary_bad(&self) -> bool
[Lexer<'a, B>] pub fn at_limit(&self) -> bool
[Lexer<'a, B>] pub fn mark_limit_bad(&mut self)
[Lexer<'a, B>] pub fn offset(&self) -> u64
[Lexer<'a, B>] pub fn rest(&self) -> &'a [u8]
[Lexer<'a, B>] pub fn advance(&mut self, count: usize)
[Lexer<'a, B>] pub fn next_common(&mut self) -> Result<Option<Token<'a>>, Error>
[Lexer<'a, B>] pub fn next(&mut self) -> Result<Option<Token<'a>>, Error>
pub fn decode_name(raw: &[u8]) -> Result<Cow<'_, [u8]>, Error>
pub enum StringKind { Literal, Hex, }
pub fn decode_string(raw: &[u8], kind: StringKind, out: &mut Vec<u8>)
// content/operands.rs
pub enum ArrayItem<'a> { Number(f64), Name(&'a [u8]), Str(&'a [u8], StringKind), Bool, Null, Other, }
pub enum Operand<'a> { Number(f64), Name(&'a [u8]), Str(&'a [u8], StringKind), Bool, Null, Dict, Array { start: u32, len: u32, }, }
pub struct OperandStack<'a> { slots: [Operand<'a>; CAP], total: usize, }
[OperandStack<'a>] pub fn new() -> Self
[OperandStack<'a>] pub fn push(&mut self, op: Operand<'a>)
[OperandStack<'a>] pub fn reset(&mut self)
[OperandStack<'a>] pub fn len(&self) -> usize
[OperandStack<'a>] pub fn require(&self, n: usize, name: &str) -> Result<(), Error>
[OperandStack<'a>] pub fn back(&self, back: usize) -> Result<Operand<'a>, Error>
[OperandStack<'a>] pub fn number(&self, back: usize, name: &str) -> Result<f64, Error>
[OperandStack<'a>] pub fn integer(&self, back: usize, name: &str) -> Result<i64, Error>
[OperandStack<'a>] pub fn name(&self, back: usize, name: &str) -> Result<&'a [u8], Error>
[OperandStack<'a>] pub fn string(&self, back: usize, name: &str) -> Result<(&'a [u8], StringKind), Error>
[OperandStack<'a>] pub fn array(&self, back: usize, name: &str) -> Result<(usize, usize), Error>
pub fn parse_array<'a, const B: bool>( lex: &mut Lexer<'a, B>, arena: &mut Vec<ArrayItem<'a>>, offset: u64, ) -> Result<(usize, usize), Error>
pub fn skip_array<'a, const B: bool>(lex: &mut Lexer<'a, B>) -> Result<(), Error>
pub fn skip_dict<'a, const B: bool>(lex: &mut Lexer<'a, B>) -> Result<(), Error>
// content/inline.rs
pub(crate) struct Inline { pub dict: Dict, pub data: Range<usize>, pub end: usize, }
pub(crate) fn read( bytes: &[u8], resolve: impl FnOnce(&mut Dict) -> Result<Option<usize>, Error>, ) -> Result<Inline, Error>
pub(crate) fn may_contain(chunks: &[Vec<u8>]) -> bool
```

### interp-core (2520 prod, 1922 test)
File: content/interp.rs (single file, slightly over 2500; `handle_operator` is most of it).
Depends on: lexing, pdf-state, scene-model, builder-resources, painting-page (shading patterns, outline text,
images), pdf-fonts, geom.
Structure: `PathState` (builder, current point, subpath start, pending W/W*), `Exec<'a>` (boxed: recursion),
`Builder::execute_content(chunks, scope, Box<GraphicsState>, depth) -> Vec<Op>`,
`execute_range::<SPEC>(chunks,start,end,scope,depth,ExecStart) -> ExecOutcome`, `handle_operator::<SPEC>`.
SPEC mode (speculative parallel chunk): state is guessed; `SpecControl` records in `INH_*` bitmasks (24 bits)
which inherited fields were read/written and emits fixups (`PathFixup`, `InheritedStroke`, `ClipMeta`,
`PathEntryMeta`). `renounce()` aborts speculation for gs/sh/Do/BI/patterns and anything creating nodes. The
exact set of read/write bits is what makes parallel == serial: port it together with parallel-chunks.
Behaviour:
- `cm`: `ctm = m.then(ctm)`. `Tf` caches the last name. `Tr` outside 0..=7 -> Unsupported.
- Unknown operator: ignored inside BX/EX; a name in the known list without a handler -> Unsupported; an unknown
  word -> skipped (speculation renounces). `is_known_operator`.
- `v` uses the current point; `c/v/y` go through `curve_to` (line normalization). W/W* apply AFTER painting
  via `intern_clip`. `B/b` with transparency -> Unsupported; ExtGState /AIS true -> Unsupported.
- Standard text (`show_standard_bytes`), keep this exact order (f64):
  `hscale = Tz/100.0; scale_x = size*hscale; glyph x = (local_x/scale_x) as f32 (0 if scale_x==0);
   tx = (width/1000.0*size + Tc + (code==32 ? Tw : 0)) * hscale;
   Tm = (a,b,c,d, tx*a+e, tx*b+f); local_x += tx`.
  `TJ` number: `tx = (-n/1000.0)*size*hscale`. Run `to_node = scale(size*hscale,size).then(translate(0,rise))
  .then(text origin).then(ctm)`.
- `paint_shading` (sh), `do_xobject` (form placement = matrix.then(ctm), skipped if not invertible; image),
  `resolve_paint`, `finish_paint`.
- Error messages are Spanish and reach the user.
Tests: content/tests.rs (44 tests, `Blob`-built PDFs), parallel/tests.rs for SPEC.
Signatures:
```rust
// content/interp.rs
pub(crate) struct PathState { pub(crate) builder: PathBuilder, pub(crate) has_path: bool, pub(crate) path_ctm: Matrix, pub(crate) current: Option<Point>, pub(crate) subpath_start: Option<Point>, pub(crate) pending_nonzero: bool, pub(crate) pending_evenodd: bool, }
[PathState] pub(crate) fn new() -> Self
pub(crate) const INH_LINE_WIDTH: u32 = 1 << 0; pub(crate) const INH_LINE_CAP: u32 = 1 << 1; pub(crate) const INH_LINE_JOIN: u32 = 1 << 2; pub(crate) const INH_MITER_LIMIT: u32 = 1 << 3; pub(crate) const INH_DASH: u32 = 1 << 4; pub(crate) const INH_FILL_SPACE:  ...
pub(crate) const STROKE_INH_MASK: u32 = INH_LINE_WIDTH | INH_LINE_CAP | INH_LINE_JOIN | INH_MITER_LIMIT | INH_DASH
pub(crate) const DEFAULT_CHECK_MASK: u32 = INH_FILL_SPACE | INH_STROKE_SPACE | INH_CHAR_SPACING | INH_WORD_SPACING | INH_HORIZONTAL_SCALE | INH_LEADING | INH_FONT | INH_FONT_SIZE | INH_RENDER_MODE | INH_RISE | INH_TEXT_MATRIX | INH_TEXT_LINE_MATRIX | INH_BLEND ...
pub(crate) enum PriorPoint { Current, Subpath, }
pub(crate) struct PathFixup { pub point_index: usize, pub source: PriorPoint, }
pub(crate) struct InheritedStroke { pub flags: u32, }
pub(crate) enum ClipParent { Local(Option<ClipId>), Inherited, }
pub(crate) struct ClipMeta { pub parent: ClipParent, pub path_ctm_local: Option<Matrix>, }
pub(crate) struct PathEntryMeta { pub continues_prior: bool, pub fixups: Vec<PathFixup>, pub leading_virtual_close: bool, }
pub(crate) struct SpecControl { pub flags: u32, pub saved_flags: Vec<u32>, pub used_ctm: bool, pub used_default: u32, pub prior_possible: bool, pub current_sym: Option<PriorPoint>, pub subpath_sym: Option<PriorPoint>, pub fixups: Vec<PathFixup>, pub leading_virtual_close: bool, pub path_has_data: bool, pub local_ctm_captured: bool, pub local_path_ctm: Matrix, pub resets: usize, pub pending_nz_inherited: bool, pub pending_eo_inherited: bool, pub used_inherited_nz: bool, pub used_inherited_eo: bool, pub pending_nz_override: Option<bool>, pub pending_eo_override: Option<bool>, pub requires_prior_open: bool, pub clip_before_path: bool, pub bt_depth: i64, pub renounced: bool, pub inherited_paint_fill: Option<PaintId>, pub inherited_paint_stroke: Option<PaintId>, pub stroke_meta: HashMap<StrokeId, InheritedStroke>, pub stroke_ids: HashMap<(StrokeKey, u32), StrokeId>, pub state_meta: HashMap<StateId, u32>, pub state_ids: HashMap<(StateKey, u32), StateId>, pub last_state: Option<(State, u32, StateId)>, pub clip_meta: HashMap<ClipId, ClipMeta>, pub path_meta: Option<(PathId, PathEntryMeta)>, pub dual_matrices: HashMap<MatrixId, Matrix>, }
[SpecControl] pub(crate) fn new() -> Self
[SpecControl] pub(crate) fn reset_path_state(&mut self)
pub(crate) struct ExecStart { pub state: GraphicsState, pub saved: Vec<GraphicsState>, pub path: PathState, pub bx_depth: u32, pub spec: Option<Box<SpecControl>>, }
pub(crate) struct ExecOutcome { pub ops: Vec<Op>, pub state: GraphicsState, pub saved: Vec<GraphicsState>, pub path: PathState, pub bx_depth: u32, pub operands_len: usize, pub boundary_bad: bool, pub spec: Option<Box<SpecControl>>, }
[ExecStart] pub(crate) fn serial(initial: GraphicsState) -> Self
[ExecStart] pub(crate) fn speculative( ctm: Matrix, fill_space: ColorSpace, stroke_space: ColorSpace, ) -> Self
pub struct Exec<'a> { pub(crate) scope: ResourceScopeId, pub(crate) depth: usize, pub(crate) state: GraphicsState, saved: Vec<GraphicsState>, pub(crate) ops: Vec<Op>, operands: OperandStack<'a>, arena: Vec<ArrayItem<'a>>, path: PathState, bx_depth: u32, pub(crate) spec: Option<Box<SpecControl>>, run_glyphs: Vec<RunGlyph>, last_font: Option<(Vec<u8>, crate::content::state::FontDefId)>, marks: MarkedContent, }
[Exec<'a>] pub(crate) fn hidden(&self) -> bool
[Exec<'a>] pub(crate) fn scope(&self) -> ResourceScopeId
[Exec<'a>] pub(crate) fn graphics(&self) -> &GraphicsState
[Exec<'a>] pub(crate) fn path_mut(&mut self) -> &mut PathState
[Exec<'a>] pub(crate) fn push(&mut self, op: Op)
[Exec<'a>] pub(crate) fn renounce(&mut self)
pub(crate) enum ResolvedPaint { Paint(Paint), Shading(PatternDefId), }
pub(crate) enum PaintMode { Fill, Stroke, Both, }
[Builder<'d>] pub fn execute_content( &mut self, chunks: &[Vec<u8>], scope: ResourceScopeId, initial: Box<GraphicsState>, depth: usize, ) -> Result<Vec<Op>, Error>
[Builder<'d>] pub(crate) fn execute_range<const SPEC: bool>( &mut self, chunks: &[Vec<u8>], start: u64, end: u64, scope: ResourceScopeId, depth: usize, init: ExecStart, ) -> Result<ExecOutcome, Error>
[Builder<'d>] pub(crate) fn handle_operator<const SPEC: bool>( &mut self, exec: &mut Exec<'_>, word: &[u8], _offset: u64, ) -> Result<(), Error>
[Builder<'d>] pub(super) fn resolve_paint(&mut self, color: ColorValue, depth: usize) -> Resolved
[Builder<'d>] pub(crate) fn finish_paint<const SPEC: bool>( &mut self, exec: &mut Exec<'_>, mode: PaintMode, rule: FillRule, ) -> Result<(), Error>
[Builder<'d>] pub(crate) fn shows_fill(exec: &Exec<'_>) -> bool
[Builder<'d>] pub(crate) fn shows_stroke(exec: &Exec<'_>) -> bool
pub(crate) fn is_known_operator(word: &[u8]) -> bool
```

### painting-page (1616 prod, 737 test)
Files: content/interp/shading_pattern.rs (240), content/embedded_text.rs (370), content/images.rs (186),
content/stencil.rs (147), content/text.rs (43), content/annotations.rs (423), content/annotations/rewind.rs
(60), content.rs (147).
Depends on: interp-core, builder-resources, scene-model, pdf-state, lexing (inline), pdf-fonts, font-outlines
(content/text.rs code tables), image-decode, image-deferred (resolve, placeholders), pages, view,
render::fast (render_streaming / render_shrink_streaming), image::Image.
Public entry points are in content.rs: build_scene, build_scene_for, build_scene_with_options(_for,_stats),
render_page_streaming (used by bin/teseo.rs, visor, pliego). finish = build -> annotations::append ->
deferred::resolve(view).
Thresholds: streaming raster only if compressed content >= 32 MiB, clip-shrink streaming >= 4 MiB, and never
when annotations add ink.
- shading_pattern: fill = clip to path + Shade (/Background first); stroke = soft-mask node.
- embedded_text: outline cache `(font ptr, glyph) -> PathId`, MAX_PLACED_POINTS 1<<23, Type 3 glyphs as form
  nodes, text render modes 0..7, clip accumulation applied at ET (`apply_text_clip`).
  `to_user = translate(-dx,-dy).then(scale(size*hscale,size)).then(translate(0,rise)).then(tm)`,
  `to_node = to_user.then(ctm)`; advance horizontal `(width*size+spacing)*hscale`, vertical
  `v.advance*size+spacing`; matrix update `e = tx*a + ty*c + e`. In SPEC renounces.
- stencil: 1-bit image masks -> rectangles path (x = col/width, y = 1.0 - line/height); MAX_PIXELS 1<<28,
  MAX_RECTS 1<<21, PAGE_RECTS 3<<20.
- annotations: appearance streams as Child nodes, fit per ISO 12.5.5, NoRotate, MAX 1<<16. `lenient()` drops
  any annotation error except Io. `rewind::Mark([usize;14])` = lengths of all tables; on failure truncate and
  rebuild the Builder (caches and LostText discarded). `isolate_page_group`.
Tests: content/images/tests.rs, content/annotations/tests.rs, content/tests.rs.
Signatures:
```rust
// content.rs
pub fn build_scene(doc: &Document, page: &PageInfo) -> Result<Scene, Error>
pub fn build_scene_for(doc: &Document, page: &PageInfo, view: &View) -> Result<Scene, Error>
pub fn build_scene_with_options( doc: &Document, page: &PageInfo, options: ParallelOptions, ) -> Result<Scene, Error>
pub fn build_scene_with_options_for( doc: &Document, page: &PageInfo, options: ParallelOptions, view: &View, ) -> Result<Scene, Error>
pub fn build_scene_with_options_stats( doc: &Document, page: &PageInfo, options: ParallelOptions, ) -> Result<(Scene, ParallelStats), Error>
pub fn render_page_streaming( doc: &Document, page: &PageInfo, view: &View, ) -> Result<Option<crate::image::Image>, Error>
// content/interp/shading_pattern.rs
[Builder<'_>] pub(super) fn push_fill( &mut self, exec: &mut Exec<'_>, path: PathId, path_ctm: Matrix, rule: FillRule, resolved: ResolvedPaint, ) -> Result<(), Error>
[Builder<'_>] pub(super) fn push_stroke( &mut self, exec: &mut Exec<'_>, path: PathId, path_ctm: Matrix, resolved: ResolvedPaint, ) -> Result<(), Error>
// content/embedded_text.rs
pub(crate) struct OutlineText { paths: HashMap<(usize, u32), PathId>, clip: Option<PathBuilder>, pub(crate) uncolored: bool, placed_points: usize, }
[Builder<'_>] pub(crate) fn needs_outlines(&self, exec: &Exec<'_>) -> bool
[Builder<'_>] pub(crate) fn show_outlines( &mut self, exec: &mut Exec<'_>, mut bytes: &[u8], ) -> Result<(), Error>
[Builder<'_>] pub(crate) fn skips_color(&self, word: &[u8]) -> bool
[Builder<'_>] pub(crate) fn apply_text_clip(&mut self, exec: &mut Exec<'_>)
[Builder<'_>] pub(crate) fn adjust_text(&self, exec: &mut Exec<'_>, n: f64, local_x: &mut f64)
// content/images.rs
[Builder<'_>] pub(crate) fn operator<const SPEC: bool, const B: bool>( &mut self, exec: &mut Exec<'_>, lex: &mut Lexer<'_, B>, word: &[u8], offset: u64, ) -> Result<(), Error>
[Builder<'_>] pub(crate) fn is_stencil(&self, stream: &Stream) -> Result<bool, Error>
[Builder<'_>] pub(crate) fn paint_image(&mut self, exec: &mut Exec<'_>, image: ImageId)
[Builder<'_>] pub(crate) fn stencil_xobject( &mut self, exec: &mut Exec<'_>, reference: Option<ObjRef>, stream: &Stream, ) -> Result<(), Error>
// content/stencil.rs
pub(crate) const MAX_RECTS: usize = 1 << 21; /// Rectángulos que suman las de color liso de la página; las que no quepan se /// pintan como máscara. pub(crate) const PAGE_RECTS: usize = 3 << 20; pub(crate) fn is_mask(doc: &Document, dict: &Dict) -> Result<bool ...
pub(crate) fn stream_samples(doc: &Document, stream: &Stream) -> Result<Vec<u8>, Error>
pub(crate) fn inline_samples(doc: &Document, dict: &Dict, data: &[u8]) -> Result<Vec<u8>, Error>
pub(crate) fn painted_bit(doc: &Document, dict: &Dict) -> Result<bool, Error>
pub(crate) fn path(doc: &Document, dict: &Dict, samples: &[u8]) -> Result<PathBuilder, Error>
pub(crate) fn rectangles( data: &[u8], (width, height): (usize, usize), painted: bool, allowed: usize, ) -> Option<(PathBuilder, usize)>
// content/text.rs
pub struct CodeTables { pub glyphs: [u32; 256], pub outline: [bool; 256], pub advances: [f64; 256], }
pub fn code_tables(standard_encoding: bool) -> &'static CodeTables
// content/annotations.rs
pub(crate) struct Appearance { form: ObjRef, placement: Matrix, blend: Blend, }
pub(crate) fn adds_ink(doc: &Document, page: &PageInfo) -> Result<bool, Error>
pub(crate) fn append(doc: &Document, page: &PageInfo, scene: Scene) -> Result<Scene, Error>
// content/annotations/rewind.rs
pub(super) struct Mark([usize; 14]);
[Mark] pub(super) fn of(scene: &Scene) -> Self
[Mark] pub(super) fn rewind(&self, scene: &mut Scene)
```

### image-decode (1792 prod, 736 test)
Files: content/pixels.rs (435), content/jpx_image.rs (622), content/image_mask.rs (334),
content/image_mask/weights.rs (141), content/image_budget.rs (260).
Depends on: document, syntax, filters (for_each_row), flate, jpeg::Decoder, jbig2 (via filters), crate::jpx,
pdf-state (color spaces through resources), scene-model (ImageAlpha).
Invariants:
- Converter: `decoded = low + sample*(high-low)/max` in f64; rgb byte `(v*255.0 + 0.5) as u8` with v f32;
  1-component lookup table; cache limit 1<<16 entries.
- Shrink: target only if `w*h*4 <= pixels*3`; least = `ceil(2*drawn*factor - 1e-6)` clamped; `factor =
  sqrt(room)`. AreaReducer is exact integer (u64) area averaging; a weighted variant for alpha; output written
  in place into the Arc (`Arc::get_mut`). BUDGET 128 MiB, CEILING 512 MiB, MOST_SOURCE_PIXELS 1<<30.
- image_mask: SMask > color-key Mask > explicit stencil; /Matte Unsupported (jpx has its own unblend). Weights
  are 4 bits per pixel. `MaskCache` lives in Document: `Mutex<HashMap<(ObjRef,bool,Option<Size>),
  (ImageAlpha, Weak<[u8]>)>>` + one-entry `Mutex<Option<(ObjRef,bool,Weights)>>`; Weak means "reuse while
  someone still holds the pixels". A Blood port can keep strong refs (same output, more memory).
- jpx_image: stored_size, own_opacity, mask_in_data, ycc_to_rgb with f32 constants + round, unblend matte.
Tests: content/jpx_image/tests.rs (uses crate::jpx::tests codestream builder), image_mask/tests.rs,
image_budget/tests.rs. Byte-compare decoded planes.
Signatures:
```rust
// content/pixels.rs
pub fn is_dct(doc: &Document, dict: &Dict) -> Result<bool, Error>
pub(crate) fn last_filter_is(doc: &Document, dict: &Dict, name: &[u8]) -> Result<bool, Error>
pub(crate) fn decode_image( doc: &Document, dict: &Dict, input: &ImageInput<'_>, (size, bits, target): (Size, i64, Option<Size>), weights: Option<Weights>, ) -> Result<ImageData, Error>
pub(crate) fn decode_plane( doc: &Document, dict: &Dict, input: &ImageInput<'_>, (size, bits, target): (Size, i64, Option<Size>), channels: usize, ) -> Result<Arc<[u8]>, Error>
pub(crate) fn plane_rows( doc: &Document, dict: &Dict, input: &ImageInput<'_>, (size, bits, streamed): (Size, i64, bool), channels: usize, sink: &mut dyn FnMut(&[u8]), ) -> Result<(), Error>
pub(crate) fn reduced_rows( doc: &Document, dict: &Dict, input: &ImageInput<'_>, shape: (usize, (usize, usize), usize), row: &mut dyn FnMut(&[u16]) -> Result<(), Error>, ) -> Result<(), Error>
pub(crate) fn checked_bits(bits: i64) -> Result<usize, Error>
pub(crate) fn sample_rows( doc: &Document, dict: &Dict, input: &ImageInput<'_>, (components, size, bits): (usize, (usize, usize), usize), row: &mut dyn FnMut(&[u16]) -> Result<(), Error>, ) -> Result<(), Error>
pub(crate) fn coded_data<'a>( doc: &'a Document, dict: &Dict, input: &'a ImageInput<'_>, ) -> Result<(Cow<'a, [u8]>, Option<bool>), Error>
pub(crate) struct Converter<'s> { space: &'s Space, decode: Vec<(f64, f64)>, max: f64, table: Vec<Option<[u8; 3]>>, cache: HashMap<Vec<u16>, [u8; 3]>, direct: bool, }
[Converter<'s>] pub(crate) fn new( doc: &Document, dict: &Dict, space: &'s Space, bits: u32, ) -> Result<Self, Error>
[Converter<'s>] pub(crate) fn row(&mut self, samples: &[u16], out: &mut Vec<u8>) -> Result<(), Error>
// content/jpx_image.rs
pub(crate) fn is_jpx(doc: &Document, dict: &Dict) -> Result<bool, Error>
pub(crate) fn stored_size( doc: &Document, dict: &Dict, input: &ImageInput<'_>, shrink: Option<Shrink>, ) -> Result<Size, Error>
pub(crate) fn own_opacity( doc: &Document, dict: &Dict, input: &ImageInput<'_>, ) -> Result<bool, Error>
pub(crate) fn mask_in_data(doc: &Document, dict: &Dict) -> Result<i64, Error>
pub(crate) fn image( doc: &Document, dict: &Dict, input: &ImageInput<'_>, interpolate: bool, shrink: Option<Shrink>, ) -> Result<ImageSource, Error>
pub(crate) fn mask( doc: &Document, dict: &Dict, input: &ImageInput<'_>, target: Option<Size>, ) -> Result<(Size, Arc<[u8]>), Error>
// content/image_mask.rs
pub(crate) struct MaskCache { masks: Mutex<HashMap<MaskKey, CachedMask>>, weights: Mutex<Option<(ObjRef, bool, Weights)>>, }
[MaskCache] pub(crate) fn forget_weights(&self)
pub(crate) fn parse( doc: &Document, dict: &Dict, input: &ImageInput<'_>, (size, bits): (Size, i64), shrink: Option<Shrink>, ) -> Result<Option<ImageAlpha>, Error>
// content/image_mask/weights.rs
pub(crate) struct Weights { width: usize, height: usize, data: Arc<Vec<u8>>, filled: usize, }
pub(crate) struct WeightRow<'a> { weights: &'a Weights, start: usize, across: usize, }
[Weights] pub(crate) fn of((width, height): Size, alpha: &[u8]) -> Result<Self, Error>
[Weights] pub(crate) fn row(&self, y: usize, size: (usize, usize)) -> WeightRow<'_>
[WeightRow<'_>] pub(crate) fn at(&self, x: usize) -> u8
pub(crate) fn weights( doc: &Document, dict: &Dict, input: &ImageInput<'_>, (size, bits): (Size, i64), ) -> Result<Option<Weights>, Error>
// content/image_budget.rs
pub(crate) const BUDGET: usize = 128 << 20; /// Bytes que puede llegar a pedir el doble de lo dibujado. pub(crate) const CEILING: usize = 512 << 20; /// Píxeles de una imagen que se lee para reducirla, y su mayor lado. pub(crate) const MOST_SOURCE_PIXELS: u64  ...
pub(crate) fn unbudgeted(drawn: (f64, f64)) -> Self
pub(crate) fn target(&self, (width, height): Size) -> Option<Size>
pub(crate) fn least(&self, (width, height): Size) -> Size
pub(crate) fn factor(least: usize) -> f64
pub(crate) struct AreaReducer { source: (usize, usize), target: (usize, usize), channels: usize, columns: Vec<(u32, u32, u32)>, line: Vec<u64>, sums: Vec<u64>, row: usize, out: Arc<[u8]>, filled: usize, weights: Option<Weights>, }
[AreaReducer] pub(crate) fn new(source: Size, target: Size, channels: usize) -> Self
[AreaReducer] pub(crate) fn weighted(mut self, weights: Option<Weights>) -> Self
[AreaReducer] pub(crate) fn push(&mut self, samples: &[u8])
[AreaReducer] pub(crate) fn finish(self) -> Arc<[u8]>
```

### image-deferred (827 prod, 503 test)
Files: content/deferred.rs (265), deferred/budget.rs (142), deferred/footprint.rs (194),
deferred/stencils.rs (226).
Depends on: scene-model, image-decode, painting-page (stencil.rs), builder-resources (parse_image_source),
view::View, geom.
Flow of `resolve(doc, scene, view)`: stencils -> vector paths (BTreeMap by object, so deterministic);
`footprint::drawn_sizes` = max over placements of `(hypot(a,b), hypot(c,d))` of absolute matrices (nodes in
parents-first order; MAX_PLACES 16; images hidden under an opaque later image are skipped; `view` culls);
group identical pending images (inline stencils keyed by `format!("{dict:?}")` + bytes: in Blood any
injective structural key); `budget::plan` sorts groups by mask ref and picks a shrink factor; decode
sequentially; an optional-image failure becomes a 1x1 transparent `unseen()`; `image_masks.forget_weights()`.
EAGER = 64 MiB for annotation images. The shrink factor changes output bytes: port `plan`/`totals` exactly.
Tests: content/deferred/tests.rs (19 tests).
Signatures:
```rust
// content/deferred.rs
pub struct PendingImage { reference: Option<ObjRef>, input: Input, pub(crate) soft: bool, opaque: bool, optional: bool, stencil: Option<[f32; 3]>, }
pub(crate) enum Input { Stream(Arc<Stream>), Inline(Box<Dict>, Vec<u8>), }
pub(crate) fn placeholder( doc: &Document, reference: ObjRef, stream: Arc<Stream>, eager: Option<&mut usize>, ) -> Result<ImageSource, Error>
pub(crate) fn inline_placeholder( doc: &Document, dict: Dict, data: &[u8], optional: bool, ) -> Result<ImageSource, Error>
pub(crate) fn stencil_placeholder( doc: &Document, reference: Option<ObjRef>, input: Input, color: [f32; 3], optional: bool, ) -> Result<ImageSource, Error>
pub(crate) fn resolve(doc: &Document, scene: &mut Scene, view: Option<&View>) -> Result<(), Error>
// content/deferred/budget.rs
pub(super) struct Plan { pub factor: Option<f64>, pub coarse: bool, }
pub(super) type MaskRef = (ObjRef, bool)
pub(super) fn plan(doc: &Document, groups: &mut [Group]) -> Result<Plan, Error>
pub(super) fn totals(doc: &Document, groups: &mut [Group]) -> Result<(usize, usize), Error>
// content/deferred/footprint.rs
pub(crate) fn drawn_sizes( scene: &Scene, view: &View, opaque: &dyn Fn(usize) -> bool, ) -> Vec<(f64, f64)>
// content/deferred/stencils.rs
pub(super) enum Key { Object(u32, u16), Inline(String, Vec<u8>), }
pub(super) fn key(pending: &PendingImage) -> Option<Key>
pub(super) fn vectorize(doc: &Document, scene: &mut Scene, budgeted: bool) -> Result<(), Error>
pub(super) fn masks( doc: &Document, scene: &mut Scene, group: &Group, shrink: Option<Shrink>, ) -> Result<(), Error>
```

### parallel-chunks (2143 prod, 387 test)
Files: content/parallel/mod.rs (1275), merge.rs (459), sync.rs (191), index.rs (218).
Depends on: interp-core, lexing, builder-resources, pdf-state, scene-model, pool, optional content, inline.
Constants: DEFAULT_THRESHOLD 2 MiB, CHUNK 6 MiB, PREDICT 64 KiB, worker stack 64 MiB.
Flow: predict ctm/fill space/stroke space by interpreting the first 64 KiB; cut (total <= 16 MiB:
`StructuralIndex` of top-level operator ends; else `ChunkIndex`+`sync_point` with 2 KiB lookahead, 4 KiB
back, 8 attempts, avoiding BT..ET); chunk step is infinite if `inline::may_contain` (BI) and `total` if optional
content is declared; run every chunk speculatively on its own Builder; accept in order
(`Session::accept_spec`: predicted ctm bits, default fields the chunk used, pending clip, path fixups,
inherited paint must be Rgb), patch matrices/paints/strokes/states/clips, `path_override` continues an open
path across the seam; otherwise `redo_chunk` runs serially with the real state, ids of earlier chunks tagged
with `EXTERNAL_FLAG = 1<<31` and remapped; consecutive rejects merge; `range_end_ok` else extend to the end.
`merge_outputs` concatenates tables in chunk order (matrices skip 1, child nodes skip root), remaps in
parallel; `IncrementalMerge` does it one chunk at a time with 1.5x growth. Then root group = page.group and
`validate()`.
Invariants: ids < 2^31; MeshBudget and font/pattern vectors accumulate across accepted chunks (font ids offset
by fonts.len(), clip ids by counts.clip).
Concurrency: run_tasks (AtomicUsize index, Mutex results, scoped threads); merge uses `chunks_mut` threads;
`parallel_concat` moves Vec parts. All map onto `std.tasks.par_map` returning owned values.
Tests: content/parallel/tests.rs (12 tests; real-page test reads `TESEO_ARENA_OUT` or .arena/out, skips if
absent: set it to /tmp/teseo-blood/arena/pdf-arena/out), inline tests in index.rs.
Signatures:
```rust
// content/parallel/mod.rs
pub(crate) const DEFAULT_THRESHOLD: usize = 2 * 1024 * 1024
pub(crate) const DEFAULT_CHUNK_BYTES: usize = 6 * 1024 * 1024
pub struct ParallelStats { pub chunks: usize, pub accepted_first: usize, pub redone: usize, }
pub struct ParallelOptions { pub chunk_bytes: usize, pub threads: usize, }
pub(crate) fn options_for_total(total: usize) -> Option<ParallelOptions>
pub(crate) struct TableCounts { pub node: usize, pub path: usize, pub state: usize, pub clip: usize, pub shading: usize, pub image: usize, pub stroke: usize, pub matrix: usize, pub paint: usize, pub tiling: usize, pub run: usize, pub glyph: usize, }
[TableCounts] pub fn initial() -> Self
pub(crate) type TableBases = TableCounts
pub(crate) enum ChunkKind { Spec, Redo, }
pub(crate) struct OutputChunk { pub kind: ChunkKind, pub scene: Scene, pub ops: Vec<Op>, pub path_override: Option<(PathId, PathData)>, pub bases: TableBases, }
pub(crate) fn build_scene_streaming( doc: &Document, page: &PageInfo, raws: &[&[u8]], ) -> Result<Option<Scene>, Error>
pub(crate) fn build_scene_parallel( doc: &Document, page: &PageInfo, chunks: Vec<Vec<u8>>, options: ParallelOptions, ) -> Result<Scene, Error>
pub(crate) fn build_scene_parallel_stats( doc: &Document, page: &PageInfo, chunks: Vec<Vec<u8>>, options: ParallelOptions, ) -> Result<(Scene, ParallelStats), Error>
// content/parallel/merge.rs
pub(crate) fn merge_outputs( outputs: Vec<OutputChunk>, counts: TableCounts, group: Option<Group>, threads: usize, ) -> Scene
pub(crate) struct IncrementalMerge { scene: crate::scene::Scene, }
[IncrementalMerge] pub(crate) fn new() -> Self
[IncrementalMerge] pub(crate) fn append(&mut self, mut chunk: OutputChunk) -> crate::scene::Scene
[IncrementalMerge] pub(crate) fn finish(mut self, group: Option<crate::scene::Group>) -> crate::scene::Scene
// content/parallel/sync.rs
pub(crate) struct ChunkIndex<'a> { pub chunks: &'a [Vec<u8>], starts: Vec<u64>, pub total: u64, }
[ChunkIndex<'a>] pub fn new(chunks: &'a [Vec<u8>]) -> Self
[ChunkIndex<'a>] pub fn byte_at(&self, offset: u64) -> Option<u8>
pub(crate) fn sync_point(index: &ChunkIndex<'_>, approx: u64) -> Option<u64>
// content/parallel/index.rs
pub(crate) struct OperatorSpan { pub start: u64, pub end: u64, }
pub(crate) struct StructuralIndex { pub operators: Vec<OperatorSpan>, pub total: u64, }
[StructuralIndex] pub fn new(chunks: &[Vec<u8>]) -> Self
[StructuralIndex] pub fn cut_points(&self, step: u64) -> Vec<u64>
[StructuralIndex] pub fn ranges(&self, step: u64) -> Vec<(u64, u64)>
```

### parallel-streaming (1441 prod, 256 test)
Files: content/parallel/stream.rs (757), cut.rs (264), render.rs (420).
Depends on: parallel-chunks, interp-core, flate (Decoder, WindowDecoder, inflate_parallel, inflate_ordered),
pool, handoff + pauses (Signal), sys spin/park, source.
One producer inflates and cuts blocks, N = threads.clamp(1,12) interpreters run them speculatively, the
consumer accepts in order. When the queue is full the producer interprets a block itself (`help`).
SCENE_LIMITS {target 2 MiB, queue 8 MiB, ahead 12, checked cuts}; render STREAM_LIMITS {512 KiB, 3 MiB, 8}.
`build_scene_streaming` returns Ok(None) on any NotReady (caller falls back). Raw streams >= 16 MiB with >= 4
threads use ordered parallel inflate. `'\n'` is pushed between streams when the cutter says it closes and at
the end.
cut.rs: `find_likely_operator` (heuristic: safe operator list, look back 256, patience 4 KiB) or the exact
`Cutter` (tracks ( ) % < > and BI -> Uncuttable). `next_special` scans 32-byte lanes (autovectorized only).
render.rs: `stream_accepted{,_lazy,_serial,_lazy_serial}(doc,page,raws,interpreters,pool,on_chunk)` hands
each accepted chunk plus the still-open path (`OpenPath`) to render::fast; serial variants produce the same
blocks. `ScenePool = Arc<Mutex<Vec<Scene>>>` (cap 4) recycles buffers. Phase timers are diagnostics.
Blood shape: `help`/`work` are `&dyn Fn` closures capturing the pipeline; AbortOnPanic disappears; the
spin/park primitives have no direct equivalent (std.sync + channels); CPU behaviour matters to the arena score,
output does not depend on it, so a simple bounded channel is correct.
Tests: inline tests in stream.rs (pipeline shutdown, panics) and cut.rs (blocks lex like whole content).
Signatures:
```rust
// content/parallel/stream.rs
pub(super) struct PipelineLimits { pub(super) target_block: usize, pub(super) max_queue_bytes: usize, pub(super) max_ahead: usize, pub(super) checked_cuts: bool, }
pub(super) struct Pipeline<R = SpecTry> { state: Mutex<QueueState<R>>, work: Signal, space: Signal, results: Signal, limits: PipelineLimits, spare: Mutex<Vec<Vec<u8>>>, }
[Pipeline<R>] pub(super) fn new(limits: PipelineLimits) -> Self
[Pipeline<R>] pub(super) fn recycle(&self, block: Vec<u8>)
[Pipeline<R>] pub(super) fn abort_on_panic(&self) -> AbortOnPanic<'_, R>
[Pipeline<R>] pub(super) fn finish(&self)
[Pipeline<R>] pub(super) fn fail(&self)
[Pipeline<R>] pub(super) fn aborted(&self) -> bool
[Pipeline<R>] pub(super) fn pop_block(&self) -> Option<(usize, Vec<u8>)>
[Pipeline<R>] pub(super) fn serve(&self, work: &dyn Fn(usize, Vec<u8>))
[Pipeline<R>] pub(super) fn mark_consumed(&self, next: usize)
[Pipeline<R>] pub(super) fn put_result(&self, index: usize, result: R)
pub(super) struct AbortOnPanic<'a, R>(&'a Pipeline<R>);
pub(super) enum Wait<R = SpecTry> { Result(R), Done, Abort, }
pub(super) fn take_next<R>(pipeline: &Pipeline<R>, expected: usize) -> Wait<R>
pub(super) trait BlockSink { fn push(&mut self, block: Vec<u8>) -> bool; fn spare(&mut self) -> Vec<u8> { Vec::new() } }
pub(super) struct SinkFn<F> { consume: F, spare: Vec<u8>, }
[Option<Vec<u8>>> SinkFn<F>] pub(super) fn new(consume: F) -> Self
pub(super) struct Feeder<'a, R> { pipeline: &'a Pipeline<R>, help: &'a dyn Fn(usize, Vec<u8>), }
pub(super) fn inflate_blocks( source: &Source, raws: &[&[u8]], target: usize, checked: bool, sink: impl BlockSink, ) -> bool
pub(super) fn produce_blocks<R>( source: &Source, raws: &[&[u8]], pipeline: &Pipeline<R>, help: &dyn Fn(usize, Vec<u8>), )
pub(super) fn inflate_raws(raws: &[&[u8]]) -> Option<Vec<u8>>
pub(super) fn produce_blocks_slice( data: &[u8], pipeline: &Pipeline, help: &dyn Fn(usize, Vec<u8>), )
pub(super) fn slice_blocks(data: &[u8], mut sink: impl BlockSink) -> bool
pub(super) fn decode_prefix(raws: &[&[u8]]) -> Option<Vec<u8>>
pub(crate) fn build_scene_streaming( doc: &Document, page: &PageInfo, raws: &[&[u8]], ) -> Result<Option<Scene>, Error>
pub(super) fn run_stream_block( doc: &Document, page: &PageInfo, block: Vec<u8>, predicted: &Predicted, mut scene: Scene, ) -> (SpecTry, Vec<u8>)
// content/parallel/cut.rs
pub(super) fn find_likely_operator(bytes: &[u8], start: usize) -> Option<usize>
pub(super) struct Cutter { plain: usize, }
pub(super) struct Uncuttable;
[Cutter] pub(super) fn cut(&mut self, bytes: &[u8], target: usize) -> Result<Option<usize>, Uncuttable>
[Cutter] pub(super) fn closes(&self, bytes: &[u8]) -> bool
// content/parallel/render.rs
pub struct StreamPhases { pub total: Duration, pub inflate: Duration, pub interpret: Duration, pub prepare: Duration, pub draw: Duration, pub finish: Duration, pub redo: Duration, pub blocks: u64, pub redone: u64, }
pub(crate) enum Phase { Total, Inflate, Interpret, Prepare, Draw, Finish, Redo, }
pub(crate) fn reset_phases()
pub(crate) fn add_phase(phase: Phase, start: Instant)
pub(crate) fn count_block()
pub(crate) fn count_redo()
pub fn last_stream_phases() -> StreamPhases
pub(crate) const STREAM_BLOCK: usize = 512 << 10; /// Límites para dibujar en flujo: bloques medianos y cola acotada, para que /// la memoria viva no dependa del tamaño del contenido. Con menos cola, un /// hilo retrasado por otros procesos frena toda la tuber ...
pub(crate) fn prefix_has_clip(raws: &[&[u8]]) -> bool
pub(crate) struct OpenPath<'a> { pub(crate) builder: &'a mut crate::scene::PathBuilder, pub(crate) ctm: crate::geom::Matrix, pub(crate) open: bool, pub(crate) reset: bool, }
pub(crate) fn stream_accepted( doc: &Document, page: &PageInfo, raws: &[&[u8]], interpreters: usize, pool: &ScenePool, on_chunk: impl FnMut(OutputChunk, OpenPath<'_>) -> bool, ) -> bool
pub(crate) fn stream_accepted_lazy( doc: &Document, page: &PageInfo, raws: &[&[u8]], interpreters: usize, pool: &ScenePool, on_chunk: impl FnMut(OutputChunk, OpenPath<'_>) -> bool, ) -> bool
pub(crate) fn stream_accepted_serial( doc: &Document, page: &PageInfo, raws: &[&[u8]], pool: &ScenePool, on_chunk: impl FnMut(OutputChunk, OpenPath<'_>) -> bool, ) -> bool
pub(crate) fn stream_accepted_lazy_serial( doc: &Document, page: &PageInfo, raws: &[&[u8]], pool: &ScenePool, on_chunk: impl FnMut(OutputChunk, OpenPath<'_>) -> bool, ) -> bool
```

### parallel-direct (2298 prod, 177 test)
Files: content/parallel/direct/{exec.rs (943), lex.rs (325), text.rs (344), session.rs (239),
deliver.rs (193), mod.rs (146), res.rs (108)}.
A SECOND interpreter for the common operators (paths, colors, standard and embedded text), used by the
streaming rasterizer. Anything else returns `Fail::Unsupported` and the rest of the page goes to the general
interpreter as `Tail{bytes, state: GraphicsState, font}`. Depends on: parallel-streaming, parallel-chunks,
interp-core (INH_* bits), builder-resources, pdf-state, scene-model, render::fast::font_glyphs (FontStore,
CodeTable - outside this area), digits::swar_digits.
- `stream_direct(source, interpreters, pool, on_chunk) -> (DirectEnd{Completed,Stopped,Unsupported},
  Option<Tail>)`; `stream_direct_serial` gives identical results.
- exec: Guess mode records used/written bits and leaves "holes" (fill/stroke paint, stroke style, path
  matrix) filled by session with the real state; exact mode when redone; `line_run` fast loop; `Cut` allows
  truncating to the last safe operator.
- lex: same number results as content/lexer (mantissa/POW10, > 15 digits str::parse); SWAR digits, wrapping.
- text: must reproduce interp-core and embedded_text math operation by operation.
- deliver: MAX_TAIL 1 MiB, MAX_CARRY 64 KiB; delivery cuts at top-level q/BT.
- res: fonts and resources shared under one Mutex.
Porting advice: last; it is pure speed (render output must equal the general path). Test by diffing renders
of large-content pages with and without it.
Tests: inline tests in direct/lex.rs; render/fast/stream tests (outside area).
Signatures:
```rust
// content/parallel/direct/mod.rs
pub(crate) enum DirectEnd { Completed, Stopped, Unsupported, }
pub(crate) struct DirectSource<'a> { pub(crate) doc: &'a Document, pub(crate) page: &'a PageInfo, pub(crate) raws: &'a [&'a [u8]], pub(crate) fonts: &'a Arc<FontStore>, pub(crate) block: usize, pub(crate) tail_after: usize, }
pub(crate) fn stream_direct( source: DirectSource<'_>, interpreters: usize, pool: &ScenePool, on_chunk: impl FnMut(OutputChunk, OpenPath<'_>) -> bool, ) -> (DirectEnd, Option<Tail>)
pub(crate) fn stream_direct_serial( source: DirectSource<'_>, pool: &ScenePool, on_chunk: impl FnMut(OutputChunk, OpenPath<'_>) -> bool, ) -> (DirectEnd, Option<Tail>)
// content/parallel/direct/exec.rs
pub(super) enum Fail { NotReady, Unsupported, }
pub(super) struct ExactStart { pub(super) state: GraphicsState, pub(super) saved: Vec<GraphicsState>, pub(super) has_path: bool, }
pub(super) enum Opd<'a> { Num(f64), Name(&'a [u8]), Str(&'a [u8], StringKind), Array(u32, u32), Other, }
pub(super) enum Item<'a> { Num(f64), Str(&'a [u8], StringKind), }
pub(super) struct PathCursor { pub(super) builder: PathBuilder, pub(super) has_path: bool, pub(super) ctm: Matrix, current: Option<Point>, subpath_start: Option<Point>, pub(super) prefix: bool, pub(super) local_ctm: Option<Matrix>, pub(super) leading_close: bool, pub(super) prior_pid: Option<PathId>, }
pub(super) struct Holes { pub(super) fill: Option<PaintId>, pub(super) stroke: Option<PaintId>, pub(super) style: Option<StrokeId>, pub(super) matrix: Option<MatrixId>, }
pub(super) struct BlockOut { pub(super) scene: Scene, pub(super) ops: Vec<Op>, pub(super) guess: GraphicsState, pub(super) used: u32, pub(super) used_ctm: bool, pub(super) written: u32, pub(super) ctm_written: bool, pub(super) state: GraphicsState, pub(super) saved: Vec<GraphicsState>, pub(super) holes: Holes, pub(super) path: PathCursor, }
pub(super) struct Exec<'a, 'r, 'd> { pub(super) res: &'r Resources<'d>, pub(super) scene: Scene, pub(super) ops: Vec<Op>, pub(super) state: GraphicsState, saved: Vec<Saved>, exact: bool, pub(super) guess: GraphicsState, pub(super) used: u32, pub(super) used_ctm: bool, pub(super) written: u32, ctm_written: bool, pub(super) path: PathCursor, pub(super) holes: Holes, scene_state: Option<StateId>, last_matrix: Option<(Matrix, MatrixId)>, last_fill: Option<([f32; 3], PaintId)>, last_stroke: Option<([f32; 3], PaintId)>, last_style: Option<StrokeId>, pub(super) operands: Vec<Opd<'a>>, pub(super) arena: Vec<Item<'a>>, pub(super) font: Option<(Vec<u8>, Arc<FontEntry>)>, space: Option<(Vec<u8>, ColorSpace)>, pub(super) run_glyphs: Vec<RunGlyph>, pub(super) glyph_refused: bool, pub(super) decoded: Vec<u8>, }
pub(super) struct Cut { pub(super) offset: usize, pub(super) ops: usize, }
pub(super) fn run_block( res: &Resources<'_>, data: &[u8], scene: Scene, exact: Option<&ExactStart>, safe: &mut Option<Cut>, ) -> Result<BlockOut, Fail>
[BlockOut] pub(super) fn truncate(&mut self, cut: Cut)
[Exec<'a, 'r, 'd>] pub(super) fn read(&mut self, bits: u32)
[Exec<'a, 'r, 'd>] pub(super) fn wrote(&mut self, bits: u32)
[Exec<'a, 'r, 'd>] pub(super) fn read_ctm(&mut self) -> Matrix
[Exec<'a, 'r, 'd>] pub(super) fn num(&self, back: usize) -> Result<f64, Fail>
[Exec<'a, 'r, 'd>] pub(super) fn integer(&self, back: usize) -> Result<i64, Fail>
[Exec<'a, 'r, 'd>] pub(super) fn name(&self, back: usize) -> Result<&'a [u8], Fail>
[Exec<'a, 'r, 'd>] pub(super) fn matrix6(&self) -> Result<Matrix, Fail>
[Exec<'a, 'r, 'd>] pub(super) fn scene_state(&mut self) -> StateId
[Exec<'a, 'r, 'd>] pub(super) fn intern_matrix(&mut self, m: Matrix) -> MatrixId
[Exec<'a, 'r, 'd>] pub(super) fn fill_paint(&mut self) -> Result<PaintId, Fail>
pub(super) const SHOW_BITS: u32 = INH_CHAR_SPACING | INH_WORD_SPACING | INH_HORIZONTAL_SCALE | INH_RISE | INH_RENDER_MODE | INH_TEXT_MATRIX | INH_FONT | INH_FONT_SIZE
pub(super) const NEXT_LINE_BITS: u32 = INH_LEADING | INH_TEXT_LINE_MATRIX
// content/parallel/direct/lex.rs
pub(super) enum Tok<'a> { Num(f64), Name(&'a [u8]), Str(&'a [u8], StringKind), ArrayStart, ArrayEnd, Word(&'a [u8]), End, }
pub(super) struct Unreadable;
pub(super) struct Scanner<'a> { data: &'a [u8], pos: usize, pub(super) open_comment: bool, }
[Scanner<'a>] pub(super) fn new(data: &'a [u8]) -> Self
[Scanner<'a>] pub(super) fn next_number(&mut self) -> Option<f64>
[Scanner<'a>] pub(super) fn next_segment(&mut self, args: &mut [f64; 6]) -> Option<u8>
[Scanner<'a>] pub(super) fn next(&mut self) -> Result<Tok<'a>, Unreadable>
// content/parallel/direct/text.rs
[Exec<'a, '_, '_>] pub(super) fn text_operator(&mut self, word: &[u8]) -> Result<(), Fail>
// content/parallel/direct/session.rs
pub(super) struct Session { pub(super) state: GraphicsState, saved: Vec<GraphicsState>, pub(super) path: PathBuilder, pub(super) path_ctm: Matrix, pub(super) has_path: bool, }
[Session] pub(super) fn new() -> Self
[Session] pub(super) fn exact_start(&self) -> ExactStart
[Session] pub(super) fn matches(&self, out: &BlockOut) -> bool
[Session] pub(super) fn accept( &mut self, mut out: BlockOut, exact: bool, ) -> Result<(OutputChunk, bool), Fail>
// content/parallel/direct/deliver.rs
pub(crate) struct Tail { pub(crate) bytes: Vec<u8>, pub(crate) state: GraphicsState, pub(crate) font: Option<Vec<u8>>, }
pub(super) struct Delivery<'a, 'd, F> { res: &'a Resources<'d>, pool: &'a ScenePool, on_chunk: F, session: Session, carry: Vec<u8>, tail: Option<Vec<u8>>, delivered: usize, tail_after: usize, }
[bool> Delivery<'a, 'd, F>] pub(super) fn new( res: &'a Resources<'d>, pool: &'a ScenePool, tail_after: usize, on_chunk: F, ) -> Self
[bool> Delivery<'a, 'd, F>] pub(super) fn block( &mut self, block: &[u8], guessed: Option<Result<BlockOut, Fail>>, ) -> DirectEnd
[bool> Delivery<'a, 'd, F>] pub(super) fn finish(mut self) -> (DirectEnd, Option<Tail>)
// content/parallel/direct/res.rs
pub(super) struct FontEntry { pub(super) id: FontDefId, pub(super) widths: Option<WidthsTable>, pub(super) standard_encoding: bool, pub(super) codes: Option<CodeTable>, }
pub(super) struct Resources<'d> { tables: Mutex<Tables<'d>>, glyphs: Arc<FontStore>, }
[Resources<'d>] pub(super) fn new(doc: &'d Document, page: &PageInfo, glyphs: Arc<FontStore>) -> Self
[Resources<'d>] pub(super) fn font(&self, name: &[u8]) -> Result<Arc<FontEntry>, Fail>
[Resources<'d>] pub(super) fn font_by_id(&self, id: FontDefId) -> Result<Arc<FontEntry>, Fail>
[Resources<'d>] pub(super) fn inked(&self, glyph: GlyphId) -> Result<bool, Fail>
[Resources<'d>] pub(super) fn font_name(&self, id: FontDefId) -> Option<Vec<u8>>
[Resources<'d>] pub(super) fn color_space(&self, raw: &[u8]) -> Result<ColorSpace, Fail>
```

### font-outlines (1204 prod, 191 test)
Files: font.rs (793: its own TrueType reader for the bundled font), fonts/truetype.rs (299),
fonts/bytes.rs (41), fonts/synthetic.rs (71).
Depends on: scene-model (PathBuilder, PathData, GlyphId), geom, assets; truetype post names use
encoding::BaseEncoding (fonts-unembedded).
- `font::glyph_for_code(u8)`, `code_to_glyph_table()`, `advance(GlyphId) -> milli-em` =
  `(width*1000/upem).round()`, `outline(GlyphId)`; `static OnceLock<Font<'static>>` borrows the embedded bytes.
- `outline_from_glyf(glyph_data_fn, gid, scale=1.0/upem, max_points)`: depth 16, points 65536, components 256;
  quadratic -> cubic `from + 2.0/3.0*(control - from)` (this exact order), implied on-curve midpoints `*0.5`,
  compound transform `x = xx*px + yx*py + dx`. Shared by font.rs and truetype.rs.
- truetype: sfnt/ttc, cmap formats 0,4,6,12 (max 32 subtables, 1<<18 entries; (3,10)>(3,1)>(0,x)), post v2,
  hmtx; tables clamped to file; unordered loca tolerated; all reads checked (bytes.rs -> Error::Invalid).
  `advance(gid) = w / units_per_em` (last entry repeats).
- synthetic: embolden moves every point by (0.027, 0.012) along miter normals (MIN_MITER 0.5, hypot);
  place: `x = x*scale + shift + slant*y`, slant 0.2126.
Tests: inline tests in font.rs; fonts/tests.rs builds TrueType files in memory. Proof: dump every glyph
outline of both bundled fonts as f64 bits and compare.
Signatures:
```rust
// font.rs
pub fn glyph_for_code(code: u8) -> GlyphId
pub fn code_to_glyph_table() -> &'static [u32; 256]
pub fn advance(glyph: GlyphId) -> f64
pub fn outline(glyph: GlyphId) -> Result<PathData, Error>
pub(crate) fn outline_from_glyf<'a>( glyphs: Glyphs<'_, 'a>, gid: usize, scale: f64, mut budget: usize, ) -> Result<PathData, Error>
// fonts/truetype.rs
pub struct Sfnt<'a> { data: &'a [u8], tables: HashMap<[u8; 4], (usize, usize)>, }
[Sfnt<'a>] pub fn parse(data: &'a [u8]) -> Result<Self, Error>
[Sfnt<'a>] pub fn table(&self, tag: &[u8; 4]) -> Option<&'a [u8]>
pub struct Cmaps { pub unicode: Option<Cmap>, pub symbol: Option<Cmap>, pub mac: Option<Cmap>, }
[Cmaps] pub fn parse(table: &[u8]) -> Self
pub struct TrueTypeFont { data: Vec<u8>, glyf: (usize, usize), loca: (usize, usize), long_loca: bool, units_per_em: f64, pub num_glyphs: usize, pub cmaps: Cmaps, pub post_names: HashMap<Vec<u8>, u16>, advances: Vec<u16>, }
[TrueTypeFont] pub fn parse(data: Vec<u8>) -> Result<Self, Error>
[TrueTypeFont] pub fn advance(&self, gid: usize) -> f64
[TrueTypeFont] pub fn outline(&self, gid: usize) -> Result<PathData, Error>
// fonts/bytes.rs
pub const MAX_GLYPH_POINTS: usize = 65_536
pub fn invalid(what: &str) -> Error
pub fn u8_at(data: &[u8], pos: usize) -> Result<u8, Error>
pub fn slice(data: &[u8], pos: usize, len: usize) -> Result<&[u8], Error>
pub fn be(data: &[u8], pos: usize, len: usize) -> Result<usize, Error>
pub fn u16_at(data: &[u8], pos: usize) -> Result<u16, Error>
pub fn i16_at(data: &[u8], pos: usize) -> Result<i16, Error>
pub fn u32_at(data: &[u8], pos: usize) -> Result<usize, Error>
// fonts/synthetic.rs
pub fn embolden(path: &mut PathData)
pub fn place(path: &mut PathData, scale: f64, shift: f64, italic: bool)
```

### font-charstrings (1596 prod, 0 own test lines)
Files: fonts/cff.rs (438), type2.rs (469), type1.rs (287), type1_cs.rs (303), pen.rs (99).
Depends on: font-outlines (bytes.rs), fonts-unembedded (standard strings/encoding), scene-model, geom.
- CFF: INDEX ranges checked; DICT reals via BCD text then `str::parse` (0.0 on failure); CID: FDArray/FDSelect,
  matrix = fd.then(top); default matrix 0.001; Expert charset/encoding Unsupported.
- Type 2: stack 513, subr depth 10, 1<<19 steps, width taken by the first stack-clearing op, subr bias
  107/1131/32768, flex = two cubics, seac via endchar with 4 args (one level), arithmetic operators, `random`
  LCG `r*1664525+1` wrapping u32. Stems only counted to skip hintmask bytes.
- Type 1: PFB headers, eexec (binary or hex), decrypt r: u16 `(c + r)*52845 + 22719` wrapping, lenIV (-1 =
  plain), OtherSubrs 0/1/2 flex, stack 64.
- Pen maps every point through the font matrix at emission (`matrix.apply`); current point kept in glyph units.
Tests: fonts/tests.rs (counted under pdf-fonts) covers these; proof: for every embedded Type1/CFF font in the
corpora, dump all glyph outlines and widths as bits. This is a pure function of the font bytes: ideal for
differential fuzzing.
Signatures:
```rust
// fonts/cff.rs
pub struct Index { items: Vec<Range<usize>>, }
[Index] pub(crate) fn len(&self) -> usize
pub struct CffFont { data: Vec<u8>, strings: Index, pub global_subrs: Index, charstrings: Index, charset: Vec<u16>, encoding: Option<Box<[u16; 256]>>, privates: Vec<Private>, matrices: Vec<Matrix>, fd_select: Vec<u8>, cid_to_gid: Option<HashMap<u16, u16>>, name_to_gid: HashMap<Vec<u8>, u16>, }
[CffFont] pub fn parse(data: Vec<u8>) -> Result<Self, Error>
[CffFont] pub fn glyph_count(&self) -> usize
[CffFont] pub fn charstring(&self, gid: usize) -> Result<&[u8], Error>
[CffFont] pub fn subr<'a>(&'a self, subrs: &Index, index: usize) -> Result<&'a [u8], Error>
[CffFont] pub fn local_subrs(&self, gid: usize) -> Option<&Index>
[CffFont] pub fn font_matrix(&self, gid: usize) -> Matrix
[CffFont] pub fn width(&self, gid: usize, explicit: Option<f64>) -> f64
[CffFont] pub fn gid_for_name(&self, name: &[u8]) -> Option<usize>
[CffFont] pub fn gid_for_standard_code(&self, code: f64) -> Option<usize>
[CffFont] pub fn gid_for_code(&self, code: u8) -> Option<usize>
[CffFont] pub fn is_cid(&self) -> bool
[CffFont] pub fn gid_for_cid(&self, cid: u32) -> Option<usize>
// fonts/type2.rs
pub struct Glyph { pub path: PathData, pub width: Option<f64>, }
pub fn run(font: &CffFont, gid: usize, matrix: Matrix) -> Result<Glyph, Error>
// fonts/type1.rs
pub struct Type1Font { pub matrix: Matrix, pub subrs: Vec<Vec<u8>>, glyphs: Vec<Vec<u8>>, name_to_gid: HashMap<Vec<u8>, usize>, encoding: Vec<Option<Vec<u8>>>, }
[Type1Font] pub fn parse(data: Vec<u8>) -> Result<Self, Error>
[Type1Font] pub fn charstring(&self, gid: usize) -> Result<&[u8], Error>
[Type1Font] pub fn gid_for_name(&self, name: &[u8]) -> Option<usize>
[Type1Font] pub fn name_for_code(&self, code: u8) -> Option<&[u8]>
// fonts/type1_cs.rs
pub struct Glyph { pub path: PathData, pub width: f64, }
pub fn run(font: &Type1Font, gid: usize, matrix: Matrix) -> Result<Glyph, Error>
// fonts/pen.rs
pub struct Pen { matrix: Matrix, pub x: f64, pub y: f64, builder: PathBuilder, open: bool, }
[Pen] pub fn new(matrix: Matrix) -> Self
[Pen] pub fn move_to(&mut self, x: f64, y: f64)
[Pen] pub fn move_by(&mut self, dx: f64, dy: f64)
[Pen] pub fn close(&mut self)
[Pen] pub fn begin(&mut self) -> Result<(), Error>
[Pen] pub fn line_by(&mut self, dx: f64, dy: f64) -> Result<(), Error>
[Pen] pub fn curve_by(&mut self, d: [f64; 6]) -> Result<(), Error>
[Pen] pub fn curve_to(&mut self, p: [f64; 6]) -> Result<(), Error>
[Pen] pub fn append(&mut self, path: &PathData)
[Pen] pub fn finish(mut self) -> PathData
```

### pdf-fonts (1815 prod, 1164 test)
Files: fonts/mod.rs (338), load.rs (534), cmap.rs (305), predefined.rs (284), fallback.rs (194),
system.rs (160).
Depends on: builder-resources (resources helpers, FormResources), font-outlines, font-charstrings,
fonts-unembedded, text-extraction (tounicode::ToUnicode), flate (predefined tables), document.
Consumers: resources::parse_font, embedded_text, parallel/direct, text/font, render/fast/font_glyphs.
- `load(doc, dict, subtype) -> Option<Arc<PdfFont>>` (None = no usable program, caller substitutes).
  `parse_program(Vec<u8>)` by magic bytes. MAX_PROGRAM_BYTES 64 MiB, MAX_CID_METRICS 1<<17.
- Simple fonts: 256-entry `(Option<gid>, width_em)` table; glyph selection order per ISO 9.6.6.4 (`Selector`);
  gid 0 only painted for Type1, or TrueType when code is not a space.
- Composite: `CMap::next(bytes) -> (code, len, cid)`; widths by `CidMetrics::get` (stable sort + last
  predecessor); CIDToGIDMap big-endian pairs; `characters` chooses by Unicode instead of CID; DW default
  1000, DW2 default (0.88, -1.0).
- `PdfFont{kind, name, cache: Mutex<(HashMap<u32, Arc<PathData>>, points)>}`; `outline(gid)`: `Error::Invalid`
  -> empty path, non-finite coordinates -> error, > 1<<23 cached points -> error. PdfFont is shared across
  threads (renderer glyph stores), so the cache needs a lock or per-thread copies.
- Fallback: `Mutex<(Vec<(String,f64)>, HashMap<(String,u64 width bits), gid>)>`, max 1<<16; draws
  `word(text,width)` from the bundled or a system font; squeeze clamp (0.3, 1.2).
- system.rs: searches /System/Library/Fonts, /usr/share/fonts, ... (sorted folders, depth 3, 8192 entries,
  128 MiB file cap), 9 wide fonts in fixed order; negative cache in a global Mutex<BTreeSet>.
- predefined.rs: no Adobe CMap files; code lengths by charset shape, Unicode from 4 packed tables inflated
  lazily, CID computed only for Japan1.
Tests: fonts/tests.rs (22 tests, builds fonts in memory; it is also reused by render tests), inline tests in
predefined.rs.
Signatures:
```rust
// fonts/mod.rs
pub enum Program { TrueType(truetype::TrueTypeFont), Cff(cff::CffFont, truetype::Cmaps), Type1(type1::Type1Font), Substitute(standard::Substitute), Fallback(fallback::Fallback), }
[Program] pub fn outline(&self, gid: usize) -> Result<PathData, Error>
[Program] pub fn advance(&self, gid: usize) -> Result<f64, Error>
pub struct Vertical { pub advance: f64, pub origin: (f64, f64), }
pub struct CidMetrics<T>(pub Vec<(u32, u32, T)>);
[CidMetrics<T>] pub fn get(&self, cid: u32) -> Option<T>
pub struct Composite { pub cmap: cmap::CMap, pub cid_to_gid: Option<Vec<u8>>, pub default_width: f64, pub widths: CidMetrics<f64>, pub default_vertical: (f64, f64), pub vertical: CidMetrics<Vertical>, pub characters: Option<Box<fallback::Characters>>, }
pub enum Mapping { Simple(Box<[(Option<u32>, f64); 256]>), Composite(Box<Composite>), }
pub struct OutlineFont { pub program: Program, pub mapping: Mapping, }
pub struct Type3Font { pub matrix: Matrix, pub glyphs: Box<[(Option<ObjRef>, f64); 256]>, pub resources: FormResources, }
pub enum Kind { Outline(Box<OutlineFont>), Type3(Type3Font), }
pub struct Shown { pub len: usize, pub word_space: bool, pub glyph: Option<u32>, pub width: f64, pub vertical: Option<Vertical>, }
pub struct PdfFont { pub kind: Kind, pub name: Arc<[u8]>, cache: Mutex<(HashMap<u32, Arc<PathData>>, usize)>, }
[PdfFont] pub fn new(kind: Kind) -> Self
[PdfFont] pub fn named(mut self, dict: &Dict) -> Self
[PdfFont] pub fn is_vertical(&self) -> bool
[PdfFont] pub fn show(&self, bytes: &[u8]) -> Shown
[PdfFont] pub fn lost(&self, glyph: Option<u32>) -> bool
[PdfFont] pub fn outline(&self, gid: u32) -> Result<Option<Arc<PathData>>, Error>
// fonts/load.rs
pub fn load(doc: &Document, dict: &Dict, subtype: &[u8]) -> Result<Option<Arc<PdfFont>>, Error>
pub fn parse_program(data: Vec<u8>) -> Result<Program, Error>
pub type Difference = (u8, Arc<[u8]>)
pub struct Encoding { pub present: bool, pub base: Option<BaseEncoding>, pub differences: Vec<Difference>, }
[Encoding] pub fn name(&self, code: u8) -> Option<&[u8]>
pub(super) fn load_encoding(doc: &Document, dict: &Dict) -> Result<Encoding, Error>
pub(super) fn load_widths(doc: &Document, dict: &Dict) -> Result<Option<(i64, Vec<f64>)>, Error>
pub(super) fn width_of(widths: &(i64, Vec<f64>), code: u8) -> Option<f64>
// fonts/cmap.rs
pub struct CMap { spaces: Vec<CodeSpace>, ranges: Vec<CidRange>, singles: HashMap<(usize, u32), u32>, identity: bool, predefined: Option<Predefined>, pub vertical: bool, }
[CMap] pub fn identity(vertical: bool) -> Self
[CMap] pub fn parse(data: &[u8]) -> Result<Self, Error>
[CMap] pub fn predefined(name: &[u8]) -> Option<Self>
[CMap] pub fn is_predefined(&self) -> bool
[CMap] pub fn has_japan1_cids(&self) -> bool
[CMap] pub fn predefined_unicode(&self, code: &[u8]) -> Option<u32>
[CMap] pub fn next(&self, bytes: &[u8]) -> (u32, usize, u32)
// fonts/predefined.rs
pub fn japan1_unicode(cid: u32) -> Option<u32>
pub struct Predefined { charset: Charset, ascii: u32, jis_latin: bool, }
[Predefined] pub fn by_name(name: &[u8]) -> Option<(Self, bool)>
[Predefined] pub fn is_japanese(self) -> bool
[Predefined] pub fn len(&self, bytes: &[u8]) -> usize
[Predefined] pub fn unicode(&self, code: &[u8]) -> Option<u32>
[Predefined] pub fn cid(&self, code: &[u8]) -> Option<u32>
// fonts/fallback.rs
pub const SQUEEZE: (f64, f64) = (0.3, 1.2)
pub fn character(unicode: u32, width: Option<f64>, bold: bool, italic: bool) -> PathData
pub fn fit(glyph: (PathData, f64), width: Option<f64>, bold: bool, italic: bool) -> PathData
pub struct Characters { pub to_unicode: Option<ToUnicode>, pub identity: bool, pub japan1: bool, pub by_cid: bool, }
[Characters] pub fn known(&self) -> bool
[Characters] pub fn text(&self, code: u32, cid: u32, predefined: Option<u32>) -> Option<String>
[Characters] pub fn embedded(&self, code: u32, predefined: Option<u32>) -> Option<u32>
pub fn word(text: &str, width: f64, bold: bool, italic: bool) -> PathData
pub struct Fallback { glyphs: Mutex<Seen>, bold: bool, italic: bool, }
[Fallback] pub fn new(bold: bool, italic: bool) -> Self
[Fallback] pub fn glyph(&self, text: String, width: f64) -> Option<u32>
[Fallback] pub fn is_visible(&self, gid: usize) -> bool
[Fallback] pub fn advance(&self, gid: usize) -> f64
[Fallback] pub fn outline(&self, gid: usize) -> Result<PathData, Error>
// fonts/system.rs
pub enum Pictures { Wingdings, Wingdings2, Wingdings3, Webdings, }
pub fn glyph(unicode: u32) -> Option<(PathData, f64)>
pub fn picture(font: Pictures, code: u8) -> Option<(PathData, f64)>
```

### fonts-unembedded (1597 prod, 332 test)
Files: fonts/encoding.rs (217), metrics.rs (638, pure tables), standard.rs (511), dingbats.rs (231).
Depends on: font-outlines (TrueTypeFont, synthetic), pdf-fonts (PdfFont, load_encoding, fallback, system),
document.
- encoding: Standard/WinAnsi/MacRoman name tables, standard_string(SID), name_to_unicode (`uniXXXX`, `uXXXXX`;
  note Rust `from_str_radix` also accepts a leading `+`).
- standard::load: classifies the missing font by name and flags (Courier 0.6, serif -> TeseoSerif subset,
  else LiberationSans; Symbol, Dingbats, Wingdings, Webdings); widths from /Widths, else AFM metrics, else the
  bundled font; glyph scale `clamp(width/natural, 0.3, 1.2)`; `MAX_SUBSTITUTES` 4096 live per document,
  counted by `Slot` with Drop (in Blood: a counter never decremented changes behaviour after 4096 loads, also
  across pages: decide explicitly).
- `character(u32)` is used by fallback.
- dingbats: own polygons (per-mille) + a circle with KAPPA 0.5523.
Tests: content/standard_font_tests.rs, inline tests in standard.rs/encoding.rs. Tables can be generated from
the Rust source mechanically; verify with a full dump per (font name, flags, code).
Signatures:
```rust
// fonts/encoding.rs
pub fn standard_string(sid: usize) -> Option<&'static str>
pub fn name_to_unicode(name: &str) -> Option<u32>
pub fn standard_encoding(code: u8) -> Option<&'static str>
pub enum BaseEncoding { Standard, WinAnsi, MacRoman, }
[BaseEncoding] pub fn from_name(name: &[u8]) -> Option<Self>
[BaseEncoding] pub fn glyph_name(self, code: u8) -> Option<&'static str>
pub fn mac_roman_code(name: &str) -> Option<u8>
// fonts/metrics.rs
pub const NAMES: [&str; 315] = [ "A", "AE", "Aacute", "Abreve", "Acircumflex", "Adieresis", "Agrave", "Amacron", "Aogonek", "Aring", "Atilde", "B", "C", "Cacute", "Ccaron", "Ccedilla", "D", "Dcaron", "Dcroat", "Delta", "E", "Eacute", "Ecaron", "Ecircumflex", " ...
pub const TIMES_ROMAN: [u16; 315] = [ 722, 889, 722, 722, 722, 722, 722, 722, 722, 722, 722, 667, 667, 667, 667, 667, 722, 722, 722, 612, 611, 611, 611, 611, 611, 611, 611, 611, 611, 722, 500, 556, 722, 722, 722, 722, 333, 333, 333, 333, 333, 333, 333, 333, 38 ...
pub const TIMES_BOLD: [u16; 315] = [ 722, 1000, 722, 722, 722, 722, 722, 722, 722, 722, 722, 667, 722, 722, 722, 722, 722, 722, 722, 612, 667, 667, 667, 667, 667, 667, 667, 667, 667, 722, 500, 611, 778, 778, 778, 778, 389, 389, 389, 389, 389, 389, 389, 389, 50 ...
pub const TIMES_ITALIC: [u16; 315] = [ 611, 889, 611, 611, 611, 611, 611, 611, 611, 611, 611, 611, 667, 667, 667, 667, 722, 722, 722, 612, 611, 611, 611, 611, 611, 611, 611, 611, 611, 722, 500, 611, 722, 722, 722, 722, 333, 333, 333, 333, 333, 333, 333, 333, 4 ...
pub const TIMES_BOLD_ITALIC: [u16; 315] = [ 667, 944, 667, 667, 667, 667, 667, 667, 667, 667, 667, 667, 667, 667, 667, 667, 722, 722, 722, 612, 667, 667, 667, 667, 667, 667, 667, 667, 667, 722, 500, 667, 722, 722, 722, 778, 389, 389, 389, 389, 389, 389, 389, 3 ...
pub const HELVETICA_BOLD: [u16; 315] = [ 722, 1000, 722, 722, 722, 722, 722, 722, 722, 722, 722, 722, 722, 722, 722, 722, 722, 722, 722, 612, 667, 667, 667, 667, 667, 667, 667, 667, 667, 722, 556, 611, 778, 778, 778, 722, 278, 278, 278, 278, 278, 278, 278, 278 ...
pub const SYMBOL: [(i16, &str, u16); 190] = [ (32, "space", 250), (33, "exclam", 333), (34, "universal", 713), (35, "numbersign", 500), (36, "existential", 549), (37, "percent", 833), (38, "ampersand", 778), (39, "suchthat", 439), (40, "parenleft", 333), (41,  ...
pub const DINGBATS: [(u8, &str, u16); 13] = [ (0x20, "space", 278), (0x33, "a19", 755), (0x34, "a20", 846), (0x35, "a21", 762), (0x36, "a22", 761), (0x37, "a23", 571), (0x38, "a24", 677), (0x48, "a35", 816), (0x6c, "a71", 791), (0x6e, "a73", 761), (0x73, "a76" ...
// fonts/standard.rs
pub const MAX_SUBSTITUTES: usize = 4096
pub fn character(unicode: u32) -> Option<(PathData, f64)>
pub fn standard_glyph(code: u8) -> Option<u32>
pub struct Substitute { font: &'static TrueTypeFont, cells: Box<[Cell; 256]>, bold: bool, italic: bool, pictures: Option<Pictures>, _slot: Slot, }
[Substitute] pub fn advance(&self, code: usize) -> f64
[Substitute] pub fn is_missing(&self, code: usize) -> bool
[Substitute] pub fn outline(&self, code: usize) -> Result<PathData, Error>
pub fn load(doc: &Document, dict: &Dict) -> Result<Arc<PdfFont>, Error>
// fonts/dingbats.rs
pub(super) fn index(name: Option<&str>, code: u8) -> Option<usize>
pub(super) fn find(name: Option<&str>, code: u8) -> Option<(u8, &'static str, u16)>
pub(super) fn advance(row: usize) -> f64
pub(super) fn outline(row: usize) -> PathData
pub fn unicode(code: u8) -> Option<u32>
pub const WIDTHS: [u16; 256] = [ 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 278, 974, 961, 974, 980, 719, 789, 790, 791, 690, 960, 939, 549, 855, 911, 933, 911, 945, 974, 755, 846, 762, 761, 571, 677, 763, 7 ...
```

### text-extraction (1648 prod, 450 test)
Files: text/mod.rs (183), font.rs (401), walk.rs (567), search.rs (102), tounicode.rs (206), unicode.rs (189).
Independent of the Scene: its own walk over the content using `syntax::Lexer` (NOT content/lexer). Consumers:
visor/src/search.rs (`page_text`, `search`). ToUnicode is also used by pdf-fonts: port `tounicode.rs` early.
Depends on: document, syntax, pages, view (View::new, page_size_pt), geom, resources helpers, pdf-fonts,
fonts-unembedded, font-outlines (advance).
- walk: only q Q cm BT Tc Tw Tz TL Ts Tf Td TD T* Tm Tj TJ ' " Do; forms depth 8, 256 MiB, 65536 forms,
  4M glyphs; broken token -> resume one byte later; operand list trimmed to 64 from the front; skips streams
  with neither "BT" nor "Do".
- Coordinates f64 through `local.then(tm).then(ctm).then(to_page)`; output rects in points, origin top-left.
- assemble: newline if direction dot <= 0.9, |across| > 0.6 em or along < -em; space if along > 0.2 em.
- search: case/accent folding tables; `char::to_lowercase` for the rest (Unicode tables: Blood std needs full
  lowercase mapping) and `is_whitespace`, `is_alphabetic`.
- tounicode: `String::from_utf16_lossy` (lone surrogates -> U+FFFD), ranges sorted stable, look back 8.
Not used by rendering output bytes. Tests: text/tests.rs (12), inline tests in tounicode.rs/unicode.rs.
Signatures:
```rust
// text/mod.rs
pub struct TextChar { pub ch: char, pub rect: Rect, pub synthetic: bool, }
pub struct PageText { pub chars: Vec<TextChar>, pub width: f64, pub height: f64, }
[PageText] pub fn text(&self) -> String
pub struct Match { pub start: usize, pub end: usize, pub rects: Vec<Rect>, }
pub fn page_text(doc: &Document, page: &PageInfo) -> Result<PageText, Error>
// text/font.rs
pub struct TextGlyph { pub len: usize, pub width: f64, pub word_space: bool, pub text: String, pub vertical: Option<Vertical>, }
pub struct TextFont { pdf: Option<Arc<PdfFont>>, to_unicode: Option<ToUnicode>, names: Option<Vec<Option<String>>>, inverse: OnceLock<HashMap<u32, u32>>, composite: bool, cmap: Option<CMap>, simple_widths: Option<(i64, Vec<f64>)>, missing_width: f64, default_width: f64, cid_widths: Vec<(u32, u32, f64)>, monospaced: bool, pub ascent: f64, pub descent: f64, }
[TextFont] pub fn load(doc: &Document, obj: &Obj) -> Result<Self, Error>
[TextFont] pub fn fallback() -> Self
[TextFont] pub fn is_vertical(&self) -> bool
[TextFont] pub fn read(&self, bytes: &[u8]) -> TextGlyph
// text/walk.rs
pub struct Placed { pub chars: Vec<char>, pub origin: Point, pub end: Point, pub bottom: Point, pub top: Point, pub dir: Point, pub em: f64, }
pub struct Walker<'d> { doc: &'d Document, to_page: Matrix, page_size: (f64, f64), fonts: HashMap<FontKey, (Option<Obj>, Arc<TextFont>)>, bytes_seen: usize, textless: HashSet<ObjRef>, forms_run: usize, pub glyphs: Vec<Placed>, }
[Walker<'d>] pub fn new(doc: &'d Document, to_page: Matrix, page_size: (f64, f64)) -> Self
[Walker<'d>] pub fn run_page(&mut self, page: &PageInfo) -> Result<(), Error>
// text/search.rs
pub fn search(text: &PageText, query: &str) -> Vec<Match>
// text/tounicode.rs
pub struct ToUnicode { singles: HashMap<u32, Box<[u16]>>, ranges: Vec<Range>, }
[ToUnicode] pub fn parse(data: &[u8]) -> Self
[ToUnicode] pub fn get(&self, code: u32) -> Option<String>
// text/unicode.rs
pub fn glyph_name_text(name: &str) -> Option<String>
pub fn ligature(c: char) -> Option<&'static str>
pub fn expand(text: &str) -> Vec<char>
pub fn fold(c: char, out: &mut Vec<char>)
```
