# map-codecs: port notes (image codecs, PDF functions, shadings, pliego, visor)

Source: REPO/src/{jpeg,jpeg/,jpx/,jbig2/,function.rs,function/,shading.rs,shading/}, REPO/pliego, REPO/visor.
Read only. Nothing was built or run against Rust or Blood; every statement about Blood support below is from a text search of /tmp/blood-src/repo, not from a compile.
Line counts: /tmp/teseo-blood/count.py (inline `#[cfg(test)] mod` blocks counted as tests). Teseo area 22570 prod / 7859 test, satellites 11662 / 1915.
Signatures below are machine-extracted (/tmp/teseo-blood/spikes/map-codecs/sigs.py); `[impl X]` marks the impl block; multi-line bodies of structs/enums are flattened.

## 0. Cross-cutting rules (apply to every unit)

1. Floats. No `mul_add` in any of this code (only `sys::F4::mul_add`, not used here); every `a*b+c` is two rounded operations. Before porting anything, prove that Blood does not contract fmul+fadd into fma (`-ffp-contract`), for f32 and f64, scalar and vector. One test: compare bits of `a*b+c` for a witness triple where fused and unfused differ.
2. libm. Output depends on the platform libm: powf, sin, cos, atan2, ln, log10, asin, atan, tan, hypot, sin_cos, powi, to_radians (x*(PI/180)), to_degrees (x*(180/PI)). Call the same libm symbols as Rust on macOS (FFI if Blood's std.f64.* lowers to something else). `powi` in Rust is llvm.powi (repeated multiplication), NOT pow(x, n).
3. Casts. Rust `f as u8/i32/u32/usize` saturates and maps NaN to 0. Verify Blood's cast does the same, else write helpers. `round()` = half away from zero; `round_ties_even()`; `floor(x+0.5)` is used in many places and is not the same as round().
4. min/max. Rust f32/f64 `min/max` ignore a single NaN; `clamp` keeps NaN. Several places rely on explicit `if x < lo` chains instead. Keep the exact form.
5. Integer overflow. Rust release build: find the exact wrapping_/saturating_/checked_ calls and keep them; Blood traps abort the process (exit 101).
6. Panics. Teseo catches panics per page. Decoders get hostile input; any index/overflow bug that was a per-page error in Rust kills the process in Blood. Fuzz every decoder unit with mutated fixtures and require an error, never a trap.
7. Errors are `Error::{Invalid,Unsupported,Missing}` with Spanish strings; keep strings and the ORDER of checks (first failing check decides the message).
8. Global state in this area is small: jpeg/idct.rs `static BASIS: LazyLock`, function.rs `thread_local! STACK` ([Value;256], a per-call local array is equivalent), batch/eval.rs `static NO_FLAGS`, `OnceLock` in rounds, `Drop` in rounds/table.rs, visor (Search, Workers), pliego main.rs (Pending). Only catch_unwind: visor/src/tiles.rs:212.

## 1. Third-party crates

pliego/ (workspace: ".", "motor", "es"): NONE. Deps are pliego-motor (zero deps), pliego-es (only teseo), teseo (path).
visor/ (teseo-visor): teseo plus three crates:
- winit 0.30: window and event loop, keyboard/mouse/wheel/pinch/drag-and-drop events, ApplicationHandler trait, EventLoopProxy to wake the loop from worker threads.
- softbuffer 0.4: presents a `&mut [u32]` 0x00RRGGBB framebuffer in the window.
- rfd 0.15: native "open file" dialog.
Blood has pkg/ui (desktop windows, `ui.app.run`, `ui.Window`) and pkg/ui docs mention a canvas and image leaf; whether it can blit a raw u32 framebuffer and deliver pinch/drop/dialog events was NOT checked. Cocoa through Blood FFI is the fallback.


## 2. Units

| unit | prod | test | difficulty |
|---|---|---|---|
| jpeg | 1269 | 471 | medium |
| jbig2-regions | 1037 | 0 | medium |
| jbig2-symbols | 1811 | 645 | medium |
| jpx-parse | 1530 | 0 | medium |
| jpx-reconstruct | 1540 | 1130 | hard |
| function-interp | 1328 | 823 | medium |
| function-type4-static | 1922 | 463 | hard |
| function-rounds | 1249 | 683 | hard |
| function-batch-compile-front | 1812 | 0 | hard |
| function-batch-compile-loops | 1648 | 0 | hard |
| function-batch-exec | 1680 | 1614 | hard |
| function-batch-kernels | 1855 | 192 | medium |
| function-batch-trap | 1079 | 228 | hard |
| shading-parse | 1564 | 913 | medium |
| shading-store | 1246 | 697 | medium |
| pliego-es | 2323 | 877 | medium |
| pliego-motor-base | 1175 | 30 | medium |
| pliego-motor-measure | 1417 | 0 | medium |
| pliego-motor-geometry | 1093 | 0 | medium |
| pliego-motor-render | 1496 | 130 | medium |
| pliego-motor-synthetic | 1591 | 562 | easy |
| visor-core | 1177 | 242 | medium |
| visor-app | 1390 | 74 | hard |
| total | 34232 | 9774 | |

---

## Unit jpeg (1269 prod, 471 test, medium)

Files: src/jpeg.rs, src/jpeg/entropy.rs, src/jpeg/idct.rs, src/jpeg/progressive.rs

Depends on: src/error.rs

External callers: content/image_mask.rs (MAX_PIXELS), content/pixels.rs (Decoder, MAX_PIXELS); pliego/es/src/input.rs (teseo::jpeg::Decoder).
Invariants / behaviour:
- Row streaming through `sink(row_index, bytes)`. One interleaved scan keeps only one MCU row per plane, which wraps (top = (y*8) % rows). Several scans keep whole planes. MAX_SCANS 16 baseline, 256 progressive.
- Refuse early: blocks > data.len()*4 gives "datos truncados"; progressive visible blocks > len*8 likewise.
- Chroma is nearest replicated: line = (y*c.v / v_max) % rows, sample = x*c.h / h_max.
- YCbCr in f32: r = y + 1.402*cr + 0.5; g = y - 0.344_136*cb - 0.714_136*cr + 0.5; b = y + 1.772*cb + 0.5; then saturating `as u8`. YCCK: convert then 255-v on the first three.
- uses_transform: fewer than 3 components false; else Adobe marker kind != 0; else the caller's `transform` parameter, or (count == 3 && component ids != "RGB").
- IDCT: BASIS[f32] computed in f64 ((0.5/SQRT_2 or 0.5) * cos((2x+1)*u*PI/16)) then cast; two passes of 8-term f32 sums folded left to right (`.sum()`), DC-only shortcut block[0]/8; sample = (v + 128.5).floor() as u8.
- Huffman: 9-bit fast table Box<[u16;512]>; u64 bit buffer, zeros after a marker; `take(n)` = ((buffer>>32) as u32 >> (31-n)) >> 1. DC predictor saturating_add then clamp(-32768,32767); saturating_mul by the quantiser. Restart markers.
- Progressive: banded decoding when coefficient blocks > BAND_BLOCKS (3<<18), rerunning all scans per band with cloned Tables; MAX_BLOCKS 1<<22 gives Unsupported; `nonzero: Vec<u64>` masks; MAX_SHIFT 13; UNSEEN = 255; a missing EOI is accepted only if every shift is 0; (value << al).clamp(i16).
Blood shape: `&mut dyn FnMut` sink is a second-class closure parameter (fine if never stored); borrowed `&'a [u8]` fields; LazyLock table -> compute once and pass, or a const table generated from the Rust values (preferred: dump the 64 f32 bit patterns).
Proof: fixtures src/jpeg/fixtures/{cmyk,color420,color422,color444,gris}_{b,p}.jpg; decode every JPEG stream of the corpora and compare the raw rows; include truncated and bit-flipped files.

Signatures:

```rust
// -- jpeg.rs
pub const MAX_PIXELS: u64 = 1 << 28;
pub struct Decoder<'a> { data: &'a [u8], pos: usize, tables: Tables, frame: Frame, progressive: bool, }
[impl<'a> Decoder<'a>] pub fn new(data: &'a [u8]) -> Result<Self, Error>
[impl<'a> Decoder<'a>] pub fn width(&self) -> usize
[impl<'a> Decoder<'a>] pub fn height(&self) -> usize
[impl<'a> Decoder<'a>] pub fn components(&self) -> usize
[impl<'a> Decoder<'a>] pub fn decode(mut self, transform: Option<bool>, sink: &mut dyn FnMut(usize, &[u8])) -> Result<(), Error>
// -- jpeg/entropy.rs
pub(super) const ZIGZAG: [u8; 64] = [ ...
pub(super) struct Huffman {
 fast: Box<[u16; 1 << FAST_BITS]>,
 limit: [u32; 17],
 offset: [i32; 17],
 symbols: Vec<u8>,
 }
[impl Huffman] pub(super) fn new(counts: &[u8; 16], symbols: &[u8]) -> Result<Self, Error>
pub(super) struct BitReader<'a> { data: &'a [u8], pos: usize, buffer: u64, bits: u32, padding: u32, }
[impl<'a> BitReader<'a>] pub(super) fn new(data: &'a [u8], pos: usize) -> Self
[impl<'a> BitReader<'a>] pub(super) fn fill(&mut self)
[impl<'a> BitReader<'a>] pub(super) fn take(&mut self, count: u32) -> Result<u32, Error>
[impl<'a> BitReader<'a>] pub(super) fn symbol(&mut self, table: &Huffman) -> Result<u8, Error>
[impl<'a> BitReader<'a>] pub(super) fn signed(&mut self, size: u32) -> Result<i32, Error>
[impl<'a> BitReader<'a>] pub(super) fn bit(&mut self) -> Result<bool, Error>
[impl<'a> BitReader<'a>] pub(super) fn coefficients(&mut self, dc: &Huffman, ac: &Huffman, predictor: &mut i32, quant: &[u16; 64], block: &mut [i32; 64]) -> Result<(), Error>
[impl<'a> BitReader<'a>] pub(super) fn restart(&mut self) -> Result<(), Error>
[impl<'a> BitReader<'a>] pub(super) fn finish(&self) -> Result<usize, Error>
// -- jpeg/idct.rs
pub(super) fn transform(block: &[i32; 64]) -> [u8; 64]
// -- jpeg/progressive.rs
[impl Decoder<'_>] pub(super) fn decode_progressive(mut self, transform: bool, sink: &mut dyn FnMut(usize, &[u8])) -> Result<(), Error>
[impl Decoder<'_>] pub(super) fn decode_band(&mut self, (first, rows): (usize, usize), transform: bool, sink: &mut dyn FnMut(usize, &[u8])) -> Result<(), Error>
```


---

## Unit jbig2-regions (1037 prod, 0 test, medium)

Files: src/jbig2/bitmap.rs, src/jbig2/mq.rs, src/jbig2/generic.rs, src/jbig2/refine.rs, src/jbig2/halftone.rs, src/jbig2/reader.rs, src/jbig2/segments.rs

Depends on: src/filters (ccitt::decode_mmr), src/error.rs

Internal unit (all pub(super)); consumer is jbig2-symbols.
- Budget(u64): MAX_WORK 1<<30, saturates to 0 on exhaustion. Where and in what order `spend` is called decides which images fail: copy it exactly.
- MQ decoder: 47-entry state table, Context = u8 (state<<1 | mps), `c` uses wrapping_add, padding bytes 0xff. Integer decoder holds [Context;512].
- Generic region: const-generic `row_plain::<W2,W1,W0,R2,R1>` instantiated for the four templates (<5,7,4,2,3>, <4,6,3,2,3>, <3,5,2,1,2>, <0,6,4,0,2>) plus `row_general` with closures for non-nominal adaptive pixels. In Blood: four hand-written copies or runtime parameters; both paths must give the same bits.
- MMR delegates to filters ccitt::decode_mmr(data,w,h) -> (packed rows, bytes used).
- Halftone: MAX_PATTERNS 1<<16, MAX_CELLS 1<<26. Coordinates are i64 with saturating ops.
- segments::parse returns Vec<Segment<'a>> borrowing the input; referred-segment lists are exposed as `impl Iterator` (return an index range in Blood).
Proof: unit has no tests of its own; test through jbig2::decode (next unit). For isolated testing, add a harness that decodes one generic region and compares with Rust.

Signatures:

```rust
// -- jbig2/bitmap.rs
pub(super) struct Budget(u64);
[impl Budget] pub(super) fn new() -> Self
[impl Budget] pub(super) fn spend(&mut self, units: u64) -> Result<(), Error>
pub(super) struct Bitmap { pub width: usize, pub height: usize, pub data: Vec<u8>, }
pub(super) enum Op { Or, And, Xor, Xnor, Replace, }
[impl Op] pub(super) fn from_code(code: u8) -> Self
[impl Bitmap] pub(super) fn new(width: u64, height: u64, fill: u8, budget: &mut Budget) -> Result<Self, Error>
[impl Bitmap] pub(super) fn get(&self, x: i64, y: i64) -> u8
[impl Bitmap] pub(super) fn combine(&mut self, source: &Bitmap, x: i64, y: i64, op: Op)
[impl Bitmap] pub(super) fn columns(&self, x: usize, width: usize, budget: &mut Budget) -> Result<Self, Error>
[impl Bitmap] pub(super) fn unpack(&mut self, packed: &[u8])
// -- jbig2/mq.rs
pub(super) type Context = u8;
pub(super) struct Mq<'a> { data: &'a [u8], at: usize, c: u32, a: u32, ct: u32, }
[impl<'a> Mq<'a>] pub(super) fn new(data: &'a [u8]) -> Self
[impl<'a> Mq<'a>] pub(super) fn bit(&mut self, context: &mut Context) -> u8
pub(super) struct Integer([Context; 512]);
[impl Integer] pub(super) fn decode(&mut self, mq: &mut Mq<'_>) -> Option<i64>
pub(super) fn symbol_id(mq: &mut Mq<'_>, contexts: &mut [Context], length: u32) -> usize
// -- jbig2/generic.rs
pub(super) type Adaptive = [(i16, i16); 4];
pub(super) struct Params<'a> {
 pub width: u64,
 pub height: u64,
 pub template: u8,
 pub typical: bool,
 pub adaptive: Adaptive,
 pub skip: Option<&'a Bitmap>,
 }
pub(super) const CONTEXTS: usize = 1 << 16;
pub(super) fn nominal(template: u8) -> Adaptive
pub(super) fn decode(mq: &mut Mq<'_>, contexts: &mut [Context], params: &Params<'_>, budget: &mut Budget) -> Result<Bitmap, Error>
pub(super) fn mmr(data: &[u8], width: u64, height: u64, budget: &mut Budget) -> Result<(Bitmap, usize), Error>
// -- jbig2/refine.rs
pub(super) const CONTEXTS: usize = 1 << 13;
pub(super) struct Params {
 pub width: u64,
 pub height: u64,
 pub template: u8,
 pub typical: bool,
 pub adaptive: [(i16, i16); 2],
 pub dx: i64,
 pub dy: i64,
 }
pub(super) fn decode(mq: &mut Mq<'_>, contexts: &mut [Context], reference: &Bitmap, params: &Params, budget: &mut Budget) -> Result<Bitmap, Error>
// -- jbig2/halftone.rs
pub(super) const MAX_PATTERNS: usize = 1 << 16;
pub(super) fn patterns(data: &[u8], budget: &mut Budget) -> Result<Vec<Bitmap>, Error>
pub(super) fn region(data: &[u8], width: u64, height: u64, patterns: &[&Bitmap], budget: &mut Budget) -> Result<Bitmap, Error>
// -- jbig2/reader.rs
pub(super) struct Reader<'a> { data: &'a [u8], at: usize, }
[impl<'a> Reader<'a>] pub(super) fn new(data: &'a [u8]) -> Self
[impl<'a> Reader<'a>] pub(super) fn position(&self) -> usize
[impl<'a> Reader<'a>] pub(super) fn bytes(&mut self, n: usize) -> Result<&'a [u8], Error>
[impl<'a> Reader<'a>] pub(super) fn u8(&mut self) -> Result<u8, Error>
[impl<'a> Reader<'a>] pub(super) fn u16(&mut self) -> Result<u16, Error>
[impl<'a> Reader<'a>] pub(super) fn u32(&mut self) -> Result<u32, Error>
[impl<'a> Reader<'a>] pub(super) fn point(&mut self) -> Result<(i16, i16), Error>
[impl<'a> Reader<'a>] pub(super) fn rest(&self) -> &'a [u8]
// -- jbig2/segments.rs
pub(super) struct Segment<'a> {
 pub number: u32,
 pub kind: u8,
 pub referred: Vec<u32>,
 pub data: &'a [u8],
 pub rows: Option<u32>,
 }
pub(super) fn parse(data: &[u8]) -> Vec<Segment<'_>>
```


---

## Unit jbig2-symbols (1811 prod, 645 test, medium)

Files: src/jbig2/huffman.rs, src/jbig2/standard.rs, src/jbig2/symbols.rs, src/jbig2/text.rs, src/jbig2/page.rs, src/jbig2/mod.rs

Depends on: src/jbig2/{bitmap,mq,generic,refine,halftone,reader,segments}, src/error.rs

Public entry: `jbig2::decode(data, globals, limit)`, only caller src/filters.rs. Output is packed rows with inverted polarity (white = 1).
- Limits: MAX_PIXELS 1<<28, MAX_HELD 1<<29 with OVERHEAD 64 per object, MAX_SYMBOLS 1<<19, MAX_SIDE 1<<20, MAX_SYMBOL_PIXELS 1<<27, MAX_SEGMENTS 1<<16. An unknown or bad segment's FIRST error is stored and the segment skipped; `finish(failure)` returns it only if the page stayed blank.
- Ownership: `enum Stored { Symbols(Rc<Dictionary>), Patterns(Rc<Vec<Bitmap>>), Table(Rc<Table>), Region(Rc<Bitmap>) }` in HashMap<u32,Stored>; Dictionary holds Vec<Rc<Bitmap>> and retained coding contexts that are cloned on reuse. No Rc in Blood: use an arena of bitmaps plus indices. MAX_HELD accounting must stay the same even though nothing is freed (check peak memory: Rust drops dictionaries, an arena does not).
- Huffman line tables use a STABLE sort_by_key on prefix length; keep stability. Values are i64, coordinates saturating_add/mul with clamp to +-(1<<40).
- `enum Source<'a,'d> { Arithmetic{&mut Mq,&mut Integers}, Huffman{&mut Bits,..} }` stores mutable borrows: pass the state as a `mut` parameter plus a tag.
Proof: src/jbig2/tests.rs, vector_tests.rs, the .jb2 fixtures in src/jbig2/fixtures; byte compare decode() output on every JBIG2Decode stream of the corpora.

Signatures:

```rust
// -- jbig2/huffman.rs
pub(super) struct Bits<'a> { data: &'a [u8], pos: usize, }
[impl<'a> Bits<'a>] pub(super) fn new(data: &'a [u8]) -> Self
[impl<'a> Bits<'a>] pub(super) fn bit(&mut self) -> Result<u32, Error>
[impl<'a> Bits<'a>] pub(super) fn read(&mut self, n: u32) -> Result<u32, Error>
[impl<'a> Bits<'a>] pub(super) fn align(&mut self)
[impl<'a> Bits<'a>] pub(super) fn take(&mut self, n: usize) -> &'a [u8]
pub(super) struct Table { lines: Vec<Line>, count: [u32; 33], }
[impl Table] pub(super) fn weight(&self) -> usize
[impl Table] pub(super) fn decode(&self, bits: &mut Bits<'_>) -> Result<Option<i64>, Error>
[impl Table] pub(super) fn value(&self, bits: &mut Bits<'_>) -> Result<i64, Error>
[impl Table] pub(super) fn from_lengths(lengths: &[u8]) -> Result<Self, Error>
[impl Table] pub(super) fn parse(data: &[u8]) -> Result<Self, Error>
[impl Table] pub(super) fn standard(number: u8) -> Result<Self, Error>
// -- jbig2/standard.rs
pub(super) fn table(number: u8) -> Result<Standard, Error>
// -- jbig2/symbols.rs
pub(super) struct Statistics { pub generic: Vec<Context>, pub refine: Vec<Context>, }
pub(super) struct Dictionary { pub symbols: Vec<Rc<Bitmap>>, pub statistics: Option<Statistics>, }
pub(super) fn decode(data: &[u8], inherited: Vec<Rc<Bitmap>>, custom: &[Rc<Table>], previous: Option<&Statistics>, budget: &mut Budget) -> Result<Dictionary, Error>
// -- jbig2/text.rs
pub(super) struct Params {
 pub width: u64,
 pub height: u64,
 pub instances: u64,
 pub log_strips: u32,
 pub default_pixel: u8,
 pub op: Op,
 pub transposed: bool,
 pub corner: u8,
 pub ds_offset: i64,
 pub refine: bool,
 pub refine_template: u8,
 pub refine_adaptive: [(i16, i16); 2],
 }
pub(super) struct Integers {
 dt: Integer,
 fs: Integer,
 ds: Integer,
 it: Integer,
 ri: Integer,
 rdw: Integer,
 rdh: Integer,
 pub(super) rdx: Integer,
 pub(super) rdy: Integer,
 id: Vec<Context>,
 id_length: u32,
 }
[impl Integers] pub(super) fn new(id_length: u32) -> Self
[impl Integers] pub(super) fn id_mut(&mut self) -> &mut [Context]
pub(super) struct Tables {
 pub fs: Rc<Table>,
 pub ds: Rc<Table>,
 pub dt: Rc<Table>,
 pub rdw: Rc<Table>,
 pub rdh: Rc<Table>,
 pub rdx: Rc<Table>,
 pub rdy: Rc<Table>,
 pub size: Rc<Table>,
 }
pub(super) enum Ids { Fixed(u32), Coded(Table), }
pub(super) enum Source<'a, 'd> {
 Arithmetic {
 mq: &'a mut Mq<'d>,
 ints: &'a mut Integers,
 },
 Huffman {
 bits: &'a mut Bits<'d>,
 tables: &'a Tables,
 ids: &'a Ids,
 },
 }
pub(super) fn required(value: Option<i64>) -> Result<i64, Error>
pub(super) struct Region<'a> {
 pub params: Params,
 pub symbols: &'a [Rc<Bitmap>],
 pub refine_contexts: &'a mut Vec<Context>,
 }
[impl Region<'_>] pub(super) fn decode(&mut self, source: &mut Source<'_, '_>, budget: &mut Budget) -> Result<Bitmap, Error>
// -- jbig2/page.rs
pub(super) struct Page {
 bitmap: Option<Bitmap>,
 grows: bool,
 fill: u8,
 limit: usize,
 stored: HashMap<u32, Stored>,
 held: usize,
 budget: Budget,
 }
[impl Page] pub(super) fn new(limit: usize) -> Self
[impl Page] pub(super) fn apply(&mut self, segment: &Segment<'_>) -> Result<bool, Error>
[impl Page] pub(super) fn full(&self) -> bool
[impl Page] pub(super) fn finish(self, failure: Option<Error>) -> Result<Vec<u8>, Error>
// -- jbig2/mod.rs
pub fn decode(data: &[u8], globals: &[u8], limit: usize) -> Result<Vec<u8>, Error>
```


---

## Unit jpx-parse (1530 prod, 0 test, medium)

Files: src/jpx/boxes.rs, src/jpx/codestream.rs, src/jpx/markers.rs, src/jpx/reader.rs, src/jpx/tagtree.rs, src/jpx/packets.rs, src/jpx/progression.rs, src/jpx/geometry.rs

Depends on: src/error.rs

Crate-private; consumer is jpx-reconstruct and content/jpx_image.rs (Header, ColourSpec).
- Limits: MAX_PIXELS 1<<26, MAX_SAMPLES 3<<26, MAX_WORK 1<<33, MAX_BUILT 1<<22, MAX_VISITS 1<<26, MAX_BLOCKS 1<<20, MAX_PRECINCTS 1<<18, TOGETHER 1<<24. Budgets are shared across tiles and charged even when a tile fails: keep the accounting order.
- JP2 box walk uses std::iter::from_fn; progression ordering uses stable sort_by_key; chunk_by grouping. Tag trees and packet headers are stateful per precinct/layer.
- Error behaviour on truncation matters: packet reading stops and keeps what was decoded.
Proof: tests are all under jpx-reconstruct (they include a test encoder). Isolated check: dump tile geometry and per-block (segments, passes, zero bit-planes) from both implementations for corpus JPX streams and diff.

Signatures:

```rust
// -- jpx/boxes.rs
pub(crate) enum ColourSpec { Enumerated(u32), Lab(Option<[u32; 7]>), Icc(u8), }
pub(crate) struct Palette { pub depths: Vec<(u8, bool)>, pub values: Vec<i64>, }
pub(crate) struct Mapping { pub component: usize, pub column: Option<usize>, }
pub(crate) struct Definition { pub channel: usize, pub kind: u16, pub association: u16, }
pub(crate) struct Header {
 pub colour: Option<ColourSpec>,
 pub palette: Option<Palette>,
 pub mapping: Vec<Mapping>,
 pub definitions: Vec<Definition>,
 }
pub(crate) fn split(data: &[u8]) -> Result<(Header, &[u8]), Error>
// -- jpx/codestream.rs
pub(crate) struct TileData { pub markers: Markers, pub body: Vec<u8>, pub headers: Option<Vec<u8>>, }
pub(crate) struct Codestream<'a> { pub size: Size, pub main: Markers, parts: &'a [u8], }
[impl<'a> Codestream<'a>] pub(crate) fn parse(data: &'a [u8]) -> Result<Self, Error>
[impl<'a> Codestream<'a>] pub(crate) fn tiles(&mut self) -> Vec<TileData>
// -- jpx/markers.rs
pub(crate) const SOC: u16 = 0xFF4F;
pub(crate) const SIZ: u16 = 0xFF51;
pub(crate) const SOT: u16 = 0xFF90;
pub(crate) const SOD: u16 = 0xFF93;
pub(crate) const EOC: u16 = 0xFFD9;
pub(crate) struct Component { pub depth: u8, pub dx: u32, pub dy: u32, }
pub(crate) struct Size {
 pub x1: u32,
 pub y1: u32,
 pub x0: u32,
 pub y0: u32,
 pub tile_width: u32,
 pub tile_height: u32,
 pub tile_x0: u32,
 pub tile_y0: u32,
 pub components: Vec<Component>,
 }
[impl Size] pub(crate) fn tiles_across(&self) -> u32
[impl Size] pub(crate) fn tiles_down(&self) -> u32
pub(crate) struct Style {
 pub levels: u8,
 pub block: (u8, u8),
 pub modes: u8,
 pub reversible: bool,
 pub precincts: Vec<(u8, u8)>,
 }
pub(crate) struct Quant { pub style: u8, pub guard: u8, pub steps: Vec<(u8, u16)>, }
pub(crate) struct Coding { pub flags: u8, pub order: u8, pub layers: u16, pub transform: bool, }
pub(crate) struct Change {
 pub resolutions: (u8, u8),
 pub components: (usize, usize),
 pub layers: u16,
 pub order: u8,
 }
pub(crate) struct Markers {
 pub coding: Option<(Coding, Style)>,
 pub styles: Vec<(usize, Style)>,
 pub quant: Option<Quant>,
 pub quants: Vec<(usize, Quant)>,
 pub roi: Vec<(usize, u8)>,
 pub changes: Vec<Change>,
 pub packed: Vec<(u8, Vec<u8>)>,
 }
[impl Markers] pub(crate) fn packed_data(&mut self) -> Vec<u8>
[impl Markers] pub(crate) fn read(&mut self, code: u16, body: &[u8], count: usize) -> Result<(), Error>
pub(crate) fn size(body: &[u8]) -> Result<Size, Error>
// -- jpx/reader.rs
pub(crate) struct Reader<'a> { data: &'a [u8], pos: usize, }
[impl<'a> Reader<'a>] pub(crate) fn new(data: &'a [u8]) -> Self
[impl<'a> Reader<'a>] pub(crate) fn remaining(&self) -> usize
[impl<'a> Reader<'a>] pub(crate) fn rest(&mut self) -> &'a [u8]
[impl<'a> Reader<'a>] pub(crate) fn take(&mut self, count: usize) -> Result<&'a [u8], Error>
[impl<'a> Reader<'a>] pub(crate) fn uint(&mut self, count: usize) -> Result<u64, Error>
[impl<'a> Reader<'a>] pub(crate) fn u8(&mut self) -> Result<u8, Error>
[impl<'a> Reader<'a>] pub(crate) fn u16(&mut self) -> Result<u16, Error>
[impl<'a> Reader<'a>] pub(crate) fn u32(&mut self) -> Result<u32, Error>
[impl<'a> Reader<'a>] pub(crate) fn component(&mut self, count: usize) -> Result<usize, Error>
// -- jpx/tagtree.rs
pub(crate) struct Bits<'a> { data: &'a [u8], pos: usize, byte: u8, left: u32, }
[impl<'a> Bits<'a>] pub(crate) fn new(data: &'a [u8]) -> Self
[impl<'a> Bits<'a>] pub(crate) fn bit(&mut self) -> Option<u32>
[impl<'a> Bits<'a>] pub(crate) fn number(&mut self, count: u32) -> Option<u32>
[impl<'a> Bits<'a>] pub(crate) fn finish(self) -> usize
pub(crate) struct TagTree { nodes: Vec<Node>, levels: Vec<(usize, usize)>, }
[impl TagTree] pub(crate) fn new(width: usize, height: usize) -> Self
[impl TagTree] pub(crate) fn below(&mut self, (x, y): (usize, usize), threshold: u32, bits: &mut Bits<'_>) -> Option<bool>
// -- jpx/packets.rs
pub(crate) fn read(size: &Size, (tile, area): (&mut Tile, Rect), params: &TileParams, data: &TileData, visits: &mut u64)
// -- jpx/progression.rs
pub(crate) struct Precinct { pub component: usize, pub resolution: usize, pub index: usize, x: u64, y: u64, }
pub(crate) fn precincts(size: &Size, tile: &Tile, area: Rect) -> Vec<Precinct>
pub(crate) fn volumes(changes: &[Change], order: u8, layers: u16) -> Vec<Change>
pub(crate) fn ordered(all: &[Precinct], volume: &Change) -> Vec<Precinct>
// -- jpx/geometry.rs
pub(crate) struct Rect { pub x0: u32, pub y0: u32, pub x1: u32, pub y1: u32, }
[impl Rect] pub(crate) fn width(&self) -> usize
[impl Rect] pub(crate) fn height(&self) -> usize
[impl Rect] pub(crate) fn area(&self) -> usize
[impl Rect] pub(crate) fn reduced(&self, shift: u32) -> Self
pub(crate) fn tile_rect(size: &Size, index: usize) -> Rect
pub(crate) fn component_rect(r: Rect, dx: u32, dy: u32) -> Rect
pub(crate) struct ComponentParams { pub style: Style, pub quant: Quant, pub roi: u8, }
pub(crate) struct TileParams {
 pub coding: Coding,
 pub components: Vec<ComponentParams>,
 pub changes: Vec<Change>,
 }
pub(crate) fn params(main: &Markers, tile: &Markers, count: usize) -> Result<TileParams, Error>
pub(crate) struct Band { pub kind: BandKind, pub rect: Rect, pub step: (u8, u16), }
pub(crate) struct Group {
 pub first: usize,
 pub across: usize,
 pub count: usize,
 pub inclusion: TagTree,
 pub zeros: TagTree,
 }
pub(crate) struct Resolution {
 pub rect: Rect,
 pub precinct: (u32, u32),
 pub across: usize,
 pub bands: Vec<Band>,
 pub precincts: Vec<Vec<Group>>,
 }
pub(crate) struct TileComponent { pub rect: Rect, pub resolutions: Vec<Resolution>, }
pub(crate) struct CodeBlock {
 pub rect: Rect,
 pub home: (usize, usize, usize),
 pub included: bool,
 pub zero_planes: u32,
 pub length_bits: u32,
 pub passes: u32,
 pub segments: Vec<Segment>,
 }
pub(crate) struct Tile { pub components: Vec<TileComponent>, pub blocks: Vec<CodeBlock>, precincts: usize, }
pub(crate) fn build(size: &Size, index: usize, params: &TileParams, left: &mut usize) -> Result<Tile, Error>
```


---

## Unit jpx-reconstruct (1540 prod, 1130 test, hard)

Files: src/jpx/mq.rs, src/jpx/block.rs, src/jpx/dwt.rs, src/jpx/tile.rs, src/jpx/phase.rs, src/jpx/mod.rs

Depends on: src/jpx/{geometry,packets,codestream,markers,boxes}, src/pool.rs (parallel_map), src/error.rs

External caller: content/jpx_image.rs (decode, info, size, output_size, Decoded, Plane, Samples, ColourSpec, Header).
- Block decoder (tier 1): u64 magnitudes, `3 << plane` midpoint, saturating_sub; styles BYPASS/RESET/TERMINATE_ALL/CAUSAL/SEGMENTATION; MQ with 19 contexts.
- 5/3 DWT: wrapping integer arithmetic. 9/7: f32 lifting, ALPHA=-1.586_134_3, BETA=-0.052_980_117, GAMMA=0.882_911_1, DELTA=0.443_506_85, K=1.230_174_1. Dequantisation: step = 2f32.powi(depth+gain-exp) * (1.0 + mantissa/2048.0); half = step*0.5; value = v as f32 * half. ICT: y+1.402*cr, y-0.344_13*cb-0.714_14*cr, y+1.772*cb, then round_ties_even, then `as i64`. phase.rs: cubic weights, f32 sum, round, clamp.
- Rust shape: `trait Sample: Copy+Default+Send+Sync { fn lift<const L: usize>(line: &mut [[Self;L]], start) ; fn lone_odd }` for i32 and f32 with lane width 16; `stripes!`/`states!` macros; `const fn` lookup tables. In Blood write two monomorphic lifting functions and generate the tables.
- Concurrency: tile.rs decodes blocks with pool::parallel_map and runs the DWT per component in parallel over Vec<Mutex<&mut Values>> (PoisonError::into_inner). Result is independent of thread count.
Proof: src/jpx/tests.rs (has an encoder), tests/hostile.rs, block/tests.rs, inline dwt/phase tests; byte compare Plane data for every JPXDecode stream in the corpora, with and without a `want` size (reduced resolution).

Signatures:

```rust
// -- jpx/mq.rs
pub(crate) const CONTEXTS: usize = 19;
pub(crate) const CTX_RUN: usize = 17;
pub(crate) const CTX_UNIFORM: usize = 18;
pub(crate) struct Contexts([u8; CONTEXTS]);
[impl Contexts] pub(crate) fn new() -> Self
[impl Contexts] pub(crate) fn probability(&self, cx: usize) -> (u32, u8)
[impl Contexts] pub(crate) fn adapt(&mut self, cx: usize, more_probable: bool)
pub(crate) struct Mq<'a> { data: &'a [u8], pos: usize, c: u32, a: u32, ct: u32, }
[impl<'a> Mq<'a>] pub(crate) fn new(data: &'a [u8]) -> Self
[impl<'a> Mq<'a>] pub(crate) fn decode(&mut self, contexts: &mut Contexts, cx: usize) -> u8
pub(crate) struct Raw<'a> { data: &'a [u8], pos: usize, byte: u8, left: u32, }
[impl<'a> Raw<'a>] pub(crate) fn new(data: &'a [u8]) -> Self
[impl<'a> Raw<'a>] pub(crate) fn bit(&mut self) -> u8
// -- jpx/block.rs
pub(crate) const BYPASS: u8 = 0x01;
pub(crate) const RESET: u8 = 0x02;
pub(crate) const TERMINATE_ALL: u8 = 0x04;
pub(crate) const CAUSAL: u8 = 0x08;
pub(crate) const SEGMENTATION: u8 = 0x20;
pub(crate) enum BandKind { Ll, Hl, Lh, Hh, }
pub(crate) struct Segment { pub passes: u32, pub data: Vec<u8>, }
pub(crate) struct BlockInput<'a> {
 pub width: usize,
 pub height: usize,
 pub band: BandKind,
 pub style: u8,
 pub planes: u32,
 pub segments: &'a [Segment],
 }
pub(crate) fn is_raw(style: u8, pass: u32) -> bool
pub(crate) fn decode(input: &BlockInput<'_>) -> Vec<i64>
// -- jpx/dwt.rs
pub(crate) trait Sample: Copy + Default + Send + Sync {
 fn lift<const L: usize>(line: &mut [[Self; L]], start: usize);;
 fn lone_odd(self) -> Self;;
}
pub(crate) fn inverse<T: Sample>(data: &mut [T], (width, height): (usize, usize), (x0, y0): (usize, usize))
// -- jpx/tile.rs
pub(crate) enum Values { Int(Vec<i32>), Float(Vec<f32>), }
pub(crate) struct Reconstructed { pub origin: (usize, usize), pub size: (usize, usize), pub values: Values, }
pub(crate) fn decode(size: &Size, tile: &Tile, params: &TileParams, (reduce, work): (u32, &mut u64), sink: &mut dyn FnMut(usize, &Reconstructed))
// -- jpx/phase.rs
pub(super) fn offset(origin: u32, levels: u32) -> f32
pub(super) fn shift(plane: &mut Plane, (x, y): (f32, f32))
// -- jpx/mod.rs
pub(crate) enum Samples { Byte(Vec<u8>), Word(Vec<u16>), }
[impl Samples] pub(crate) fn words(&self) -> Vec<u16>
pub(crate) struct Plane {
 pub depth: u8,
 pub dx: u32,
 pub dy: u32,
 pub origin: (usize, usize),
 pub width: usize,
 pub height: usize,
 pub data: Samples,
 }
pub(crate) struct Decoded {
 pub header: Header,
 pub origin: (usize, usize),
 pub width: usize,
 pub height: usize,
 pub components: Vec<Plane>,
 }
pub(crate) fn info(data: &[u8]) -> Result<(Header, usize), Error>
pub(crate) fn size(data: &[u8]) -> Result<(u32, u32), Error>
pub(crate) fn output_size(data: &[u8], want: Option<(u32, u32)>) -> Result<(u32, u32), Error>
pub(crate) fn decode(data: &[u8], want: Option<(u32, u32)>) -> Result<Decoded, Error>
```


---

## Unit function-interp (1328 prod, 823 test, medium)

Files: src/function.rs:1-933 + 1969-2029, src/function/extended.rs

Depends on: src/function (Program parser and analyze, unit function-type4-static), src/function/batch (BatchFunction), src/document.rs, src/syntax.rs, src/filters.rs (Cap), src/error.rs

This is the public PDF Function type used by color.rs, shading, soft_mask, content and render.
- Value {Int(i32), Real(f64), Bool}. checked_add/sub/mul fall back to Real; idiv MIN/-1 is an error; mod MIN/-1 = 0; bitshift is logical through u32, |shift| >= 32 gives 0; roll uses rem_euclid + rotate_right; round: fl = floor(x), if x-fl < 0.5 {fl} else {fl+1}; cvi range-checked. Stack limit STACK_CAP 256.
- Type 2: v = c0 + p*(c1-c0); power(): negative base with integer n -> (-x).powf(n) with sign by parity; non-finite result is Err. Domain and range clamps are explicit comparisons; NaN input is Err.
- Extended type 0 (sampled): multilinear, fixed corner order and weight product order, weight == 0 corners skipped, bit-level sample reads, interpolate = to.0 + (x-from.0)*(to.1-to.0)/(from.1-from.0), limit = x.max(min).min(max). Type 3 (stitched): MAX_NESTING 8, MAX_PARTS 1024, MAX_TABLE_BYTES 256<<20, stream reads with Cap::strict/truncated.
- Shape: recursive enum (Array -> Vec<Function>, GrayToRgb -> Box, Type4/Extended -> Arc). In Blood: the never-freed arena pattern (BRIEF: /tmp/bspike/ar). thread_local RefCell stack -> local array (check cost) or caller-provided scratch.
Proof: src/function/tests.rs (762) and inline extended tests; differential eval of every function object in the corpora over a grid plus NaN/inf/-0.0/domain edges, comparing output bits and error strings.

Signatures:

```rust
// -- function.rs:1-933
pub(crate) enum Value { Int(i32), Real(f64), Bool(bool), }
pub(crate) enum Op {
 Add,
 Sub,
 Mul,
 Div,
 Idiv,
 Mod,
 Neg,
 Abs,
 Ceiling,
 Floor,
 Round,
 Truncate,
 Sqrt,
 Sin,
 Cos,
 Atan,
 Exp,
 Ln,
 Log,
 Cvi,
 Cvr,
 Eq,
 Ne,
 Gt,
 Ge,
 Lt,
 Le,
 And,
 Or,
 Xor,
 Not,
 Bitshift,
 Pop,
 Exch,
 Dup,
 Copy,
 Index,
 Roll,
 }
pub(crate) enum Instr { Push(Value), Op(Op), Jump(usize), JumpIfFalse(usize), }
pub(crate) struct Program { forms: Vec<Vec<Instr>>, segments: Vec<u32>, }
pub(crate) enum FunctionKind {
 Type2 {
 domain: [f64; 2],
 c0: Vec<f64>,
 c1: Vec<f64>,
 n: f64,
 range: Option<Vec<(f64, f64)>>,
 },
 Type4 {
 program: Arc<Program>,
 inputs: usize,
 outputs: usize,
 domain: Vec<(f64, f64)>,
 range: Vec<(f64, f64)>,
 },
 Array {
 funcs: Vec<Function>,
 inputs: usize,
 outputs: usize,
 },
 GrayToRgb { inner: Box<Function> },
 Extended(Arc<extended::Extended>),
 }
pub struct Function { pub(crate) kind: FunctionKind, }
[impl Function] pub fn parse(doc: &Document, obj: &Obj) -> Result<Self, Error>
[impl Function] pub fn from_type4(bytes: &[u8], domain: &[[f64; 2]], range: &[[f64; 2]]) -> Result<Self, Error>
[impl Function] pub fn from_type2(domain: [f64; 2], c0: &[f64], c1: &[f64], n: f64, range: Option<&[[f64; 2]]>) -> Result<Self, Error>
[impl Function] pub(crate) fn array(funcs: Vec<Function>) -> Result<Self, Error>
[impl Function] pub(crate) fn gray_to_rgb(self) -> Result<Self, Error>
[impl Function] pub fn inputs(&self) -> usize
[impl Function] pub fn outputs(&self) -> usize
[impl Function] pub fn eval(&self, input: &[f64], output: &mut [f64]) -> Result<(), Error>
// -- function/extended.rs
pub(crate) enum Extended { Sampled(Sampled), Stitched(Stitched), }
pub(crate) struct Sampled {
 domain: Vec<(f64, f64)>,
 range: Vec<(f64, f64)>,
 size: Vec<usize>,
 bits: u32,
 encode: Vec<(f64, f64)>,
 decode: Vec<(f64, f64)>,
 data: Vec<u8>,
 }
pub(crate) struct Stitched {
 domain: (f64, f64),
 range: Option<Vec<(f64, f64)>>,
 parts: Vec<Function>,
 bounds: Vec<f64>,
 encode: Vec<(f64, f64)>,
 }
pub(super) fn parse(doc: &Document, resolved: &Obj, kind: i64) -> Result<Extended, Error>
[impl Extended] pub(super) fn inputs(&self) -> usize
[impl Extended] pub(super) fn outputs(&self) -> usize
[impl Extended] pub(super) fn eval(&self, input: &[f64], output: &mut [f64]) -> Result<(), Error>
```


---

## Unit function-type4-static (1922 prod, 463 test, hard)

Files: src/function.rs:934-1968, src/function/program.rs, src/function/bounds.rs

Depends on: src/function (Value, Op, Instr, from function-interp), src/error.rs

Lexer + recursive parser to jump bytecode, abstract interpreter (analyze), faster segmented parser, interval bound.
- Program {forms: Vec<Vec<Instr>>, segments: Vec<u32>}: identical segments are deduplicated. Two parsers (brace splitting with a custom WordHasher HashMap<&[u8],Option<u32>> and a SWAR `next_special` over 8 bytes; fallback lexer) must produce the same program. MAX_SOURCE_BYTES 64<<20.
- parse_number: integer overflow becomes Real; uses str.parse::<f64>() which is correctly rounded. Verify std.num.parse_f64 is correctly rounded on long decimals and exponents, or the constants differ in the last bit.
- analyze(inputs, outputs): abstract stack types, SUMMARIES_PER_FORM 4. Whether it returns Err decides whether a shading draws at all, so error/acceptance must match exactly, including its limits.
- bounds.rs: interval Jet {lo,hi,d1,d2}, LARGEST 1e9, MOST_INSTRUCTIONS 4096, uses fn(f64)->f64 pointers and fold(INFINITY, f64::min). `bend_bound` feeds render/fast/shade_smooth.rs, so it changes pixels. `executed` field is test-only.
Proof: program inline tests, bounds_tests.rs, bounds_random_tests.rs; property test: both parsers agree; differential on bend_bound bits for random programs.

Signatures:

```rust
// -- function.rs:934-1968
[impl Program] pub(crate) fn analyze(&self, inputs: usize, outputs: usize) -> Result<usize, Error>
// -- function/program.rs
[impl Program] pub(crate) fn parse(bytes: &[u8]) -> Result<Self, Error>
[impl Program] pub(crate) fn segment(&self, index: usize) -> &[Instr]
[impl Program] pub(crate) fn segment_count(&self) -> usize
[impl Program] pub(crate) fn segment_form(&self, index: usize) -> u32
[impl Program] pub(crate) fn instr_count(&self) -> usize
[impl Program] pub(crate) fn flat_range(&self, range: std::ops::Range<usize>) -> Vec<Instr>
// -- function/bounds.rs
pub(crate) struct Axis { pub lo: f64, pub hi: f64, pub slope: f64, }
[impl Function] pub(crate) fn bend_bound(&self, inputs: &[Axis; 2]) -> Option<f64>
```


---

## Unit function-rounds (1249 prod, 683 test, hard)

Files: src/function/rounds.rs, src/function/rounds/stages.rs, src/function/rounds/symbolic.rs, src/function/rounds/table.rs

Depends on: src/function (Function, Program), src/function/batch (caller: BatchFunction), src/sys.rs (ROUND_LANES, modular_rounds, mask_rounds, general_rounds, MaskRound, GeneralRound, squares_only, threads::scoped, metal Gpu/GpuStage/GpuKernel)

Special case for "cipher-like" Type 4 functions (integer rounds over a cell grid). Exact integer arithmetic; results must equal the interpreter.
- recognize(): Type4, 2 inputs, 3 outputs, domain inside [0, 2^24). LIMIT 1<<24, MIN_ROUNDS 64, MIN_RUN 32, MAX_CELLS 1<<22, MIN_WORK 1<<31 (GPU). The non-settled tail runs through run_code and colors are `v as f32`.
- precompute(pixels, threads) fills a OnceLock<table::States>: Mutex queue of split &mut slices, Gate(Mutex<bool>+Condvar), `Drop` guard Opener(Arc<Gate>), mpsc, a detached thread compiling the Metal pipeline, AtomicUsize progress. Env TESEO_GPU=0 disables the GPU.
- Blood: GPU and threads are optional accelerators. A scalar port of stages is byte identical; port that first, decide on SIMD/GPU later (performance only).
Proof: rounds/tests.rs, rounds/mixed_tests.rs, table inline test with fault injection; compare eval_flat with Function::eval over whole cell grids.

Signatures:

```rust
// -- function/rounds.rs
pub(crate) struct Rounds {
 stages: Vec<Stage>,
 count: usize,
 start: [usize; 2],
 domain: [(f64, f64); 2],
 exit: Vec<Exit>,
 tail: Arc<[Instr]>,
 range: Vec<(f64, f64)>,
 states: OnceLock<table::States>,
 fault: Option<table::Fault>,
 }
[impl Rounds] pub(crate) fn recognize(function: &Function) -> Option<Self>
[impl Rounds] pub(crate) fn eval_flat(&self, flat: &[f64], out: &mut [Option<[f32; 3]>])
// -- function/rounds/stages.rs
pub(super) enum Stage {
 Modular {
 table: Vec<[i32; 4]>,
 inverses: Vec<i32>,
 exact: bool,
 shift: [i32; 2],
 },
 Mask(Vec<sys::MaskRound>),
 General(Vec<sys::GeneralRound>),
 }
pub(super) fn build(rounds: &[Round], top: i64) -> Vec<Stage>
[impl Stage] pub(super) fn run(&self, a: &mut [i32], b: &mut [i32])
[impl Stage] pub(super) fn pending(&self) -> Option<([i32; 2], [i32; 2])>
[impl Stage] pub(super) fn settle(&self, a: i32, b: i32) -> (i32, i32)
[impl Stage] pub(super) fn settle_all(&self, a: &mut [i32], b: &mut [i32])
// -- function/rounds/symbolic.rs
pub(super) enum Mix { Add, Xor, Or, }
pub(super) enum Rest { Modulo(i64), Mask(i64), }
[impl Rest] pub(super) fn max(self) -> i64
pub(super) enum Exit { First, Second, Constant(i32), }
pub(super) struct Round {
 pub(super) x: u32,
 pub(super) y: u32,
 pub(super) a: i64,
 pub(super) c: i64,
 pub(super) k: i64,
 pub(super) mix: Mix,
 pub(super) rest: Rest,
 }
pub(super) struct Machine {
 stack: Vec<Sym>,
 max: Vec<i64>,
 pub(super) inputs: [Option<u32>; 2],
 limits: [i64; 2],
 pub(super) rounds: Vec<Round>,
 }
[impl Machine] pub(super) fn new(limits: [i64; 2]) -> Self
[impl Machine] pub(super) fn step(&mut self, instr: Instr) -> Option<()>
[impl Machine] pub(super) fn exit(&self) -> Option<Vec<Exit>>
// -- function/rounds/table.rs
pub(super) enum Fault { Open, Run, }
pub(super) struct States { low: [i32; 2], width: usize, a: Vec<i32>, b: Vec<i32>, }
[impl States] pub(super) fn get(&self, a: i32, b: i32) -> (i32, i32)
[impl Rounds] pub(crate) fn precompute(&self, pixels: usize, threads: usize)
pub(super) fn gpu_stages(stages: &[Stage]) -> Option<Vec<GpuStage>>
```


---

## Unit function-batch-compile-front (1812 prod, 0 test, hard)

Files: src/function/batch/compile.rs:1-438 + 735-1016 + 1819-2591, src/function/canon.rs

Depends on: src/function (Program, Op, Value), unit function-batch-compile-loops (compile_type4, OuterCompiler call into this)

IR types, hashing, template interning, the symbolic stack-to-SSA builder with constant folding, and canonicalisation.
- Ty{Int,Real,Bool,Num}; Operand{Slot(u32),Node(u32)}; IrOp equality compares ConstReal by bits. MAX_NEST 256, MAX_CODE 100_000, STACK_LIMIT 256.
- TemplateBuilder: copy/index/roll/exch/dup/pop disappear; hash-consing with a guard rule; constant folding (fold_unary); x-c -> x+(-c), x-0 -> x+(-0.0); commutative operands ordered by val_order_key; Gt/Ge rewritten as swapped Lt/Le; int constants promoted to real. Signed zero is the trap: zero_sign_unused decides `exact_zero`.
- canon.rs: value numbering graph, HashMap<u64,Vec<u32>>, std DefaultHasher (SipHash, keys 0,0) feeds rank()/sort_by_key(hash_of) and so decides commutative operand order. Either reimplement SipHash-1-3 with Rust's Hasher write sequence or show order cannot change results (addition/multiplication are commutative bit for bit except NaN payloads; NaNs are flagged and recomputed). Traversal is deliberately non-recursive.
- Interning: custom two-word hash of the code (h1 wrapping_mul FNV-like, h2) then signature Vec<u64> in a HashMap.
- `compile()` returns Err(Unsupported) to fall back to the interpreter; compiling more or fewer functions changes speed, not bytes.
Proof: no isolated tests; batch/tests.rs compares batch vs scalar with each Options flag off. Add an IR dumper to diff templates.

Signatures:

```rust
// -- function/batch/compile.rs:1-438
pub(crate) enum Ty { Int, Real, Bool, Num, }
pub(crate) enum Operand { Slot(u32), Node(u32), }
pub(crate) struct IrNode { pub op: IrOp, pub ty: Ty, pub guard: Option<Operand>, pub can_error: bool, }
pub(crate) enum IrOp {
 ConstInt(i32),
 ConstReal(f64),
 ConstBool(bool),
 Unary(Op, Operand),
 Binary(Op, Operand, Operand),
 Fused {
 outer: Op,
 inner: Op,
 inner_a: Operand,
 inner_b: Operand,
 other: Operand,
 inner_left: bool,
 },
 Fused3 {
 outer: Op,
 mid: Op,
 inner: Op,
 x: Operand,
 y: Operand,
 mid_other: Operand,
 outer_other: Operand,
 },
 Select {
 cond: Operand,
 then_v: Operand,
 else_v: Operand,
 },
 }
pub(crate) struct FixedMeta { pub cond: Operand, pub continue_outs: Vec<Operand>, }
pub(crate) struct Template {
 pub input_types: Vec<Ty>,
 pub output_types: Vec<Ty>,
 pub outputs: Vec<Operand>,
 pub nodes: Vec<IrNode>,
 pub fixed: Option<FixedMeta>,
 }
pub(crate) struct Counter { pub slot: u32, pub delta: i32, }
pub(crate) struct CycleInfo { pub q_slots: Vec<u32>, pub counters: Vec<Counter>, }
pub(crate) struct LoopBody {
 pub count: u32,
 pub input_types: Vec<Ty>,
 pub outputs: Vec<Operand>,
 pub nodes: Vec<IrNode>,
 pub fixed_cond: Option<Operand>,
 pub exec_nodes: Vec<u32>,
 pub continue_outputs: Vec<Operand>,
 pub cycle: Option<CycleInfo>,
 pub mandelbrot: bool,
 pub trap: Option<Trap>,
 pub kernel: Option<Arc<Kernel>>,
 }
pub(crate) struct MandelbrotPlan {
 pub threshold: u32,
 pub scale: f64,
 pub offsets: [f64; 3],
 pub domain: Vec<(f64, f64)>,
 pub range: Vec<(f64, f64)>,
 }
pub(crate) enum OuterOp {
 Node {
 dest: u32,
 op: IrOp,
 guard: Option<Operand>,
 },
 Loop {
 dest: u32,
 input_vars: Vec<u32>,
 body: LoopBody,
 },
 Trapped {
 dest: u32,
 input_vars: Vec<u32>,
 plan: TrapPlan,
 },
 }
pub(crate) struct Compiled {
 pub inputs: usize,
 pub outputs: usize,
 pub domain: Vec<(f64, f64)>,
 pub range: Vec<(f64, f64)>,
 pub vars: Vec<Ty>,
 pub ops: Vec<OuterOp>,
 pub output_vars: Vec<u32>,
 pub mandelbrot: Option<MandelbrotPlan>,
 }
[impl Compiled] pub(crate) fn is_escape_iteration(&self) -> bool
[impl Compiled] pub(crate) fn is_costly(&self) -> bool
pub(crate) struct Unsupported;
pub(crate) fn op_can_error(op: &IrOp) -> bool
pub(crate) struct Options {
 pub symbolic: bool,
 pub rolling: bool,
 pub fixed_point: bool,
 pub cycles: bool,
 pub fuse: bool,
 }
// -- function/canon.rs
pub(crate) fn canonicalize(t: Template, exact_zero: bool) -> Template
```


---

## Unit function-batch-compile-loops (1648 prod, 0 test, hard)

Files: src/function/batch/compile.rs:439-734 + 1017-1818 + 2592-3141

Depends on: unit function-batch-compile-front, src/function/batch/iterate.rs (Kernel::build), src/function/batch/trap.rs (match_body, fuse_loops, mark_dead_state)

Entry compile(), rolling detection and control tree, op fusion, loop body analysis, cycle analysis, Mandelbrot recognition, outer compiler.
- Pipeline: segment templates (cache by form + input types) -> rolling (period 1..=8, count >= 2, types stable) -> parse_items control tree -> per step template -> make_loop_body (mandelbrot match, trap match, general kernel BEFORE fusion, fuse_template 2/3-op chains preserving operation order, cycle analysis, exec_nodes) -> prepare_traps -> detect_mandelbrot_plan. KERNEL_LAPS 32, ESCAPE_LAPS 64.
- Options{symbolic,rolling,fixed_point,cycles,fuse} all true by default; used by tests as the differential switch.
- MandelbrotPlan{threshold:u32, scale:f64, offsets:[f64;3], domain, range} is consumed by render/fast/mandelbrot.rs, which calls compile::compile directly. A false positive or negative here CHANGES PIXELS (different renderer), so the matcher must accept exactly the same set of programs; it uses wrapping integer folding on OExpr.
- Recursive TExpr/OExpr with Box: arena + indices.
Proof: batch/tests.rs; compare recognition booleans (is_escape_iteration, is_cell_cipher, is_costly, mandelbrot_plan) for every Type 4 in the corpora, since plan.rs branches on them.

Signatures:

```rust
// -- function/batch/compile.rs:439-734
pub(crate) fn compile(function: &Function, options: Options) -> Result<Compiled, Unsupported>
// -- function/batch/compile.rs:1017-1818
pub(super) fn match_template_mandelbrot(template: &Template, fixed: &FixedMeta) -> bool
```


---

## Unit function-batch-exec (1680 prod, 1614 test, hard)

Files: src/function/batch/eval.rs, src/function/batch/mod.rs

Depends on: units function-batch-compile-*, src/function/batch/{kernels,iterate,trap}, src/function/rounds

External API of the batch engine: Function::batch()/batch_fast(), BatchFunction::{eval_points, eval_flat, precompute, is_*}. Callers: shading.rs, render/fast/{plan,mandelbrot,shade_smooth,memo/*}.
- CORE INVARIANT: results bit identical to Function::eval followed by `as f32`. Any doubtful lane (non-finite, int overflow, error, data-dependent type, -0.0 on Num mul/neg) is flagged and recomputed by scalar_point. Order: rounds -> compiled -> scalar. Short input slices read as NaN -> None. Length asserts.
- batch_fast is the exception: trig goes through sys::sin_block/cos_block, a few ULP off libm, used by render/fast/memo/pyramid/render.rs.
- CHUNK 512, COSTLY_CHUNK 4096, CHUNK_BYTES 8<<20; chunk_len 0 means point by point. LaneBuf enum of boxed [_;128]; split_at_mut for dest/src aliasing; LoopRun with per-lane refill, Brent cycle detection (power doubling, saturating_mul), bit equality, counter skipping with i32 range check, swap_continue pointer swap; scalar mandelbrot path with cardioid/bulb shortcut, threshold 2.0e-12, flags lane when new_i == 0.0. ChunkPoints implements iterate::Points (bools as all-ones f64 bits); trap::run takes FnMut closures (pass literals inline, or restructure as a state struct).
Proof: batch/tests.rs (1614). Differential: random Type 4 programs, batch vs scalar, bits.

Signatures:

```rust
// -- function/batch/eval.rs
pub(super) fn chunk_len(compiled: &Compiled) -> usize
pub(crate) fn scalar_point(function: &Function, input: &[f64], scratch: &mut [f64]) -> Option<[f32; 3]>
pub(crate) fn eval_compiled(compiled: &Compiled, function: &Function, flat: &[f64], out: &mut [Option<[f32; 3]>], fast_trig: bool)
// -- function/batch/mod.rs
pub struct BatchFunction {
 function: Function,
 compiled: Option<Compiled>,
 rounds: Option<Rounds>,
 fast_trig: bool,
 }
[impl Function] pub fn batch(&self) -> BatchFunction
[impl Function] pub fn batch_fast(&self) -> BatchFunction
[impl BatchFunction] pub(crate) fn input_count(&self) -> usize
[impl BatchFunction] pub(crate) fn is_cell_cipher(&self) -> bool
[impl BatchFunction] pub(crate) fn is_escape_iteration(&self) -> bool
[impl BatchFunction] pub(crate) fn is_costly(&self) -> bool
[impl BatchFunction] pub(crate) fn precompute(&self, pixels: usize, threads: usize)
[impl BatchFunction] pub(crate) fn mandelbrot_plan(&self) -> Option<&MandelbrotPlan>
[impl BatchFunction] pub fn eval_points(&self, inputs: &[&[f64]], out: &mut [Option<[f32; 3]>])
[impl BatchFunction] pub(crate) fn eval_flat(&self, flat: &[f64], out: &mut [Option<[f32; 3]>])
```


---

## Unit function-batch-kernels (1855 prod, 192 test, medium)

Files: src/function/batch/kernels.rs, src/function/batch/iterate.rs

Depends on: src/function (Op), unit function-batch-compile-front (IrNode, IrOp, Operand, Ty), src/sys.rs (sin_block, cos_block)

Lane kernels over 128-element arrays, and a 64-wide register VM for loop bodies.
- kernels: `unary/binary/fused/fused3<const RISKY: bool>` (27 op triples), select, trig_fast; enums Src<'a>/Dst<'a> borrow arrays; heavily macro generated (mark_bad!, bin_f64!, fused3_loop! ...). Blood has no macro facility that I found: generate the source with a script. Int ops wrapping_* with i64 overflow flag; idiv/mod guard 0 and MIN/-1; atan in degrees: atan2(y,x).to_degrees(), +360 if < 0, >= 360 or == 0 -> 0. No fused multiply-add.
- trig_fast calls sys::sin_block/cos_block on a full 128 block: NEON minimax polynomials (separate vmulq/vaddq, sys.rs ~600-840) applied to PAIRS (0,1),(2,3)...; if either lane of a pair is non-finite or |x| > 1e6 both use libm. So the value of one lane depends on its pair partner: keep the pairing and the fallback. sys.rs is outside this area but must be ported bit exactly; non-aarch64 builds use libm (platform-dependent output).
- iterate: WIDTH 64, GROUP 8, BLOCK_STEPS 8, MIN_WINDOW 16, MAX_INSTS 1024, MAX_SLOTS 32; masks as f64 bit patterns; Vec<Box<[f64;64]>> swapped by pointer; snapshot schedule next = done + max(done/4,16); retire swaps the last lane. `run<P: Points>` is generic over a trait; `map/zip` take `impl Fn` (second-class closures are fine if inlined; else opcode dispatch).
Proof: iterate_tests.rs, batch/tests.rs; exhaustive per-op test on special values (NaN, +-inf, +-0, i32::MIN/MAX, subnormals).

Signatures:

```rust
// -- function/batch/kernels.rs
pub(crate) const BLOCK: usize = 128;
pub(crate) type ArrI32 = [i32; BLOCK];
pub(crate) type ArrF64 = [f64; BLOCK];
pub(crate) type ArrBool = [bool; BLOCK];
pub(crate) enum Src<'a> { I32(&'a ArrI32), F64(&'a ArrF64), Bool(&'a ArrBool), }
pub(crate) enum Dst<'a> { I32(&'a mut ArrI32), F64(&'a mut ArrF64), Bool(&'a mut ArrBool), }
pub(crate) fn unary<const RISKY: bool>(op: Op, a: Src<'_>, out: Dst<'_>, bad: Option<&mut ArrBool>, guard: Option<&ArrBool>)
pub(crate) fn binary<const RISKY: bool>(op: Op, a: Src<'_>, b: Src<'_>, out: Dst<'_>, bad: Option<&mut ArrBool>, guard: Option<&ArrBool>)
pub(crate) fn select(cond: Src<'_>, a: Src<'_>, b: Src<'_>, out: Dst<'_>)
pub(crate) fn fused<const RISKY: bool>(outer: Op, inner: Op, ia: Src<'_>, ib: Src<'_>, other: Src<'_>, inner_left: bool, out: Dst<'_>, bad: Option<&mut ArrBool>, guard: Option<&ArrBool>)
pub(crate) fn fused3<const RISKY: bool>(outer: Op, mid: Op, inner: Op, x: Src<'_>, y: Src<'_>, z: Src<'_>, w: Src<'_>, out: Dst<'_>, bad: Option<&mut ArrBool>, guard: Option<&ArrBool>)
pub(crate) fn trig_fast(is_sin: bool, a: Src<'_>, o: Dst<'_>, bad: Option<&mut ArrBool>, guard: Option<&ArrBool>)
// -- function/batch/iterate.rs
pub(super) const WIDTH: usize = 64;
pub(super) enum Role { Fixed, Core, Counter, }
pub(crate) struct Kernel {
 roles: Vec<Role>,
 types: Vec<Ty>,
 consts: Vec<(usize, f64)>,
 code: Vec<Inst>,
 next: Vec<(usize, usize)>,
 regs: usize,
 }
[impl Kernel] pub(super) fn build(types: &[Ty], outputs: &[Operand], nodes: &[IrNode], zero_unseen: bool) -> Option<Self>
[impl Kernel] pub(super) fn has_condition(&self) -> bool
[impl Kernel] pub(super) fn role(&self, slot: usize) -> Role
pub(super) trait Points {
 fn next_point(&mut self) -> Option<usize>;;
 fn load(&self, point: usize, slot: usize) -> f64;;
 fn store(&mut self, point: usize, slot: usize, value: f64);;
 fn fail(&mut self, point: usize);;
}
pub(super) fn run(kernel: &Kernel, count: u32, points: &mut impl Points)
```


---

## Unit function-batch-trap (1079 prod, 228 test, hard)

Files: src/function/batch/trap.rs, src/function/batch/trap_cycle.rs

Depends on: unit function-batch-compile-front (Template, IrOp, OuterOp, FixedMeta), src/function/batch/compile.rs (match_template_mandelbrot)

Accelerator for Mandelbrot with an orbit trap (`sin(a*zx)*sin(b*zy) > u then zx = r`, |r| >= 2).
- WIDTH 8, BLOCK_STEPS 32, MARGIN_DEGREES 0.5, ANGLE_LIMIT 1e9, STATE_LIMIT 16. Uses asin().to_degrees(), round_ties_even, bitmask select, const generic run_pass<const TRAPPING>, std::iter::from_fn.
- Certificates of attracting cycles (only when zx/zy are not observable): MAX_PERIOD 8, ROUNDING 1e-14, SLOPE_LIMIT 0.999, MIN_RADIUS 1e-9, MARGIN 1e-9, ANGLE_SLACK 1e-6, CLOSE 1e-2, ANGLE_SPAN 30, PRECHECK 1e-6; 8 Newton iterations; polynomial sine bounds; powi. A certificate that is wrong by one ULP changes the iteration counter, so copy formulas and operation order literally.
- A correct port of the plain interpreter path already gives the right bytes; this unit is speed only and can be last.
Proof: batch/trap_tests.rs; compare with plain iteration on random c grids.

Signatures:

```rust
// -- function/batch/trap.rs
pub(crate) struct Trap {
 pub(super) factor_x: f64,
 pub(super) factor_y: f64,
 pub(super) threshold: f64,
 target: f64,
 unit_x: f64,
 unit_y: f64,
 safe_turns: f64,
 }
pub(crate) struct TrapPlan { plain: u32, trapped: u32, trap: Trap, state_dead: bool, }
[impl TrapPlan] pub(super) fn laps(&self) -> u32
pub(super) fn match_body(template: &Template) -> Option<Trap>
pub(super) fn fuse_loops(ops: &mut Vec<OuterOp>)
pub(super) fn mark_dead_state(ops: &mut [OuterOp], vars: usize, output_vars: &[u32])
pub(crate) struct State { pub cx: f64, pub cy: f64, pub n: i32, pub zx: f64, pub zy: f64, }
pub(super) fn run(plan: &TrapPlan, mut next: impl FnMut() -> Option<(usize, State)>, mut done: impl FnMut(usize, State))
[impl TrapPlan] pub(super) fn accepts(&self, s: &State) -> bool
// -- function/batch/trap_cycle.rs
pub(super) const MAX_PERIOD: usize = 8;
pub(super) struct Cycle {
 pub period: usize,
 x: [f64; MAX_PERIOD],
 y: [f64; MAX_PERIOD],
 r2: [f64; MAX_PERIOD],
 fires: [bool; MAX_PERIOD],
 slope: f64,
 residual: f64,
 }
pub(super) struct Inside { pub phase: usize, }
[impl Cycle] pub(super) fn locate(&self, zx: f64, zy: f64) -> Option<Inside>
[impl Cycle] pub(super) fn steps_to_fire(&self, phase: usize) -> Option<usize>
[impl Cycle] pub(super) fn reaches_disk(&self, distance: f64, steps: u32) -> bool
[impl Cycle] pub(super) fn center(&self, phase: usize) -> (f64, f64)
pub(super) fn fixed_point_cycle(trap: &Trap, cx: f64, cy: f64) -> Option<Cycle>
pub(super) fn find_cycle(trap: &Trap, cx: f64, cy: f64, z: (f64, f64)) -> Option<Cycle>
```


---

## Unit shading-parse (1564 prod, 913 test, medium)

Files: src/shading.rs, src/shading/axial.rs, src/shading/freeform.rs, src/shading/tessellate.rs

Depends on: unit shading-store (MeshVertices, VertexTables, CompactBuilder, thin), src/function (Function, BatchFunction), src/document.rs, src/syntax.rs, src/filters.rs (Cap), src/flate (inflate_chunks_bounded, inflate_parallel, Decoder, clear_pools), src/sys.rs (Advice), src/geom (Matrix, Point, Rect), src/error.rs

`Shading`/`ShadingKind` are used by scene.rs, content/*, render/exact and render/fast (mandelbrot, shade, shade_smooth, mesh, memo).
- Only DeviceRGB and DeviceGray. Exact error variant, string and check order matter. Type 5 requires bits per vertex multiple of 8 (verified by tests).
- decode_value = lo + raw*(hi-lo)/max (that order); byte_color = floor(clamp(0,1)*255 + 0.5). radial_parameter: quadratic a,b,c, discriminant >= -1e-12*scale clamps to 0, q = -0.5*(b +- sd), take the largest valid s. axial: s = ((px-x0)*dx + (py-y0)*dy)/len, t = d0 + clamp(s)*(d1-d0).
- Type 5 load: fast path for 16/8/3 plain Flate: flate::inflate_chunks_bounded(raw, Some(estimate), 12<<20, |off, bytes|) feeds CompactBuilder from several threads, then flate::clear_pools and source().advise(DontNeed); fallbacks inflate_parallel, or the thinned path through flate::Decoder (std::io::Read) / stream_data_vec with Cap::truncated. Which store is chosen never changes vertex values: a first port may always use Packed or Decoded.
- freeform (types 4,6,7): MAX_TRIANGLES 1<<20, MAX_PATCHES 1<<17; bit reader aligned to a byte per vertex/patch; truncated stream keeps what was read; flags 0/1/2/3, shared side (3*side+k)%12; non-finite f32 point stops.
- tessellate: Strips<F> turns triangles into a 2-column lattice with degenerate joins (last,last,row0,row0). FLATNESS 4000, MAX_DIVISIONS 64, TRIANGLE_BUDGET 1<<20; Bernstein accumulation order i then j (wu*wv*grid); fill_coons_interior formula order; f64 hypot and isqrt; colors via function.eval (errors propagate).
- Shape: trait-free but uses closures returning closures and `Strips<F>` generic over the function holder.
Proof: src/shading/tests.rs (913); compare parsed vertex arrays (x,y bits and colors) and color_at on a grid.

Signatures:

```rust
// -- shading.rs
pub struct MeshVertex { pub x: f32, pub y: f32, pub color: [u8; 3], }
pub enum ShadingKind {
 FunctionBased {
 domain: [f64; 4],
 matrix: Matrix,
 function: Arc<Function>,
 },
 Axial {
 coords: [f64; 4],
 domain: [f64; 2],
 function: Arc<Function>,
 extend: [bool; 2],
 },
 Radial {
 coords: [f64; 6],
 domain: [f64; 2],
 function: Arc<Function>,
 extend: [bool; 2],
 },
 LatticeMesh {
 columns: u32,
 rows: u32,
 vertices: MeshVertices,
 },
 }
pub struct Shading { pub kind: ShadingKind, pub background: Option<[f32; 3]>, pub bbox: Option<Rect>, }
[impl Shading] pub fn parse(doc: &Document, obj: &Obj) -> Result<Shading, Error>
[impl Shading] pub(crate) fn parse_within(doc: &Document, obj: &Obj, room: usize) -> Result<Shading, Error>
[impl Shading] pub fn color_at(&self, p: Point) -> Option<[f32; 3]>
[impl Shading] pub fn colors_at(&self, batch: &BatchFunction, points: &[Point], out: &mut [Option<[f32; 3]>])
pub(crate) struct MeshParams {
 pub bits_per_coordinate: u32,
 pub bits_per_component: u32,
 pub components: usize,
 pub decode: Vec<(f64, f64)>,
 pub vertices_per_row: u32,
 }
pub(crate) struct LatticeMesh { pub columns: u32, pub rows: u32, pub vertices: MeshVertices, }
[impl LatticeMesh] pub(crate) fn decode(bytes: &[u8], params: &MeshParams) -> Result<Self, Error>
// -- shading/axial.rs
pub(super) fn parse(doc: &Document, dict: &Dict, cs: ColorSpace) -> Result<ShadingKind, Error>
pub(super) fn parameter(p: Point, coords: [f64; 4], domain: [f64; 2], extend: [bool; 2]) -> Option<f64>
// -- shading/freeform.rs
pub(super) fn parse(doc: &Document, resolved: &Obj, dict: &Dict, shading_type: i64, cs: ColorSpace) -> Result<ShadingKind, Error>
// -- shading/tessellate.rs
pub(super) struct Vertex { pub point: Point, pub color: [f64; 3], }
pub(super) struct Patch { pub grid: [[Point; 4]; 4], pub corners: [[[f64; 3]; 2]; 2], }
pub(super) struct Strips<F> {
 vertices: Vec<MeshVertex>,
 gray: bool,
 function: Option<F>,
 parameter_span: f64,
 }
[impl Strips<Arc<Function>>] pub(super) fn new(gray: bool, function: Option<Arc<Function>>, decode: &[(f64, f64)]) -> Self
[impl Strips<Arc<Function>>] pub(super) fn triangles(&mut self, triangles: &[[Vertex; 3]]) -> Result<(), Error>
[impl Strips<Arc<Function>>] pub(super) fn patches(&mut self, patches: &[Patch]) -> Result<(), Error>
[impl Strips<Arc<Function>>] pub(super) fn into_mesh(mut self) -> Result<ShadingKind, Error>
pub(super) fn fill_coons_interior(g: &mut [[Point; 4]; 4])
```


---

## Unit shading-store (1246 prod, 697 test, medium)

Files: src/shading/vertices.rs, src/shading/compact.rs, src/shading/span_code.rs, src/shading/thin.rs

Depends on: src/shading (MeshVertex, byte_color, decode_value), src/geom (Rect), src/error.rs

Consumers: render/fast/mesh/{accel,geometry,mod,vertex_cache}.rs and render/exact/geometry/mesh.rs, which use CompactVertices internals (groups, spans, extents), so the layout is part of the interface, not an implementation detail.
- MeshVertices {Decoded(Vec<MeshVertex>), Packed(PackedVertices), Compact(CompactVertices)}; get() is identical across stores. PACKED_VERTEX_BYTES 7. VertexTables: two [f32;65536] coordinate tables plus three [u8;256] (built from a closure). bounds() folds f32 min/max.
- `trait VertexSource: Sync { vertex_count, vertex }` for [MeshVertex], Vec, MeshVertices, [MeshVertex;N]; render code is generic over it.
- Compact: SPAN 8, GROUP_SPANS 4, GROUP_CELLS 32, SLAB_ROWS 64; per slab endpoints, residuals Vec<u16>, overflow bitmap and sorted overflows, extents. Residual packing 5 bits x (offset 16), 5 y, 2 per channel (offset 2); arithmetic shift >>3 on negative ints. finish() returns None if >10% of spans overflow or cols < 9.
- Concurrency: CompactBuilder uses Mutex<Vec<Option<Arc<Mutex<Slab>>>>> and Mutex<boundaries>, push_chunk from many threads in any order; boundaries merged after sort_by_key; finish uses Arc::try_unwrap.
- thin: MAX_PAGE_VERTICES 1<<25, MOST_THINNED 1<<21, LEAST_THINNED 1<<16, MAX_COLUMNS 1<<22; power-of-two row/column decimation chosen by binary_search halving; reads from `impl Read`. Thinning changes pixels: keep `budget(room)` exact.
Proof: compact and thin inline tests, shading/mesh_tests.rs; round trip random lattices through Compact and compare with Packed.

Signatures:

```rust
// -- shading/vertices.rs
pub const PACKED_VERTEX_BYTES: usize = 7;
pub enum MeshVertices { Decoded(Vec<MeshVertex>), Packed(PackedVertices), Compact(CompactVertices), }
[impl MeshVertices] pub fn len(&self) -> usize
[impl MeshVertices] pub fn is_empty(&self) -> bool
[impl MeshVertices] pub fn get(&self, index: usize) -> MeshVertex
[impl MeshVertices] pub fn iter(&self) -> impl Iterator<Item = MeshVertex> + '_
[impl MeshVertices] pub fn to_vec(&self) -> Vec<MeshVertex>
[impl MeshVertices] pub fn bounds(&self) -> Option<Rect>
pub type CoordTable = Box<[f32; 65536]>;
pub fn coord_table(f: impl Fn(u16) -> f32) -> CoordTable
pub struct VertexTables {
 pub x: CoordTable,
 pub y: CoordTable,
 pub r: [u8; 256],
 pub g: [u8; 256],
 pub b: [u8; 256],
 }
[impl VertexTables] pub(crate) fn new(dec: &[(f64, f64)]) -> Self
[impl VertexTables] pub fn vertex(&self, raw: &[u8; PACKED_VERTEX_BYTES]) -> MeshVertex
pub fn raw_xy(raw: &[u8; PACKED_VERTEX_BYTES]) -> (u16, u16)
pub struct PackedVertices { bytes: Arc<Vec<u8>>, tables: Arc<VertexTables>, }
[impl PackedVertices] pub(crate) fn new(bytes: Vec<u8>, tables: VertexTables) -> Self
[impl PackedVertices] pub fn len(&self) -> usize
[impl PackedVertices] pub fn is_empty(&self) -> bool
[impl PackedVertices] pub fn raw(&self) -> &[[u8; PACKED_VERTEX_BYTES]]
[impl PackedVertices] pub fn tables(&self) -> &VertexTables
[impl PackedVertices] pub fn get(&self, index: usize) -> MeshVertex
[impl PackedVertices] pub(super) fn bounds(&self) -> Option<[f32; 4]>
pub trait VertexSource: Sync {
 fn vertex_count(&self) -> usize;;
 fn vertex(&self, index: usize) -> MeshVertex;;
}
// -- shading/compact.rs
pub const SPAN: usize = 8;
pub const GROUP_CELLS: usize = GROUP_SPANS * SPAN;
pub struct CompactVertices { inner: Arc<CompactInner>, tables: Arc<VertexTables>, }
[impl CompactVertices] pub fn cols(&self) -> usize
[impl CompactVertices] pub fn len(&self) -> usize
[impl CompactVertices] pub fn is_empty(&self) -> bool
[impl CompactVertices] pub fn tables(&self) -> &VertexTables
[impl CompactVertices] pub fn raw_xy_at(&self, index: usize) -> (u16, u16)
[impl CompactVertices] pub fn raw_xy_rc(&self, row: usize, col: usize) -> (u16, u16)
[impl CompactVertices] pub fn group_extent(&self, row: usize, group: usize) -> [u16; 4]
[impl CompactVertices] pub fn decode_span_xy(&self, row: usize, span_in_row: usize, out: &mut [(u16, u16); SPAN + 1])
[impl CompactVertices] pub fn decode_row_xy_f32(&self, row: usize, mut col0: usize, xt: &[f32; 65536], yt: &[f32; 65536], out: &mut [[f32; 2]])
[impl CompactVertices] pub fn get_rc(&self, row: usize, col: usize) -> MeshVertex
[impl CompactVertices] pub fn get_pair_rc(&self, row: usize, col: usize) -> (MeshVertex, MeshVertex)
[impl CompactVertices] pub fn get(&self, index: usize) -> MeshVertex
[impl CompactVertices] pub(crate) fn bounds(&self) -> Option<[f32; 4]>
[impl CompactVertices] pub(crate) fn heap_bytes(&self) -> usize
[impl VertexTables] pub fn from_raw(&self, x: u16, y: u16, r: u8, g: u8, b: u8) -> MeshVertex
pub(crate) struct CompactBuilder {
 cols: usize,
 row_bytes: usize,
 spans_per_row: usize,
 endpoints_per_row: usize,
 slabs: Mutex<Vec<Option<Arc<Mutex<Slab>>>>>,
 boundaries: Mutex<Vec<(u64, Vec<u8>)>>,
 }
[impl CompactBuilder] pub(crate) fn new(cols: usize) -> Self
[impl CompactBuilder] pub(crate) fn push_chunk(&self, offset: u64, bytes: &[u8])
[impl CompactBuilder] pub(crate) fn finish(self, total_bytes: usize, rows: usize, tables: VertexTables) -> Result<Option<CompactVertices>, crate::error::Error>
// -- shading/span_code.rs
pub(super) fn encode_span(src: &[u8; POINTS * PACKED_VERTEX_BYTES]) -> (Option<[u16; LANES - 1]>, [u16; 4])
// -- shading/thin.rs
pub(crate) const MAX_PAGE_VERTICES: usize = 1 << 25;
pub(super) const LEAST_THINNED: usize = 1 << 16;
pub(super) fn budget(room: usize) -> usize
pub(super) fn thin(mut reader: impl Read, (width, size): (usize, usize), most: usize) -> Result<(Vec<u8>, usize), Error>
```


---

## Unit pliego-es (2323 prod, 877 test, medium)

Files: pliego/es/src/lib.rs, pliego/es/src/input.rs, pliego/es/src/jpeg_out.rs, pliego/es/src/pdf_out.rs, pliego/es/src/report.rs, pliego/src/main.rs, pliego/es/examples/ida_y_vuelta.rs

Depends on: teseo (document, pages::PageTree, content::build_scene, render::render, view, scene::{Op,ImageData}, jpeg::Decoder, image::Image), pliego/motor public API (main.rs)

- input: Input::open/from_bytes detects Pdf/Jpeg/Ppm by content; MAX_PIXELS 400e6; a PDF page that is a single full-page image is taken directly, otherwise rendered; EXIF orientation parsing; CMYK multiply (a*b+127)/255.
- jpeg_out: baseline encoder, AAN forward DCT in f32 with literal constants, round half away via copysign, restart markers per thread stripe. OUTPUT BYTES DEPEND ON THE THREAD COUNT when JpegOptions.threads = 0 (cores, MIN_PIXELS_PER_THREAD 1<<19): keep the same stripe rule and compare on the same machine or with fixed threads.
- pdf_out: number() = format!("{:.3}") then trimmed (needs exact, round-half-even-on-exact-binary float formatting). report: HTML HEAD/TAIL constants and base64.
- main.rs: CLI flags (-o/--salida, --informe, --ppm, --lado, --calidad (90), --contraste, --amarillo, --nitidez, --fuerza, --angulo, --desplazar, --sin-*), two passes, temp file "{target}.pliego-{pid}" removed by Drop on failure then rename (needs explicit cleanup in Blood), Subsampling::Full444, stderr messages include timings, exit code 2 on error.
- Shape: PdfWriter<W: Write>, ReportWriter<W: Write> generic over a trait.
Proof: inline tests; compare output .pdf and report .html bytes with the Rust binary on the same inputs.

Signatures:

```rust
// -- pliego/es/src/lib.rs
pub struct Error(String);
[impl Error] pub(crate) fn new(message: impl Into<String>) -> Self
[impl Error] pub fn message(&self) -> &str
pub type Result<T> = std::result::Result<T, Error>;
// -- pliego/es/src/input.rs
pub const MAX_PIXELS: u64 = 400_000_000;
pub enum Format { Pdf, Jpeg, Ppm, }
pub struct Page { pub image: Image, pub width_pt: f64, pub height_pt: f64, }
pub struct Input { format: Format, content: Content, side: Option<u32>, }
[impl Input] pub fn open(path: impl AsRef<Path>) -> Result<Self>
[impl Input] pub fn from_bytes(bytes: Vec<u8>) -> Result<Self>
[impl Input] pub fn set_side(&mut self, side: Option<u32>)
[impl Input] pub fn format(&self) -> Format
[impl Input] pub fn len(&self) -> usize
[impl Input] pub fn is_empty(&self) -> bool
[impl Input] pub fn page(&self, index: usize) -> Result<Page>
[impl Input] pub fn size_pt(&self, index: usize) -> Result<(f64, f64)>
// -- pliego/es/src/jpeg_out.rs
pub enum Subsampling { Chroma420, Full444, }
pub struct JpegOptions { pub quality: u8, pub subsampling: Subsampling, pub threads: usize, }
pub fn encode(image: &Image, options: &JpegOptions) -> Result<Vec<u8>>
pub fn probe(data: &[u8]) -> Result<(u32, u32, u8)>
// -- pliego/es/src/pdf_out.rs
pub struct PdfWriter<W: Write> { out: W, written: u64, offsets: Vec<u64>, pages: Vec<usize>, }
[impl<W: Write> PdfWriter<W>] pub fn new(out: W) -> Result<Self>
[impl<W: Write> PdfWriter<W>] pub fn len(&self) -> usize
[impl<W: Write> PdfWriter<W>] pub fn is_empty(&self) -> bool
[impl<W: Write> PdfWriter<W>] pub fn add_jpeg_page(&mut self, jpeg: &[u8], width_pt: f64, height_pt: f64) -> Result<()>
[impl<W: Write> PdfWriter<W>] pub fn finish(mut self) -> Result<W>
// -- pliego/es/src/report.rs
pub struct ReportWriter<W: Write> { out: W, count: usize, }
[impl<W: Write> ReportWriter<W>] pub fn new(mut out: W) -> Result<Self>
[impl<W: Write> ReportWriter<W>] pub fn add(&mut self, title: &str, before: &[u8], after: &[u8]) -> Result<()>
[impl<W: Write> ReportWriter<W>] pub fn finish(mut self) -> Result<W>
pub fn write_report(out: &mut impl Write, pairs: &[(&str, &[u8], &[u8])]) -> Result<()>
```


---

## Unit pliego-motor-base (1175 prod, 30 test, medium)

Files: pliego/motor/src/types.rs, pliego/motor/src/par.rs, pliego/motor/src/js.rs, pliego/motor/src/paper.rs, pliego/motor/src/surround.rs

Depends on: nothing outside the unit

Shared types (Img RGBA, Bounds, Point, Corners, Line, Rgb), thread helper, JavaScript numeric semantics, paper estimation. The crate is a port of a JS engine; README/NOTAS say results do not depend on thread count.
- js.rs: round = ties toward +inf; fixed2 uses format!("{a:.40}") (exact decimal expansion) then parses; clamped = Uint8Clamped (ties to even); wrap8; jmin/jmax propagate NaN; at8/atf give NaN out of range; middle = sort by total_cmp, element len>>1.
- Everything is f64 except explicit f32 stores (paper field, weights, projection, curve gain/lift/balance, Analysis angle/shift, reduce spans with f32 accumulation, distant histogram).
- par::rows(data, row_bytes, block, threads, f): std::thread::scope + Mutex around an iterator of chunks (std.tasks in Blood). Env PLIEGO_THREADS.
Proof: js inline test; motor/tests (unit pliego-motor-synthetic); JS oracle data under pliego/motor/oraculo/.

Signatures:

```rust
// -- pliego/motor/src/types.rs
pub type Rgb = [f64; 3];
pub struct Bounds { pub left: f64, pub top: f64, pub right: f64, pub bottom: f64, }
pub struct Point { pub x: f64, pub y: f64, }
pub type Corners = [Point; 4];
pub struct Line { pub m: f64, pub b: f64, }
pub struct Img { pub w: usize, pub h: usize, pub data: Vec<u8>, }
[impl Img] pub fn new(w: usize, h: usize) -> Img
[impl Img] pub fn from_rgb(w: usize, h: usize, rgb: &[u8]) -> Img
[impl Img] pub fn to_rgb(&self) -> Vec<u8>
// -- pliego/motor/src/par.rs
pub fn default_threads() -> usize
pub fn rows<T, F>(data: &mut [T], row_bytes: usize, block: usize, threads: usize, f: F) where T: Send, F: Fn(usize, &mut [T]) + Sync,
// -- pliego/motor/src/js.rs
pub fn round(x: f64) -> f64
pub fn fixed2(x: f64) -> f64
pub fn clamped(x: f64) -> u8
pub fn wrap8(x: f64) -> u8
pub fn clamp(x: f64) -> f64
pub fn jmin(a: f64, b: f64) -> f64
pub fn jmax(a: f64, b: f64) -> f64
pub fn truthy(x: f64) -> bool
pub fn trunc_i(x: f64) -> i64
pub fn at8(buf: &[u8], i: i64) -> f64
pub fn middle(values: &mut [f64]) -> f64
pub fn light(r: f64, g: f64, b: f64) -> f64
pub fn atf(buf: &[f64], i: i64) -> f64
// -- pliego/motor/src/paper.rs
pub struct Paper {
 pub color: Rgb,
 pub grain: f64,
 pub frame: Bounds,
 pub rim: Option<Bounds>,
 pub field: Vec<u8>,
 pub folds: [Option<Vec<u8>>; 2],
 }
pub const ACROSS: usize = 36;
pub const DOWN: usize = 48;
pub const FOLD_WIDTH: f64 = 0.22;
pub fn quantile(hist: &[u32], mut rank: f64) -> usize
pub struct Sample { pub luma: Vec<u8>, pub color: Rgb, pub grain: f64, pub digital: bool, }
pub fn sample(img: &Img, bounds: Option<&Bounds>) -> Sample
pub fn photographed_paper(img: &Img, bounds: &Bounds) -> Option<Paper>
pub fn describe(img: &Img, luma: &[u8], mut color: Rgb, grain: f64) -> Option<Paper>
pub fn interpolate_fold(map: &[u8], x: f64, y: f64) -> f64
pub fn paper_row(field: &[u8], y: f64, buffer: &mut [f32], start: f64, width: f64)
// -- pliego/motor/src/surround.rs
pub fn surround(img: &Img, luma: &[u8], white: f64, fallback: &Bounds) -> (Bounds, bool)
```


---

## Unit pliego-motor-measure (1417 prod, 0 test, medium)

Files: pliego/motor/src/alignment.rs, pliego/motor/src/rules.rs, pliego/motor/src/plate.rs, pliego/motor/src/registration.rs

Depends on: pliego/motor/src/{types,js,paper}, pliego/motor/src/{sheet,projection,tone}

measure(img, opts) -> Analysis and register(pages, sizes) -> Vec<Registration>.
- Angle search by projection profiles, ink mask, connected components, margin and rule detection; rules fit by median of slopes; registration across pages.
- Uses sin_cos, tan, atan, hypot, powi, ln: platform libm bits matter because thresholds decide layout.
- sort_by with partial_cmp is stable; keep a stable sort and the same tie order.
Proof: compare every field of Analysis as raw bits on the synthetic golden pages (synthetic::golden()).

Signatures:

```rust
// -- pliego/motor/src/alignment.rs
pub const RADIANS: f64 = std::f64::consts::PI / 180.0;
pub struct Analysis {
 pub angle: f32,
 pub shift: f32,
 pub unrotated_shift: f32,
 pub review: bool,
 pub paper: Rgb,
 pub stock: Option<Paper>,
 pub ink: Option<Ink>,
 pub print: Option<Bounds>,
 pub bbox: Option<Bounds>,
 pub ruled: bool,
 pub capture: Option<Capture>,
 pub corners: Option<Corners>,
 pub aspect: f64,
 }
pub struct MeasureOptions { pub parabolic: bool, }
pub fn measure(img: &Img, opts: &MeasureOptions) -> Analysis
// -- pliego/motor/src/rules.rs
pub struct RuleFrame { pub bounds: Bounds, pub corners: Option<Corners>, }
pub fn measure_rules(lightness: &[u8], w: usize, h: usize, angle: f64, bounds: &Bounds) -> Option<RuleFrame>
// -- pliego/motor/src/plate.rs
pub struct Plate { pub angle: f64, pub corners: Corners, pub bounds: Bounds, }
pub fn plate(lightness: &[u8], w: usize, h: usize, print: &Bounds, stock: &Paper) -> Option<Plate>
// -- pliego/motor/src/registration.rs
pub struct Registration {
 pub valid: bool,
 pub width: f64,
 pub height: f64,
 pub offset: f64,
 pub size: Option<(f64, f64)>,
 pub photo: bool,
 }
pub fn register(pages: &[Analysis], sizes: &[(u32, u32)]) -> Vec<Registration>
```


---

## Unit pliego-motor-geometry (1093 prod, 0 test, medium)

Files: pliego/motor/src/sheet.rs, pliego/motor/src/distant.rs, pliego/motor/src/projection.rs

Depends on: pliego/motor/src/{types,js}, pliego/motor/src/clean.rs (texture, used by projection)

Sheet (photo of a page) detection: edge voting and robust line fits, corner and aspect estimation, perspective projection (Projector<'a>, Scene<'a> hold borrows).
- distant.rs relies on stable ordering of candidates.
- projection renders f64 homography with f32 stores, sampled per row; rows run in parallel.
Proof: synthetic pages with a Desk; compare Sheet corners bits and projected pixels.

Signatures:

```rust
// -- pliego/motor/src/sheet.rs
pub struct Capture { pub aspect: f64, pub scale: f64, pub frame: Bounds, }
pub struct Sheet { pub corners: Corners, pub bounds: Bounds, pub angle: f64, pub capture: Capture, }
pub fn find_sheet(img: &Img, light: &[u8], white: f64, digital: bool) -> Option<Sheet>
// -- pliego/motor/src/distant.rs
pub struct Hue { r: f64, g: f64, b: f64, }
pub struct Edge { pub m: f64, pub b: f64, pub start: f64, pub end: f64, }
pub struct Edges { pub left: Edge, pub right: Edge, pub top: Edge, pub bottom: Edge, }
pub fn distant_edges(img: &Img, light: &[u8]) -> Option<Edges>
pub fn reliable_surround(img: &Img, light: &[u8], pts: &[Point; 4]) -> bool
// -- pliego/motor/src/projection.rs
pub struct Geometry {
 pub width: usize,
 pub height: usize,
 pub sx: f64,
 pub sy: f64,
 pub dx: f64,
 pub dy: f64,
 pub angle: f64,
 }
pub struct Region { pub x: f64, pub y: f64, pub page_width: f64, pub page_height: f64, }
pub struct Scene<'a> {
 pub bounds: &'a Bounds,
 pub angle_deg: f64,
 pub corners: &'a Corners,
 pub paper: Rgb,
 pub grain: Option<f64>,
 pub capture: bool,
 }
pub struct Projector<'a> {
 source: &'a Img,
 scene: Scene<'a>,
 geometry: Geometry,
 matrix: Matrix,
 du: f64,
 dv: f64,
 sin: f64,
 cos: f64,
 first: f64,
 top: f64,
 step_u: f64,
 step_v: f64,
 step_x: f64,
 step_y: f64,
 step_s: f64,
 }
[impl<'a> Projector<'a>] pub fn new(source: &'a Img, scene: Scene<'a>, geometry: Geometry, region: Option<Region>) -> Projector<'a>
[impl<'a> Projector<'a>] pub fn row(&self, y: usize, out: &mut [u8])
pub fn project(source: &Img, scene: Scene<'_>, geometry: Geometry, region: Option<Region>) -> Img
```


---

## Unit pliego-motor-render (1496 prod, 130 test, medium)

Files: pliego/motor/src/lib.rs, pliego/motor/src/tone.rs, pliego/motor/src/clean.rs, pliego/motor/src/reduce.rs, pliego/motor/src/resample.rs, pliego/motor/src/restoration.rs

Depends on: pliego/motor units base, measure, geometry

Public crate API (lib.rs: Raster, Error, Settings, analyze_page, measure_raster, restore, restore_page, mod stages) and pixel output.
- Settings::faithful() reproduces the original figures; default() uses Mitchell resampling, parabolic refinement, measure edge 1440 (MEASURE_EDGE) and par::default_threads().
- reduce: f32 span accumulation. resample: Nearest/Bilinear/Mitchell/Lanczos-type kernels (Lanczos uses sin), f64::round = ties away from zero in the integer paths. clean::texture uses a deterministic hash. Sampler<'a>, Cleaner<'a> hold borrows.
Proof: inline reduce and resample tests; byte compare restore() output on the golden pages with faithful() and default().

Signatures:

```rust
// -- pliego/motor/src/lib.rs
pub struct Raster { pub width: u32, pub height: u32, pub rgb: Vec<u8>, }
pub enum Error { EmptyImage, BadLength { expected: usize, found: usize }, TooLarge, }
[impl Raster] pub fn check(&self) -> Result<(), Error>
pub struct Settings {
 pub resample: Resample,
 pub parabolic: bool,
 pub measure_edge: u32,
 pub threads: usize,
 }
[impl Settings] pub fn faithful() -> Settings
pub fn analyze_page(page: &Raster) -> Result<Analysis, Error>
pub fn analyze_page_with(page: &Raster, settings: &Settings) -> Result<Analysis, Error>
pub fn measure_raster(page: &Raster) -> Result<Analysis, Error>
pub fn measure_raster_with(page: &Raster, options: &MeasureOptions) -> Result<Analysis, Error>
pub fn restore(page: &Raster, analysis: &Analysis, options: &Adjustments, manual: &Override, layout: Option<&Registration>) -> Result<Raster, Error>
pub fn restore_with(page: &Raster, analysis: &Analysis, options: &Adjustments, manual: &Override, layout: Option<&Registration>, settings: &Settings) -> Result<Raster, Error>
pub fn restore_page(page: &Raster, options: &Adjustments, manual: &Override) -> Result<Raster, Error>
pub fn restore_page_with(page: &Raster, options: &Adjustments, manual: &Override, settings: &Settings) -> Result<Raster, Error>
pub fn clean_page(page: &Raster, analysis: &Analysis, strength: f64) -> Result<Raster, Error>
pub fn tone_page(page: &Raster, analysis: &Analysis, options: &Adjustments) -> Result<Raster, Error>
pub fn threads() -> usize
pub fn reduce_page(page: &Raster, edge: u32) -> Result<Raster, Error>
pub fn finish_scan_whole(page: &Raster, analysis: &Analysis, options: &Adjustments) -> Result<Raster, Error>
// -- pliego/motor/src/tone.rs
pub struct Ink { pub black: f64, pub bleed: f64, pub pigment: f64, }
pub struct Tone { pub contrast: f64, pub deyellow: f64, pub sharpen: f64, pub show_through: bool, }
pub fn ink_profile(img: &Img, paper: Rgb, frame: &Bounds) -> Ink
pub struct Finish {
 pub paper: Rgb,
 white: f64,
 sharpness: f64,
 bleed: f64,
 add: [f64; 3],
 curves: Curves,
 radius: usize,
 pub active: bool,
 ink_present: bool,
 }
[impl Finish] pub fn new(paper: Rgb, ink: Option<&Ink>, options: &Tone, longest: usize) -> Finish
[impl Finish] pub fn luma_plane(&self, img: &Img) -> Option<Vec<u8>>
[impl Finish] pub fn rows(&self, rows: &mut [u8], y0: usize, w: usize, h: usize, luma: Option<&[u8]>)
pub fn finish_scan(img: &mut Img, paper: Rgb, ink: Option<&Ink>, options: &Tone)
// -- pliego/motor/src/clean.rs
pub fn texture(x: i32, y: i32, grain: f64) -> f64
pub fn clean_photo_params(geometry: &Geometry) -> Region
pub struct Cleaner<'a> {
 analysis: &'a Analysis,
 width: usize,
 page_w: f64,
 page_h: f64,
 x0: f64,
 y0: f64,
 strength: f64,
 safe: [f64; 4],
 grain: f64,
 slope: f64,
 cos: f64,
 white: f64,
 }
[impl<'a> Cleaner<'a>] pub fn new(analysis: &'a Analysis, img_w: usize, img_h: usize, region: Option<Region>, strength: f64) -> Option<Cleaner<'a>>
[impl<'a> Cleaner<'a>] pub fn buffer(&self) -> Vec<f32>
[impl<'a> Cleaner<'a>] pub fn row(&self, y: usize, data: &mut [u8], row: &mut [f32])
pub fn clean_scan(img: &mut Img, analysis: &Analysis, region: Option<Region>, strength: f64)
// -- pliego/motor/src/reduce.rs
pub const MEASURE_EDGE: u32 = 1440;
pub fn reduced_size(w: u32, h: u32, edge: u32) -> (usize, usize)
pub fn reduce(rgb: &[u8], w: usize, h: usize, edge: u32, threads: usize) -> Img
// -- pliego/motor/src/resample.rs
pub enum Resample { Bilinear, Mitchell, CatmullRom, Lanczos3, }
pub struct Backdrop { paper: Rgb, tile: Option<Vec<u8>>, }
[impl Backdrop] pub fn new(paper: Rgb, grain: Option<f64>) -> Backdrop
pub struct Warp {
 pub width: usize,
 pub height: usize,
 pub dx: f64,
 pub dy: f64,
 pub sx: f64,
 pub sy: f64,
 pub angle: f64,
 }
pub struct Sampler<'a> {
 src: &'a Img,
 warp: Warp,
 kind: Resample,
 backdrop: &'a Backdrop,
 scale_x: f64,
 scale_y: f64,
 cos: f64,
 sin: f64,
 minify: f64,
 copy: Option<(i64, i64)>,
 }
[impl<'a> Sampler<'a>] pub fn new(src: &'a Img, warp: Warp, kind: Resample, backdrop: &'a Backdrop) -> Sampler<'a>
[impl<'a> Sampler<'a>] pub fn row(&self, y: usize, out: &mut [u8])
// -- pliego/motor/src/restoration.rs
pub struct Adjustments {
 pub straighten: bool,
 pub center: bool,
 pub match_margins: bool,
 pub clean: bool,
 pub strength: f32,
 pub show_through: bool,
 pub sharpen: f32,
 pub contrast: f32,
 pub deyellow: f32,
 }
pub struct Override { pub angle: Option<f32>, pub shift: Option<f32>, }
pub struct Position { pub angle: f64, pub shift: f64, pub fit: f64, }
pub fn position(analysis: &Analysis, options: &Adjustments, manual: &Override) -> Position
pub fn active_layout<'a>(options: &Adjustments, layout: Option<&'a Registration>) -> Option<&'a Registration>
pub fn tone_of(options: &Adjustments) -> Tone
pub fn finish_tone(img: &mut Img, analysis: &Analysis, options: &Adjustments, threads: usize)
pub struct RenderOptions { pub resample: Resample, pub threads: usize, }
pub fn compose(src: &Img, analysis: &Analysis, options: &Adjustments, manual: &Override, layout: Option<&Registration>, render: &RenderOptions) -> Img
```


---

## Unit pliego-motor-synthetic (1591 prod, 562 test, easy)

Files: pliego/motor/src/synthetic.rs, pliego/motor/examples/ayuda/mod.rs, pliego/motor/examples/banco.rs, pliego/motor/examples/medir.rs, pliego/motor/examples/pixeles.rs, pliego/motor/examples/restaurar.rs, pliego/motor/examples/sintetico.rs, pliego/motor/examples/tiempos.rs

Depends on: pliego/motor public API

Deterministic page generator (Style, Desk, Spec, Page, Rng(u64), golden()) and developer tools; motor/tests/oraculo.rs and propiedades.rs belong here. Only the header and type definitions of synthetic.rs were read, not its drawing code. Integer wrapping (i32 wrapping_mul/add in texture, u64 RNG) must match or every golden comparison breaks, so port this FIRST as the test harness for the other motor units (or generate the golden PPMs once with the Rust example `sintetico`).

Signatures:

```rust
// -- pliego/motor/src/synthetic.rs
pub enum Style { Text, Ruled, Illustration, Mixed, }
pub struct Desk { pub perspective: f64, pub fill: f64, }
pub struct Spec {
 pub width: u32,
 pub height: u32,
 pub skew: f64,
 pub style: Style,
 pub paper: [u8; 3],
 pub ink: u8,
 pub shadow: f64,
 pub stain: f64,
 pub noise: f64,
 pub bleed: f64,
 pub desk: Option<Desk>,
 pub seed: u64,
 }
[impl Spec] pub fn new(width: u32, height: u32, style: Style, seed: u64) -> Spec
pub struct Page { pub scan: Raster, pub truth: Raster, pub angle: f64, }
pub fn generate(spec: &Spec) -> Page
pub fn golden() -> Vec<(&'static str, Spec)>
```


---

## Unit visor-core (1177 prod, 242 test, medium)

Files: visor/src/layout.rs, visor/src/hud.rs, visor/src/search.rs, visor/src/tiles.rs, visor/src/loader.rs

Depends on: teseo (Document, PageTree, pages, view::{View,page_size_pt}, render::{Options,Mode::Fast,render}, render_page_streaming, content::build_scene_for, geom::{Matrix,Rect}, text page_text/search_page/PageText/TextChar/Match, image::Image)

Headless parts: page layout with learned sizes, bitmap-font HUD, tile cache and workers, incremental search.
- tiles: TILE 2048; workers: Mutex<Queue> + Condvar, catch_unwind around render_tile (NOT available in Blood: a render trap kills the viewer), Drop on Workers. TileCache 768 MiB LRU over HashMap; nearest_other_scale uses min_by over HashMap keys, so ties depend on iteration order (not deterministic in Rust either); keys_of order is draw order.
- search: threads with AtomicU64 generation for cancel, mpsc channel, notify: Arc<dyn Fn()+Send+Sync> (stored closure: not allowed in Blood, use a channel or a flag), TextCache FIFO 128 MiB (HashMap + VecDeque), BTreeMap results, Drop on Search.
Proof: layout and search inline tests.

Signatures:

```rust
// -- visor/src/layout.rs
pub const GAP: f64 = 12.0;
pub struct Layout { count: u32, uniform: (f64, f64), exact: Option<Exact>, known: Vec<Known>, }
[impl Layout] pub fn uniform(count: u32, size: (f64, f64)) -> Self
[impl Layout] pub fn exact(sizes: Vec<(f64, f64)>) -> Self
[impl Layout] pub fn count(&self) -> u32
[impl Layout] pub fn width(&self) -> f64
[impl Layout] pub fn height(&self) -> f64
[impl Layout] pub fn size(&self, page: u32) -> (f64, f64)
[impl Layout] pub fn top(&self, page: u32) -> f64
[impl Layout] pub fn learn(&mut self, page: u32, size: (f64, f64)) -> bool
[impl Layout] pub fn page_at(&self, y: f64) -> u32
[impl Layout] pub fn visible(&self, y0: f64, y1: f64) -> std::ops::Range<u32>
// -- visor/src/hud.rs
pub struct Canvas<'a> { pub pixels: &'a mut [u32], pub width: usize, pub height: usize, }
[impl Canvas<'_>] pub fn fill(&mut self, x: i64, y: i64, w: i64, h: i64, color: u32)
[impl Canvas<'_>] pub fn blend(&mut self, x: i64, y: i64, w: i64, h: i64, color: u32, alpha: u32)
[impl Canvas<'_>] pub fn text_width(text: &str, scale: i64) -> i64
[impl Canvas<'_>] pub fn text(&mut self, x: i64, y: i64, text: &str, scale: i64, color: u32)
[impl Canvas<'_>] pub fn badge(&mut self, cx: i64, cy: i64, text: &str, scale: i64)
// -- visor/src/search.rs
pub fn page_for_ticket(ticket: u32, start: u32, total: u32) -> Option<u32>
pub struct Results {
 found: BTreeMap<u32, Vec<Match>>,
 count: usize,
 current: Option<(u32, usize)>,
 before: usize,
 }
[impl Results] pub fn add(&mut self, page: u32, matches: Vec<Match>)
[impl Results] pub fn total(&self) -> usize
[impl Results] pub fn current(&self) -> Option<(u32, usize)>
[impl Results] pub fn set_current(&mut self, current: Option<(u32, usize)>)
[impl Results] pub fn position(&self) -> Option<usize>
[impl Results] pub fn on_page(&self, page: u32) -> &[Match]
[impl Results] pub fn first_from(&self, page: u32) -> Option<(u32, usize)>
[impl Results] pub fn step(&self, forward: bool) -> Option<(u32, usize)>
pub struct Search {
 open: bool,
 query: String,
 live: Arc<AtomicU64>,
 generation: u64,
 results: Results,
 auto: bool,
 start: u32,
 scanned: u32,
 total: u32,
 jump: bool,
 tx: Sender<Found>,
 rx: Receiver<Found>,
 context: Option<(Arc<Doc>, Arc<Mutex<TextCache>>)>,
 notify: Arc<dyn Fn() + Send + Sync>,
 }
[impl Search] pub fn new(notify: Arc<dyn Fn() + Send + Sync>) -> Self
[impl Search] pub fn set_doc(&mut self, doc: Option<Arc<Doc>>)
[impl Search] pub fn is_open(&self) -> bool
[impl Search] pub fn query(&self) -> &str
[impl Search] pub fn results(&self) -> &Results
[impl Search] pub fn searching(&self) -> bool
[impl Search] pub fn open(&mut self, page: u32)
[impl Search] pub fn close(&mut self)
[impl Search] pub fn push_str(&mut self, text: &str, page: u32)
[impl Search] pub fn pop(&mut self, page: u32)
[impl Search] pub fn poll(&mut self) -> bool
[impl Search] pub fn step(&mut self, forward: bool)
[impl Search] pub fn take_jump(&mut self) -> Option<(u32, Rect)>
[impl Search] pub fn status_text(&self) -> String
[impl Search] pub fn draw_bar(&self, canvas: &mut Canvas, scale: i64)
[impl Search] pub fn draw_highlights(&self, canvas: &mut Canvas, page: u32, x: i64, y: i64, s: f64)
// -- visor/src/tiles.rs
pub const TILE: u32 = 2048;
pub struct Doc { pub document: Document, pub tree: PageTree, }
pub struct TileKey { pub page: u32, pub scale: u32, pub tx: u32, pub ty: u32, }
[impl TileKey] pub fn scale_value(&self) -> f64
pub struct Tile { pub page_pt: (f64, f64), pub width: u32, pub height: u32, pub pixels: Vec<u32>, }
pub enum Entry { Ready(Tile), Failed(String), }
pub fn preview_key(page: u32, size_pt: (f64, f64)) -> TileKey
pub fn page_pixels(size_pt: (f64, f64), scale: f64) -> (u32, u32)
pub fn render_tile(doc: &Doc, key: &TileKey) -> Result<Tile, String>
pub struct Workers { shared: Arc<Shared>, }
[impl Workers] pub fn start(doc: Arc<Doc>, threads: usize, notify: Arc<dyn Fn() + Send + Sync>) -> Self
[impl Workers] pub fn set_wanted(&self, keys: Vec<TileKey>)
[impl Workers] pub fn take_ready(&self) -> Vec<(TileKey, Entry)>
pub struct TileCache { map: HashMap<TileKey, Slot>, bytes: usize, limit: usize, clock: u64, }
[impl TileCache] pub fn new(limit: usize) -> Self
[impl TileCache] pub fn begin_frame(&mut self)
[impl TileCache] pub fn contains(&self, key: &TileKey) -> bool
[impl TileCache] pub fn get(&mut self, key: &TileKey) -> Option<&Entry>
[impl TileCache] pub fn nearest_other_scale(&self, page: u32, scale: u32) -> Option<u32>
[impl TileCache] pub fn has_page(&self, page: u32) -> bool
[impl TileCache] pub fn keys_of(&self, page: u32, scale: u32) -> impl Iterator<Item = &TileKey>
[impl TileCache] pub fn insert(&mut self, key: TileKey, entry: Entry)
[impl TileCache] pub fn bytes(&self) -> usize
// -- visor/src/loader.rs
pub const EXACT_LIMIT: u32 = 20_000;
pub struct Loaded { pub doc: Arc<Doc>, pub first_size: (f64, f64), pub preview: Option<Tile>, }
pub fn open(path: &Path) -> Result<Loaded, String>
pub fn exact_layout(doc: &Doc, fallback: (f64, f64)) -> Option<Layout>
```


---

## Unit visor-app (1390 prod, 74 test, hard)

Files: visor/src/viewer.rs, visor/src/app.rs, visor/src/bench.rs, visor/src/main.rs

Depends on: unit visor-core, teseo::warm_up, image::write_ppm, winit, softbuffer, rfd

viewer.rs is headless (scroll, zoom, compose into &mut [u32]); app.rs is the windowing glue (ApplicationHandler, UserEvent{Wake, Loaded(u64,Result<Loaded,String>), Layout(u64,Layout)}, Rc<Window>, softbuffer Surface, rfd FileDialog). CLI modes --first-frame, --timing, --bench, --bench-search --find --from, --shot OUT.ppm, --size, --sf, --page, --zoom; env TESEO_VISOR_THREADS.
Proof: `--shot` writes a deterministic PPM: compare byte for byte with Rust for several documents, sizes and zooms. Window behaviour needs manual testing.

Signatures:

```rust
// -- visor/src/viewer.rs
pub enum Status { Empty, Loading, Failed(String), Ready, }
pub struct Frame { pub missing: usize, pub drawn: usize, }
pub struct Viewer {
 doc: Option<Arc<Doc>>,
 workers: Option<Workers>,
 notify: Arc<dyn Fn() + Send + Sync>,
 layout: Layout,
 cache: TileCache,
 status: Status,
 sf: f64,
 zoom: f64,
 fitting: bool,
 ox: f64,
 oy: f64,
 win: (u32, u32),
 cursor: (f64, f64),
 goto: Option<String>,
 search: Search,
 }
[impl Viewer] pub fn new(notify: Arc<dyn Fn() + Send + Sync>, win: (u32, u32), sf: f64) -> Self
[impl Viewer] pub fn set_status(&mut self, status: Status)
[impl Viewer] pub fn open(&mut self, doc: Arc<Doc>, first_size: (f64, f64), preview: Option<Tile>)
[impl Viewer] pub fn set_layout(&mut self, layout: Layout)
[impl Viewer] pub fn resize(&mut self, win: (u32, u32), sf: f64)
[impl Viewer] pub fn scroll(&mut self, dx: f64, dy: f64)
[impl Viewer] pub fn scroll_screens(&mut self, screens: f64)
[impl Viewer] pub fn scroll_to_start(&mut self)
[impl Viewer] pub fn scroll_to_end(&mut self)
[impl Viewer] pub fn set_cursor(&mut self, x: f64, y: f64)
[impl Viewer] pub fn zoom_by(&mut self, factor: f64)
[impl Viewer] pub fn zoom_fit(&mut self)
[impl Viewer] pub fn zoom_multiple(&self) -> f64
[impl Viewer] pub fn current_page(&self) -> u32
[impl Viewer] pub fn goto_page(&mut self, page: u32)
[impl Viewer] pub fn goto_active(&self) -> bool
[impl Viewer] pub fn goto_start(&mut self)
[impl Viewer] pub fn goto_push(&mut self, digit: char)
[impl Viewer] pub fn goto_pop(&mut self)
[impl Viewer] pub fn goto_cancel(&mut self)
[impl Viewer] pub fn goto_commit(&mut self)
[impl Viewer] pub fn search_open(&mut self)
[impl Viewer] pub fn search_close(&mut self)
[impl Viewer] pub fn search_is_open(&self) -> bool
[impl Viewer] pub fn search_push(&mut self, text: &str)
[impl Viewer] pub fn search_pop(&mut self)
[impl Viewer] pub fn search_step(&mut self, forward: bool)
[impl Viewer] pub fn search_state(&self) -> &Search
[impl Viewer] pub fn compose(&mut self, pixels: &mut [u32]) -> Frame
[impl Viewer] pub fn cache_bytes(&self) -> usize
[impl Viewer] pub fn page_count(&self) -> u32
[impl Viewer] pub fn document(&self) -> Option<Arc<Doc>>
// -- visor/src/app.rs
pub enum UserEvent { Wake, Loaded(u64, Result<Loaded, String>), Layout(u64, Layout), }
pub struct Options { pub file: Option<PathBuf>, pub first_frame: bool, pub timing: bool, }
pub fn run(options: Options, start: Instant) -> Result<(), String>
// -- visor/src/bench.rs
pub struct Options {
 pub size: (u32, u32),
 pub sf: f64,
 pub page: u32,
 pub zoom: f64,
 pub find: Option<String>,
 pub from: u32,
 }
[impl Options] pub fn parse(args: &[String]) -> Result<Self, String>
pub fn run_bench(file: &Path, options: &Options) -> Result<(), String>
pub fn run_shot(file: &Path, options: &Options, output: &Path) -> Result<(), String>
pub fn run_bench_search(file: &Path, options: &Options) -> Result<(), String>
```


## Suggested order
1. jpeg, jbig2-*, jpx-* (leaf codecs, byte comparable on corpus streams).
2. function-interp + function-type4-static (correct output), then shading-parse + shading-store (with Packed/Decoded stores only).
3. batch engine (compile-front, kernels, exec, compile-loops), then rounds and trap: speed only, EXCEPT MandelbrotPlan recognition and batch_fast trig, which can change bytes.
4. pliego (synthetic first), visor last.
