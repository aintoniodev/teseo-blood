# map-core: foundation and file reading

Source root: /tmp/teseo-blood/viejo/src (paths below are relative to it).
Nothing was built or run against the Rust code for these notes. They come from reading the production code, grep for callers, a line counter (/tmp/teseo-blood/notes/.count.sh) and reading Blood std/docs under /tmp/blood-src/repo. The oracle binary REPO/target/release/teseo did not exist at the time of writing.

## 0. Cross-cutting decisions (settle these before porting any unit)

1. **Object model.** `Obj` is `Arc`-shared and immutable after parsing (`Str/Name/Array/Dict/Stream` all `Arc`). The BRIEF's `@derive(Copy) enum Obj` over never-freed arenas fits. Everything that depends on `Arc` drop for memory limits (object-stream LRU 256 MiB, decrypt cache, decoded stream `Arc<[u8]>`) then needs an explicit policy: a per-page arena for transient data, malloc/free for the big buffers. Decide this once; it is used by all other areas.
2. **Errors.** Rust `Result<_, Error>` maps to Blood `fails`. The message text is protocol output on stdout (bin/teseo.rs prints `{"paso":..,"error":"..."}`), so Display strings must match byte for byte:
   `error de entrada/salida: {io}` / `error de sintaxis en el byte {offset}: {what}` / `no admitido: {name}` / `falta {what}` / `valor no válido: {detail}`.
   `{io}` is Rust's `std::io::Error` Display, e.g. `No such file or directory (os error 2)`; rebuild it from errno + strerror. Some messages embed `String::from_utf8_lossy` of PDF names (Blood `std.text.from_utf8_lossy`; check it replaces the same way Rust does: one U+FFFD per maximal invalid sequence).
3. **Panics.** Rust catches panics per page (bin/teseo.rs) and in worker threads (sys threads, flate chain). Blood traps abort the process with exit 101 (docs/guide/traps.md); the only recovery found is at `@export` boundaries of a cdylib/staticlib (docs/guide/ffi.md: "entries return zero on trap"). Either every trap is designed out, or the page renderer is called through an @export boundary (not tried).
4. **Threads.** Blood pool carriers have 8 MiB stacks (std/tasks.blood "Each carrier reserves an 8 MiB stack"); Teseo gives its workers 64 MiB because exact mode recurses 300 nesting levels. Teseo's `scoped` allows tasks to wait on each other and regions to nest; content/render pipelines rely on it. Choose between Blood `scope/fork` and an own pthread pool over FFI (stack size attribute) early.
5. **Floats.** Keep the exact order of operations; no contraction. Rust `f64::min/max` ignore NaN, as Blood `std.f64.min/max` do (std/math.blood); for signed zeros Blood is defined (min(+0,-0) = -0) while Rust is unspecified, check Rect::new with -0.0 on the oracle. Blood `std.f64.sin/cos` are written in Blood (std/math/trig.blood), not the system libm Rust calls; anywhere output depends on libm, call libm through `extern service`. SIMD `f32x4.min/max/abs/sqrt` in std/simd.blood are select/lane based, not NEON `fminnm` (NaN behaviour differs).
6. **f64 parsing.** syntax.rs and pages/index.rs have an exact fast path and fall back to Rust `str::parse::<f64>` (correctly rounded). Blood `std.parse` float (std/parse/float.blood) must be checked for correct rounding on long mantissas; test against Rust on random decimal strings, or FFI strtod.
7. **Integers.** Blood traps on overflow by default. Hashes, SWAR, bit readers, md5/sha2/aes, adler32 and PNG predictors need `@overflow(wrap)` or wrapping ops. Audit every `wrapping_`, `saturating_`, `checked_`, and every `as` narrowing (Rust float->int `as` saturates and NaN->0; std/num.blood says Blood does the same).

## Unit list and order

error/geom/syntax first; then platform and sys-kernels, crypt, brotli, flate-serial (independent of each other); then filters and flate-parallel; then document; then pages and page-index; cli-harness last (it calls content/scene/render).
Parallel inflate, the chain page index, mmap release, the Metal path and most of sys.rs are performance layers: output is meant to be identical with a serial stub. Port serial first behind the same signatures.

## U1 cli-harness: bin/teseo.rs, bin/teseo-verify.rs, image.rs, view.rs, lib.rs (860 prod, 281 test)

Depends on: foundation (error, geom), pages (PageInfo, Rotate), document, content, scene, render, pool/sys (warm_up, rouse), diag.
image.rs + view.rs + teseo-verify can be ported and tested at once; bin/teseo.rs is the final integration.

CLI contract (bin/teseo.rs): `teseo [--exact] [--samples N] [--seed N] FILE SIDE_PX PREFIX PAGE...`; env `TESEO_MODE=exact`; `--samples/--seed` imply exact; defaults samples=256, seed=0; unknown option -> `opción desconocida: X`, usage exit 2. stdout, one JSON line each, flushed: `{"paso":"motor","nombre":"Teseo","version":"0.1.0"}`, `{"paso":"abrir","s":%.6,"paginas":N,"diag":{..}}`, `{"paso":"pagina","n":N,"s":%.6,"pt":[%.3,%.3],"px":[w,h],"diag":..}`, error lines `{"paso":..,"n":..,"error":"..."}`. stderr `aviso: página {n}: {w}`. Files `{prefix}_p{n}.ppm`. Open error -> exit 1; any failed page -> exit 1. JSON string escaping (`json_str`): `\" \\ \n \r \t`, other < 0x20 as `\u00xx`, everything else raw UTF-8.
Order of calls: warm_up(side) -> Document::open -> pool::rouse -> PageTree::open -> rouse_and_wait -> per page { rouse; tree.page; View::new; Fast: content::render_page_streaming(doc,&page,&view) and if None build_scene_for + warnings + render::render; Exact: build_scene + render }.
`%.3`/`%.6` formatting of f64 must round like Rust (ties to even on the exact binary value); check Blood formatting on values like 0.0005, 612.0, 1e21.

teseo-verify: `teseo-verify A.ppm B.ppm [--mean 1] [--p99 8] [--diff OUT.ppm]`, prints `{"mean":%.6,"p99":N,"max":N,"ok":bool}`, exit 0/1/2; p99 is over per-pixel max channel difference with cutoff ceil(pixels*99/100); diff image = abs*8 saturating.

view.rs floats (byte affecting): `page_size_pt` = crop w,h * user_unit, swapped for 90/270. `fit(w,h,side)`: if w>=h `(side, (side*h/w+0.5) as u32)` else `((side*w/h+0.5) as u32, side)`, each max 1; non-finite -> (1,1). `View::new`: k = (side/max_pt)*user_unit (0 if max_pt<=0); matrix per rotation: 0 (k,0,0,-k,-k*x0,k*y1); 90 (0,k,k,0,-k*y0,-k*x0); 180 (-k,0,0,k,k*x1,-k*y0); 270 (0,-k,-k,0,k*y1,k*x1). `is_filled_by/is_inside` use EDGE=1e-3.
image.rs: `Image{width,height,rgb}` (public fields, built by struct literal all over content/render); PPM `P6\n{w} {h}\n255\n`; read_ppm accepts `#` comments. `warm_up(side)` preallocates pages (WARM_SIDE_MAX 4096), performance only.
lib.rs: `warm_up` also warms render::fast and the pool; `rouse/rouse_and_wait` wrap the pool.
Proof: PPM byte compare and stdout compare after deleting `"s":..` and `"diag":{..}`; unit tests fits_like_comun_h, rotation_changes_size_and_matrix, origin_not_zero_and_user_unit, round_trip_with_comments, rejects_invalid_ppm.
Note: visor/ and pliego/ also use the library (document, content, pages, render, scene, text, view, image, jpeg); they are outside the CLI contract, decide if the port includes them.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// image.rs
pub struct Image { pub width: u32, pub height: u32, pub rgb: Vec<u8>, }
[impl Image] pub fn new(width: u32, height: u32, rgb: Vec<u8>) -> Result<Self, Error>
[impl Image] pub fn is_uniform(&self) -> bool
pub fn warm_up(side: u32)
pub fn is_uniform(image: &Image) -> bool
pub fn write_ppm(path: impl AsRef<Path>, image: &Image) -> Result<(), Error>
pub fn read_ppm(path: impl AsRef<Path>) -> Result<Image, Error>
// view.rs
pub fn page_size_pt(page: &PageInfo) -> (f64, f64)
pub struct View { pub width: u32, pub height: u32, pub page_to_pixel: Matrix, }
[impl View] pub fn new(page: &PageInfo, side: u32) -> Self
[impl View] pub(crate) fn is_filled_by(&self, (x0, y0, x1, y1): (f64, f64, f64, f64)) -> bool
[impl View] pub(crate) fn is_inside(&self, rect: Rect, to_pixel: &Matrix) -> bool
// lib.rs
pub fn warm_up(side: u32)
pub fn rouse_and_wait() -> bool
pub fn rouse()
pub use error::Error;
pub use geom::{Matrix, Point, Rect};
pub use image::Image;
pub use pages::{PageInfo, PageTree, Rotate};
pub use scene::Scene;
pub use syntax::{Dict, Obj, ObjRef, Stream};
pub use view::View;
```

## U2 foundation-syntax: error.rs, geom.rs, digits.rs, syntax.rs (917 prod, 311 test)

Depends on: nothing. Everything depends on it.
Error: see section 0. `Syntax.what` is always a static literal.
geom: `Rect` fields private and normalised by `new` with min/max (NaN/-0 matter). `transform_bbox` maps corners (x0,y0),(x1,y0),(x1,y1),(x0,y1) in that order and chains min/max. `intersect` is None if x0>x1 || y0>y1 (touching rects are Some). `Matrix::then(n)`: a=s.a*n.a+s.b*n.c, b=s.a*n.b+s.b*n.d, c=s.c*n.a+s.d*n.c, d=s.c*n.b+s.d*n.d, e=s.e*n.a+s.f*n.c+n.e, f=s.e*n.b+s.f*n.d+n.f. apply=(a*x+c*y+e, b*x+d*y+f), left to right, no fma. invert: None if det==0 or !finite; e=(c*f-d*e)/det, f=(b*e-a*f)/det.
digits: `swar_digits(8 bytes)` returns (value, count) of the leading digit run using wrapping u64 arithmetic; None if len != 8 or all eight are digits. Needs @overflow(wrap).
syntax: white = 0,9,10,12,13,32; delimiters ()<>[]{}/%. MAX_DEPTH 256. Literal strings: escapes, octal taken & 0xff, CR and CRLF -> LF. Hex: odd digit padded with 0. Names: `#xx`, otherwise error `escape # incompleto`. `maybe_reference`: after an Int, look ahead two tokens for `gen R`; lexer errors in the lookahead are swallowed and pos restored. Numbers: ints <= 18 digits folded by hand, longer via str::parse (`entero fuera de rango`); reals: exact path when mantissa <= 2^53 and fraction digits <= 22 (mantissa as f64 / POW10[n]), else str::parse; non-finite -> `real fuera de rango`. `-0` -> Int(0), `-0.0` keeps the sign bit. `Dict` is an insertion-ordered Vec with linear get; insert replaces in place (keep that order: it is observable through iteration).
Blood shape: `Obj` recursive enum over slices (see BRIEF spike); `Dict::iter` is `impl Iterator` (use indexed access); `insert(impl Into<Arc<[u8]>>)` becomes copy into the arena; `Lexer<'a>` borrows the input slice. `Token::Keyword/Name/Str` allocate per token; in Blood return slices into the input when no escape, or intern, because allocation per token is the hot path of content parsing.
Proof: a differential dumper (tokens and parsed objects, reals printed as to_bits) run on both over random bytes and over real object streams; tests reals_bits_equal_parse (4000 random cases), literal_strings, names_with_escapes, reference_only_with_three_tokens, nesting_limit, words_are_operators, matrix_applies_and_inverts, then_composes, rect_transform_bbox_rotates.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// error.rs
pub enum Error { Io(std::io::Error), Syntax { offset: u64, what: &'static str }, Unsupported(String), Missing(&'static str), Invalid(String), }
// geom.rs
pub struct Point { pub x: f64, pub y: f64, }
[impl Point] pub const fn new(x: f64, y: f64) -> Self
pub struct Rect { x0: f64, y0: f64, x1: f64, y1: f64, }
[impl Rect] pub fn new(x0: f64, y0: f64, x1: f64, y1: f64) -> Self
[impl Rect] pub fn from_points(a: Point, b: Point) -> Self
[impl Rect] pub fn x0(&self) -> f64
[impl Rect] pub fn y0(&self) -> f64
[impl Rect] pub fn x1(&self) -> f64
[impl Rect] pub fn y1(&self) -> f64
[impl Rect] pub fn width(&self) -> f64
[impl Rect] pub fn height(&self) -> f64
[impl Rect] pub fn transform_bbox(&self, m: &Matrix) -> Rect
[impl Rect] pub fn intersect(&self, other: &Rect) -> Option<Rect>
[impl Rect] pub fn union(&self, other: &Rect) -> Rect
[impl Rect] pub fn contains(&self, p: Point) -> bool
pub struct Matrix { pub a: f64, pub b: f64, pub c: f64, pub d: f64, pub e: f64, pub f: f64, }
[impl Matrix] pub const fn new(a: f64, b: f64, c: f64, d: f64, e: f64, f: f64) -> Self
[impl Matrix] pub const fn identity() -> Self
[impl Matrix] pub const fn translate(tx: f64, ty: f64) -> Self
[impl Matrix] pub const fn scale(sx: f64, sy: f64) -> Self
[impl Matrix] pub fn then(self, next: Matrix) -> Matrix
[impl Matrix] pub fn apply(&self, p: Point) -> Point
[impl Matrix] pub fn apply_vector(&self, p: Point) -> Point
[impl Matrix] pub fn determinant(&self) -> f64
[impl Matrix] pub fn invert(&self) -> Option<Matrix>
// digits.rs
pub(crate) fn swar_digits(bytes: &[u8]) -> Option<(u64, usize)>
// syntax.rs
pub struct ObjRef { pub num: u32, pub r#gen: u16, }
pub enum Obj { Null, Bool(bool), Int(i64), Real(f64), Str(Arc<[u8]>), Name(Arc<[u8]>), Array(Arc<[Obj]>), Dict(Arc<Dict>), Stream(Arc<Stream>), Ref(ObjRef), }
[impl Obj] pub fn as_f64(&self) -> Option<f64>
[impl Obj] pub fn as_i64(&self) -> Option<i64>
[impl Obj] pub fn as_name(&self) -> Option<&[u8]>
[impl Obj] pub fn as_str(&self) -> Option<&[u8]>
[impl Obj] pub fn as_bool(&self) -> Option<bool>
[impl Obj] pub fn as_array(&self) -> Option<&[Obj]>
[impl Obj] pub fn as_dict(&self) -> Option<&Dict>
[impl Obj] pub fn as_stream(&self) -> Option<&Stream>
[impl Obj] pub fn as_ref(&self) -> Option<ObjRef>
pub struct Dict { entries: Vec<(Arc<[u8]>, Obj)>, }
[impl Dict] pub fn new() -> Self
[impl Dict] pub fn insert(&mut self, key: impl Into<Arc<[u8]>>, value: Obj)
[impl Dict] pub fn get(&self, key: &[u8]) -> Option<&Obj>
[impl Dict] pub fn iter(&self) -> impl Iterator<Item = (&[u8], &Obj)>
[impl Dict] pub fn len(&self) -> usize
[impl Dict] pub fn is_empty(&self) -> bool
pub struct Stream { pub id: ObjRef, pub dict: Dict, pub range: Range<u64>, }
pub enum Token { Null, Bool(bool), Int(i64), Real(f64), Str(Arc<[u8]>), Name(Arc<[u8]>), ArrayStart, ArrayEnd, DictStart, DictEnd, Keyword(Arc<[u8]>), Eof, }
pub struct Lexer<'a> { input: &'a [u8], pos: usize, }
[impl<'a> Lexer<'a>] pub fn new(input: &'a [u8], pos: usize) -> Self
[impl<'a> Lexer<'a>] pub fn pos(&self) -> usize
[impl<'a> Lexer<'a>] pub fn next(&mut self) -> Result<Token, Error>
[impl<'a> Lexer<'a>] pub fn parse_object(&mut self) -> Result<Obj, Error>
```

## U3 platform: pool.rs, handoff.rs, source.rs, pauses.rs, diag.rs, sys.rs lines 1-497 and 2032-2863 (about 1837 prod, about 600 test)

Depends on: foundation (error). Users: nearly everything (pool/sys::threads by content, render, function/rounds, jpx, pages, filters, flate).

sys.rs part: mmap/munmap/madvise/fcntl F_RDADVISE/posix_fadvise/getrusage; `peak_resident_bytes`, `process_cpu_time`, `Usage`, `Advice`, `Mmap` (advise errors `rango fuera del mapeo: a..b de len`; `release` remaps with MAP_FIXED to drop pages and keep the address), `ScatterVec` (atomic claim bitmap; panics `índice escrito dos veces`; no user outside sys.rs itself, so it can be skipped unless another mapper finds one), `mod threads`.
threads: persistent workers, STACK_SIZE 64 MiB, idle list `static IDLE: Mutex<Vec<Arc<Slot>>>`; `scoped(count, latecomers, job: &(dyn Fn(usize)+Sync), caller)` lends a borrowed closure to workers (lifetime transmute), waits for them before returning, first panic is re-raised. `Latecomers::Revoke` = workers that have not started when the caller finishes are cancelled; `Run` = all count indices run. Jobs may block on each other and regions may nest, so a fixed-size pool with no growth can deadlock. The rest (wake-cost calibration: CHEAP_WAKE_NS 400us, MAX_SPIN 20ms, median of 5; congestion detection; spin_wait; rouse; Stats; slow-wake feature with TESEO_WAKE_DELAY_US) is latency tuning with no effect on output. The memory note "slow wake" matters for benchmarks only.
pool.rs: thread_count = env TESEO_THREADS else available_parallelism (Blood reads BLOOD_THREADS; keep TESEO_THREADS). `parallel_chunks(len,chunk,f)` atomic cursor; `parallel_map` chunk = len.div_ceil(threads*4), results reassembled in index order; `run_workers`. Map onto Blood `par_map_dynamic/par_for_chunks_mut` where the closure only captures shareable data.
handoff.rs: `Signal` = condvar + epoch + sleeper count, spin then sleep (PURE_SPIN 50us). Used by content/parallel/stream.rs and render/fast/stream.rs pipelines. Blood has `std.sync.Mutex` (scoped `with`, no guard value) and `WaitFlag`; the guard-in/guard-out API has no direct equivalent, so redesign as channel or flag+mutex.
source.rs: `Source{Arc<Inner{Mapped(Mmap,File)|Owned(Vec<u8>)}>}`; global `OPEN_FILES: Mutex<Vec<Weak<Inner>>>` lets `backing_of(slice)` find the file behind a mapped slice by address (used by document.rs and flate/parallel/window.rs to pread instead of fault). `read_at` error `lectura fuera del archivo`; `release(range)`, `read_ahead`, `advise`. Without Drop/Weak: open files can live for the whole process in the CLI. An open or mmap failure surfaces as Error::Io text in output.
pauses.rs: test-only fault injection (feature `pauses`); port `pause_at` as nothing.
diag.rs: `Probe::start/finish` -> JSON keys cpu,fallos,disco,bloques,cambios,hilos,regiones,tareas,despertar_us,esperas,espera_ms,despertar_medido_us. Not byte compared; keys can be kept with zeros.
Blood shape: statics, Arc, Weak, Condvar, Drop (Mmap), thread_local (pauses only), catch_unwind, `&dyn Fn` jobs. Std has `std.ReadMap` with advise (std/mem/mmap_table.blood), or bind mmap/madvise over FFI.
Proof: tests of pool.rs (nested_regions_do_not_block, revoke_with_spinning_threads, stress_many_short_regions_from_many_threads, map_preserves_order), source.rs (released_pages_read_back_the_same, backing_of_finds_only_mapped_slices), handoff.rs notify tests, tests/pool_idle.rs (idle pool stops burning CPU). Then TESEO_THREADS=1 vs N must give identical PPMs.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// pool.rs
pub(crate) fn thread_count() -> usize
pub(crate) use sys::threads::{Latecomers, scoped};
pub fn warm_up()
pub fn rouse()
pub fn rouse_and_wait() -> bool
pub fn parallel_chunks(len: usize, chunk: usize, f: impl Fn(usize, Range<usize>) + Sync)
pub(crate) fn run_workers(threads: usize, work: &(impl Fn() + Sync))
pub fn parallel_map<T: Send>(len: usize, f: impl Fn(usize) -> T + Sync) -> Vec<T>
// handoff.rs
pub(crate) struct Signal { cond: Condvar, epoch: AtomicU64, sleepers: AtomicUsize, woken_at: AtomicU64, }
[impl Signal] pub(crate) fn notify(&self)
[impl Signal] pub(crate) fn notify_one(&self)
[impl Signal] pub(crate) fn spin_wait<'a, T>( &self, state: &'a Mutex<T>, guard: MutexGuard<'a, T>, spin: Duration, ) -> (MutexGuard<'a, T>, bool)
[impl Signal] pub(crate) fn wait<'a, T>( &self, state: &'a Mutex<T>, guard: MutexGuard<'a, T>, spin: Duration, ) -> MutexGuard<'a, T>
// source.rs
pub struct Source { inner: Arc<Inner>, }
[impl Source] pub fn open(path: &Path) -> Result<Self, Error>
[impl Source] pub(crate) fn backing_of(slice: &[u8]) -> Option<(Self, usize)>
[impl Source] pub fn offset_of(&self, slice: &[u8]) -> Option<usize>
[impl Source] pub fn read_at(&self, offset: usize, out: &mut [u8]) -> Result<usize, Error>
[impl Source] pub fn release(&self, range: Range<usize>)
[impl Source] pub(crate) fn read_ahead(&self)
[impl Source] pub fn advise(&self, advice: Advice, range: Range<usize>) -> Result<(), Error>
// diag.rs
pub struct Probe { usage: Usage, }
[impl Probe] pub fn start() -> Self
[impl Probe] pub fn finish(self) -> String
// pauses.rs
pub(crate) enum Point { Publish, Notify, Start, Sleep, Pool, }
pub(crate) fn pause_at(_point: Point)
pub(crate) use enabled::pause_at;
pub(crate) fn pause_at(point: Point)
// sys.rs
pub(crate) fn read_ahead(file: &File, len: usize)
pub fn peak_resident_bytes() -> Option<u64>
pub fn process_cpu_time() -> std::time::Duration
pub struct Usage { pub cpu: f64, pub faults: u64, pub disk_faults: u64, pub blocks_in: u64, pub switches: u64, }
[impl Usage] pub fn now() -> Self
[impl Usage] pub fn since(self, earlier: Self) -> Self
pub enum Advice { Sequential, Random, WillNeed, DontNeed, }
pub struct Mmap { ptr: *mut c_void, len: usize, }
[impl Mmap] pub fn open(path: &Path) -> Result<Self, Error>
[impl Mmap] pub(crate) fn release(&self, file: &File, range: std::ops::Range<usize>) -> Result<(), Error>
[impl Mmap] pub fn advise(&self, advice: Advice, range: std::ops::Range<usize>) -> Result<(), Error>
pub struct ScatterVec<T: Copy> { ptr: std::ptr::NonNull<T>, cap: usize, claimed: Vec<std::sync::atomic::AtomicU64>, }
[impl<T: Copy> ScatterVec<T>] pub fn with_capacity(cap: usize) -> Self
[impl<T: Copy> ScatterVec<T>] pub fn capacity(&self) -> usize
[impl<T: Copy> ScatterVec<T>] pub fn write(&self, index: usize, value: T)
[impl<T: Copy> ScatterVec<T>] pub fn write_run(&self, start: usize, values: &[T])
[impl<T: Copy> ScatterVec<T>] pub fn finish(self, len: usize) -> Vec<T>
// sys.rs
pub struct Stats { pub regions: u64, pub tasks: u64, pub wake_ns: u64, pub wake_max_ns: u64, pub waits: u64, pub wait_ns: u64, }
pub fn take_stats() -> Stats
pub(crate) fn wait<'a, T>( condvar: &Condvar, guard: MutexGuard<'a, T>, ) -> LockResult<MutexGuard<'a, T>>
pub(crate) const MAX_SPIN: Duration = Duration::from_millis(20);
pub(crate) fn wake_cost() -> Duration
pub(crate) fn measured_wake_us() -> u64
pub(crate) fn learn_wake(ns: u64)
pub(crate) fn spin_budget() -> Duration
pub fn calibrate_wake()
pub(crate) fn spin_wait(ready: impl Fn() -> bool) -> bool
[impl Drop for Wait<'_>] pub(crate) fn rouse()
[impl Drop for Wait<'_>] pub(crate) fn rouse_and_wait(limit: Duration) -> bool
[impl Drop for Wait<'_>] pub(crate) fn reserve(count: usize)
[impl Drop for Wait<'_>] pub(crate) enum Latecomers { Run, Revoke, }
[impl Drop for Wait<'_>] pub(crate) fn scoped<R>( count: usize, latecomers: Latecomers, job: &(dyn Fn(usize) + Sync), caller: impl FnOnce() -> R, ) -> R
```

## U4 sys-kernels: sys.rs lines 498-2031 (about 1534 prod)

Depends on: nothing (pure kernels; `metal` uses libc dlopen/objc). Users: function/batch/kernels.rs (sin_block/cos_block), function/rounds/* (modular/mask/general rounds, squares_only, Gpu), render/exact/geometry/stroke.rs and render/fast/memo/point_shape.rs (grid_cells2), render/fast/memo/pyramid/lod{.rs,/texel.rs} (F4), render/fast/mesh/geometry.rs (edge_hits16), render tiles (fold4_u32), flate.rs (adler32, aarch64).
FLOAT, byte affecting:
- `sin_block/cos_block` (degrees): on aarch64, pairs where both values are finite and |x| <= 1e6 use a hand NEON polynomial (x*0.017453292519943295; k = round-ties-even(x*0.6366197723675813); r = x-k*p1-k*p2-k*p3; separate mul/add, no fma; quadrant bits select). Every other pair and the odd last element use libm `x.to_radians().sin()`. So which values are paired decides the last bit: replicate the pairing by index, and call Apple libm for the rest (not std.f64.sin).
- `F4`: `mul_add` is `vfmaq_f32` (fused) on aarch64 but plain `self + a*b` in the x86 fallback. The arm64 oracle is fused: use `std.simd.f32x4.fma`. min/max are `vminnmq/vmaxnmq` (NaN-ignoring); std.simd min/max are select based: write them lanewise. `abs_diff`, `sqrt`, lane get/set.
- `edge_hits16`: separate mul and add, test n = c0*x+c1*y+c2 >= 0 for 16 samples.
- `grid_cells2`: two points against a grid, returns two u64 masks; keep strict_y_low semantics.
Integer: `modular_rounds` uses vqrdmulhq semantics q=(sum*inv+2^30)>>31, r=sum-q*m, ROUND_LANES=48; `general_rounds` NEON uses that plus canonicalisation while scalar uses `%` (equal under caller guarantees); `mask_rounds` u16; `fold4_u32`; adler32. The const-generic scalar fallbacks in the file are the port reference.
`mod metal` (lines 1481-2027, ~550): macOS GPU for function/rounds via dlopen + objc_msgSend with embedded MSL source, DISPATCH_ROUNDS 5000; integer only, CPU path gives the same result, disabled with TESEO_GPU=0. Port last or return Err(NoDevice). Blood has @objc/abi.Metal support if wanted.
Blood shape: const generics over kernels, `#[target_arch]` cfg pairs, std.simd for NEON (check qrdmulh exists or emulate in i64).
Proof: per-kernel differential harness (random inputs, compare bits against Rust); the sys.rs mod tests for cos_block/grid_cells2; function/rounds tests; PDFs with type 4 functions and mesh shadings from the arena corpora with TESEO_GPU=0.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// sys.rs
pub fn fold4_u32(a: [u32; 4], b: [u32; 4], c: [u32; 4], d: [u32; 4], jump: u32) -> u32
pub fn edge_hits16( c: &[f32; 9], key: u32, sample_x: &[f32; 16], sample_y: &[f32; 16], vis: &mut [u32; 16], ) -> u32
pub fn sin_block(input: &[f64], output: &mut [f64])
pub fn cos_block(input: &[f64], output: &mut [f64])
pub fn grid_cells2( p: [(f64, f64); 2], x0: f64, x1: f64, y0: f64, y1: f64, inv_dx: f64, inv_dy: f64, nx: usize, ny: usize, strict_y_low: bool, ) -> [u64; 2]
pub struct F4( #[cfg(target_arch = "aarch64")] std::arch::aarch64::float32x4_t, #[cfg(not(target_arch = "aarch64"))] [f32; 4], );
[impl F4] pub fn new(values: [f32; 4]) -> Self
[impl F4] pub fn splat(value: f32) -> Self
[impl F4] pub fn load(values: &[f32], start: usize) -> Self
[impl F4] pub fn store(self, values: &mut [f32], start: usize)
[impl F4] pub fn to_array(self) -> [f32; 4]
[impl F4] pub fn mul_add(self, a: Self, b: Self) -> Self
[impl F4] pub fn scale(self, factor: f32) -> Self
[impl F4] pub fn min(self, other: Self) -> Self
[impl F4] pub fn max(self, other: Self) -> Self
[impl F4] pub fn sqrt(self) -> Self
[impl F4] pub fn abs_diff(self, other: Self) -> Self
[impl F4] pub fn lane<const N: i32>(self) -> f32
[impl F4] pub fn with_lane<const N: i32>(self, value: f32) -> Self
pub fn adler32(adler: u32, data: &[u8]) -> u32
pub const ROUND_LANES: usize = 48;
pub fn modular_rounds( table: &[[i32; 4]], inverses: &[i32], canonical: bool, x: &mut [i32], y: &mut [i32], )
pub fn squares_only(table: &[[i32; 4]]) -> bool
pub type MaskRound = [u16; 8];
pub type GeneralRound = [i32; 8];
pub fn mask_rounds(table: &[MaskRound], x: &mut [i32], y: &mut [i32])
pub fn general_rounds(table: &[GeneralRound], x: &mut [i32], y: &mut [i32])
[impl Api] pub(crate) struct GpuStage { pub(crate) kernel: GpuKernel, pub(crate) table: Vec<[u32; 4]>, pub(crate) rounds: usize, }
[impl Api] pub(crate) enum GpuKernel { Modular { fixed: bool, squares: bool, }, Mask, General, Settle, }
[impl GpuKernel] pub(crate) enum OpenError { NoDevice, Build, }
[impl GpuKernel] pub(crate) struct Gpu { api: Api, device: Id, queue: Id, stages: Vec<Loaded>, a: Id, b: Id, capacity: usize, }
[impl Gpu] pub(crate) fn open(stages: &[GpuStage], capacity: usize) -> Result<Self, OpenError>
[impl Gpu] pub(crate) fn run(&mut self, a: &mut [i32], b: &mut [i32]) -> bool
[impl Gpu] pub(crate) struct GpuStage { pub(crate) kernel: GpuKernel, pub(crate) table: Vec<[u32; 4]>, pub(crate) rounds: usize, }
[impl Gpu] pub(crate) enum GpuKernel { Modular { fixed: bool, squares: bool }, Mask, General, Settle, }
[impl Gpu] pub(crate) enum OpenError { NoDevice, Build, }
[impl Gpu] pub(crate) struct Gpu;
[impl Gpu] pub(crate) fn open(_: &[GpuStage], _: usize) -> Result<Self, OpenError>
[impl Gpu] pub(crate) fn run(&mut self, _: &mut [i32], _: &mut [i32]) -> bool
```

## U5 document: document.rs (1648 prod, 560 test)

Depends on: foundation-syntax, source, pool (parallel_chunks), filters, flate (inflate_ordered_with_ahead for xref streams over STREAMED_XREF_BYTES, clear_pools, adler32), crypt (Decryption), content::image_mask::MaskCache (outside area), fonts/standard (writes `substitutes`).
Constants: MAX_OBJSTM_CACHE 256 MiB, MAX_RESOLVE_DEPTH 256, MAX_DENSE_XREF 16_000_000, XREF_CHUNK 1<<16, STREAMED_XREF_BYTES 4 MiB, XREF_RELEASE_BYTES 2 MiB, XREF_AHEAD_BYTES 12 MiB, MAX_JBIG2_GLOBALS 1<<26.
Xref: `XrefEntry(u64)` packed, tag bits 0 absent / 1 in use / 2 compressed / 3 free; `CompactXref` u32 per entry with an overflow table and a hash builder (wrapping_mul 0x9E3779B1); storage Compact | Dense | Sparse. First section seen wins; dense if limit <= 16M and <= slots*8, else sparse sorted with a STABLE sort then dedup keeping the first. `compressed_streams` uses parallel_chunks + atomic bitmap.
Open: find_startxref = last occurrence within the last 65536 bytes; classic `xref` table or xref stream (/Length must be direct, /W widths <= 8, `endstream` then `endobj` required); follow /Prev and /XRefStm with cycle detection (`ciclo en /Prev`); trailer keys merged without overwrite; requires /Root (`falta Root`); then source.release, then Decryption::open (crypt still None while doing it).
Resolve: free/absent/generation mismatch -> Null (not an error); cycles -> `referencia circular`; depth -> `referencias demasiado anidadas`; in-use objects must have matching `num gen obj` header. Object streams cached in `Mutex<ObjStreamCache{HashMap, total, tick}>` with LRU eviction by unique tick (map iteration order never affects output). `CachedObjStream{data, first, pairs, size}`.
Concurrency: `&Document` is shared by render/content threads; the only mutable parts are the objstm cache (Mutex), decrypt cache, image_masks and the `substitutes` counter (Arc<AtomicUsize>). In Blood these must be `shareable` state (Mutex/Atomic) or FFI locks; the no-guard `Mutex.with` requires decode work to stay outside the lock as it does now.
Blood shape: `raw_stream<'a>` returns a slice into the mmap or into the decrypt cache; with never-freed buffers the lifetime disappears. `stream_data` returns `Arc<[u8]>`; decide ownership (section 0). `Box<Decryption>` -> Option. `object_count/max_object_number/...` are used only by pages.
Errors and hostile input: tests hostile_inputs_do_not_panic, giant_numbers_do_not_reserve_memory: in Blood every bounds or overflow trap on a bad file is a crash (exit 101) instead of a Rust error, so fuzz this unit heavily.
Proof: a dumper printing, for every object number, resolve() (canonical form) and the hash of stream_data, or the error string; compare on the arena corpora (incremental, encrypted, xref-stream and object-stream files) and mutated copies. Unit tests: streamed_xref_matches_whole_decoding, compact_xref_handles_overflow, xref_with_prev_and_free_object, cycle_in_prev_is_error, circular_references_are_error.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// document.rs
pub(crate) struct CachedObjStream { pub(crate) data: Arc<[u8]>, pub(crate) first: usize, pub(crate) pairs: Vec<(u32, usize)>, size: usize, }
pub struct Document { source: Source, xref: XrefTable, trailer: Dict, objstm_cache: Mutex<ObjStreamCache>, incremental: bool, crypt: Option<Box<Decryption>>, pub(crate) image_masks: MaskCache, pub(crate) substitutes: Arc<std::sync::atomic::AtomicUsize>, }
[impl Document] pub fn source(&self) -> &Source
[impl Document] pub fn open(path: &Path) -> Result<Self, Error>
[impl Document] pub fn from_bytes(bytes: Vec<u8>) -> Result<Self, Error>
[impl Document] pub fn trailer(&self) -> Result<&Dict, Error>
[impl Document] pub(crate) fn object_count(&self) -> usize
[impl Document] pub(crate) fn max_object_number(&self) -> u32
[impl Document] pub(crate) fn compressed_streams(&self) -> Vec<u32>
[impl Document] pub(crate) fn is_incremental(&self) -> bool
[impl Document] pub(crate) fn direct_stream(&self, num: u32) -> Result<Arc<Stream>, Error>
[impl Document] pub(crate) fn release_streams(&self, streams: &[u32])
[impl Document] pub(crate) fn authoritative_compressed_location(&self, num: u32) -> Option<(u32, u32)>
[impl Document] pub(crate) fn compressed_stream_of(&self, reference: ObjRef) -> Option<u32>
[impl Document] pub fn resolve(&self, reference: ObjRef) -> Result<Obj, Error>
[impl Document] pub fn deref(&self, obj: &Obj) -> Result<Obj, Error>
[impl Document] pub(crate) fn object_stream_for_index( &self, stream_num: u32, ) -> Result<Arc<CachedObjStream>, Error>
[impl Document] pub(crate) fn is_encrypted(&self) -> bool
[impl Document] pub fn raw_stream<'a>(&'a self, stream: &Stream) -> Result<&'a [u8], Error>
[impl Document] pub fn stream_data(&self, stream: &Stream) -> Result<Arc<[u8]>, Error>
[impl Document] pub fn stream_data_vec(&self, stream: &Stream) -> Result<Vec<u8>, Error>
[impl Document] pub fn stream_data_capped(&self, stream: &Stream, cap: Cap) -> Result<Vec<u8>, Error>
```

## U6 pages: pages.rs, pages/crop.rs, pages/table.rs (738 prod, 1554 test)

Depends on: foundation, document, scene::Group (outside), page-index (PageIndex, ChainIndex; stub with `None` to test alone).
`PageTree::open` reads /Root /Pages and /Count; lookup = if count <= SERIAL_WALK_PAGES=4096, table walk limited to INDEX_STREAM_THRESHOLD=128 distinct object streams; else (or if it gives up) ChainIndex (degenerate chain trees); else PageIndex + table walk without limit. All three must give the same PageInfo and the same error text; a plain serial walk is the reference.
`page(doc,n)`: 1-based, `página {number} fuera de rango (1..={count})`. PageInfo{media_box, crop_box(visible), rotate, user_unit, resources: Arc<Dict>, contents: Vec<ObjRef>, group, annots}. Inherited: MediaBox, CropBox, Rotate, Resources (group is not inherited). Null values count as missing.
Errors: `MediaBox no es array`, `... con longitud distinta de 4`, `... con valor no numérico`, `MediaBox no finito`, Rotate errors, `Resources no es diccionario`, UserUnit, Contents errors, `Count no coincide con el árbol`, `ciclo en el árbol de páginas`. Copy the literals from the file.
crop.rs: null -> None; malformed -> zero rect; visible = intersect with media, used only if width>0 && height>0, else media.
table.rs: PageTable{slots: Vec<{page, attrs: u32}>, attrs: Vec<NodeAttrs>}; explicit stack, node budget object_count*2+count, max depth, returns NeedIndex.
Proof: dump PageInfo (bits of every f64) for all pages and compare; the in-file tests are mostly equivalence tests between lookup strategies and against hostile trees (cycle_in_kids_is_error, deep_tree_without_recursion, chain_false_count_falls_back_and_never_wrong_page). real_* tests need TESEO_ARENA_OUT.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// pages.rs
pub use index::ChainProfile;
pub enum Rotate { Deg0, Deg90, Deg180, Deg270, }
[impl Rotate] pub fn degrees(self) -> u16
pub struct PageInfo { pub media_box: Rect, pub crop_box: Rect, pub rotate: Rotate, pub user_unit: f64, pub resources: Arc<Dict>, pub contents: Vec<ObjRef>, pub group: Option<Group>, pub annots: Option<Obj>, }
pub struct PageTree { root: ObjRef, count: u32, lookup: Lookup, }
pub(crate) fn parse_group_value( doc: &Document, value: Option<&Obj>, ) -> Result<Option<Group>, Error>
[impl PageTree] pub fn open(doc: &Document) -> Result<Self, Error>
[impl PageTree] pub fn len(&self) -> u32
[impl PageTree] pub fn is_empty(&self) -> bool
[impl PageTree] pub fn page(&self, doc: &Document, number: u32) -> Result<PageInfo, Error>
[impl PageTree] pub fn chain_profile(&self, doc: &Document) -> Option<ChainProfile>
// pages/crop.rs
pub(super) fn parse_crop_box(doc: &Document, value: &Obj) -> Option<Rect>
pub(super) fn visible_box(media: Rect, crop: Option<Rect>) -> Rect
// pages/table.rs
pub(super) struct PageTable { slots: Vec<Slot>, attrs: Vec<NodeAttrs>, }
pub(super) struct NeedIndex;
[impl PageTable] pub(super) fn build( doc: &Document, root: ObjRef, count: u32, index: Option<&PageIndex>, max_streams: Option<usize>, ) -> Result<Self, NeedIndex>
[impl PageTable] pub(super) fn get(&self, number: u32) -> Option<(ObjRef, &NodeAttrs)>
```

## U7 page-index: pages/index.rs (2268 prod, 274 test)

Depends on: foundation (syntax, digits), document (compressed_streams, object_stream_for_index, direct_stream, release_streams, authoritative_compressed_location, raw_stream), flate::inflate_reusing, filters, pool.
Purely an accelerator: output must equal the generic walk. It can be replaced by `build -> None` for a first port.
PageIndex: parallel_map over object streams, records indexed by object number (MAX_INDEX_OBJECTS 8M, limit <= max(entries*4,4096)); hand written `scan_record` with fallback to the Lexer. ChainIndex: SharedChain of AtomicU32 slots [node,next,page] per depth, filled by parallel_chunks(RELEASE_CHUNK=16) workers each with its own ChainScratch, validated in parallel; fast paths parse_node_fast (SWAR slash search, name classification), block search for 'K' in next_kids, load_chain_stream_fast with inflate_reusing. Has its own POW10 number parser (same rounding rule as syntax.rs). ChainProfile/Probe are measurement only.
Blood shape: atomics slices shared by workers, per-worker scratch, `Result<Option<..>>` bail-outs.
Proof: fast_node_parser_matches_general_on_random_nodes, fast_pairs_match_lexer_on_random_headers, swar_digits_matches_byte_loop, plus the pages.rs chain_* tests. Arena "infinito" style files exercise the chain path.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// pages/index.rs
pub(super) struct NodeAttrs { pub media: Option<Rect>, pub crop: Option<Rect>, pub rotate: Option<Rotate>, pub resources: Option<Arc<Dict>>, }
pub(super) struct NodeRecord<'a> { pub count: u32, pub kids: &'a [ObjRef], pub attrs: Option<&'a NodeAttrs>, }
pub(super) enum Indexed<'a> { Leaf, Node(NodeRecord<'a>), }
pub(super) struct PageIndex { records: Vec<Record>, kids: Vec<ObjRef>, attrs: Vec<NodeAttrs>, }
[impl PageIndex] pub(super) fn lookup(&self, num: u32) -> Option<Indexed<'_>>
[impl PageIndex] pub(super) fn build(doc: &Document) -> Option<Self>
pub struct ChainProfile { pub alloc: Duration, pub extract: Duration, pub validate: Duration, pub inflate_cpu: Duration, pub pairs_cpu: Duration, pub scan_cpu: Duration, pub worker_finish: Vec<Duration>, pub inflated_bytes: u64, pub objects: u64, pub nodes: u64, pub slow_streams: u64, }
pub(super) struct Probe { inflate_ns: AtomicU64, pairs_ns: AtomicU64, scan_ns: AtomicU64, inflated: AtomicU64, objects: AtomicU64, nodes: AtomicU64, slow_streams: AtomicU64, worker_finish_ns: Vec<AtomicU64>, serial: Mutex<[Duration; 3]>, }
[impl Probe] pub(super) fn new() -> Self
[impl Probe] pub(super) fn finish(&self) -> ChainProfile
pub(super) struct ChainIndex { chain: SharedChain, media: Vec<(u32, Rect)>, crops: Vec<(u32, Rect)>, rotates: Vec<(u32, Rotate)>, resources: Vec<(u32, Obj)>, }
[impl ChainIndex] pub(super) fn build(doc: &Document, root: ObjRef, count: u32) -> Option<Self>
[impl ChainIndex] pub(super) fn build_probed( doc: &Document, root: ObjRef, count: u32, probe: Option<&Probe>, ) -> Option<Self>
[impl ChainIndex] pub(super) fn page_info(&self, doc: &Document, number: u32) -> Result<PageInfo, Error>
```

## U8 crypt: crypt/{mod,standard,store,aes,md5,rc4,sha2}.rs (1013 prod, 364 test)

Depends on: foundation-syntax, filters (Filter parsing for Crypt filters). Used only by document.rs.
mod.rs: Method{Identity,Rc4,Aes128,Aes256}, Security{key,stm,strf,filters,encrypt_metadata}; object key = md5(key || num LE 3 bytes || gen LE 2 bytes || "sAlT" for AES)[..min(len+5,16)]; AES unwrap: IV = first 16 bytes, truncate to whole blocks, lenient PKCS5.
standard.rs: empty user password only; V 1/2/4 with R 2-4 and V5 with R 5/6; R6 hardened hash loop (AES-CBC encrypt, SHA-256/384/512 chosen by sum%3, stop when round>=64 && last <= round-32). Error strings start with `cifrado`; they embed from_utf8_lossy names.
store.rs: Decryption caches decrypted streams in a 16-ary trie of `OnceLock<Box<[u8]>>` with a busy Mutex per slot; total held limited to file_len*2+1 MiB (`demasiados flujos cifrados solapados`). Threads asking for the same stream share one decryption. Because returned slices live as long as the Decryption, never-freed allocations fit Blood; replace the trie by a locked map if simpler (observable behaviour: the limit and who is charged).
aes.rs builds SBOX/ENC/DEC tables in `const fn`; generate them at start or embed literals. sha2.rs uses a macro_rules with closures (write twice by hand, or check std/crypto in Blood); SHA-512 length uses u128. All arithmetic is wrapping.
Proof: known-answer tests (aes, md5, rc4, sha2 in-file tests); crypt/tests.rs every_revision_opens_with_empty_password, metadata_and_crypt_filter_exceptions, user_password_is_reported, threads_asking_for_the_same_stream_share_it, stream_length_with_a_trailing_newline_is_accepted.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// crypt/standard.rs
pub(super) type Deref<'a> = dyn FnMut(&Obj) -> Result<Obj, Error> + 'a;
pub(super) fn open(dict: &Dict, id: &[u8], deref: &mut Deref<'_>) -> Result<Security, Error>
// crypt/store.rs
pub(crate) struct Decryption { security: Security, encrypt: Option<u32>, streams: Slot, held: AtomicUsize, limit: usize, }
[impl Decryption] pub(crate) fn open( trailer: &Dict, file_len: usize, deref: &mut dyn FnMut(&Obj) -> Result<Obj, Error>, ) -> Result<Option<Box<Self>>, Error>
[impl Decryption] pub(crate) fn object(&self, id: ObjRef, obj: Obj) -> Result<Obj, Error>
[impl Decryption] pub(crate) fn dict(&self, id: ObjRef, dict: &Dict) -> Result<Dict, Error>
[impl Decryption] pub(crate) fn stream<'a>( &'a self, stream: &Stream, raw: &'a [u8], deref: &mut dyn FnMut(&Obj) -> Result<Obj, Error>, ) -> Result<&'a [u8], Error>
// crypt/aes.rs
pub(super) struct Aes { keys: [[u32; 4]; 15], rounds: usize, }
[impl Aes] pub(super) fn encryptor(key: &[u8]) -> Self
[impl Aes] pub(super) fn decryptor(key: &[u8]) -> Self
[impl Aes] pub(super) fn cbc_encrypt(&self, iv: &[u8; 16], data: &mut [u8])
[impl Aes] pub(super) fn cbc_decrypt(&self, iv: &[u8; 16], data: &mut [u8])
// crypt/md5.rs
pub(super) fn md5(data: &[u8]) -> [u8; 16]
// crypt/rc4.rs
pub(super) fn apply(key: &[u8], data: &mut [u8])
// crypt/sha2.rs
pub(super) fn sha256(data: &[u8]) -> Vec<u8>
pub(super) fn sha384(data: &[u8]) -> Vec<u8>
pub(super) fn sha512(data: &[u8]) -> Vec<u8>
```

## U9 filters: filters.rs, filters/{ascii,lzw,run_length,rows,predictor,ccitt}.rs, filters/ccitt/tables.rs, filters/predictor/parallel.rs, parallel/unfilter.rs (1848 prod, 1179 test)

Depends on: foundation-syntax, flate-serial (inflate_limited, Decoder), flate-parallel (inflate_parallel_limited, inflate_chunks_windowed), brotli, jbig2::decode (outside), pool.
Users: document, content (pixels, inline, stencil, resources), render (stream_image, dots), jbig2 (decode_mmr), crypt.
STREAM_LIMIT 1<<30, MAX_FILTERS 32, PARALLEL_INFLATE_THRESHOLD 8 MiB. Cap{bytes,truncate}: over cap is error `el flujo descomprimido pasa de {} bytes` unless truncate; intermediate filters get min(bytes*2+1 MiB, max(STREAM_LIMIT, bytes)). Filter names: Flate, LZW (EarlyChange), Brotli, ASCIIHex, ASCII85, RunLength, JBIG2, CCITTFax, Crypt (pass through); anything else `no admitido: filtro X` (DCT/JPX are handled by the content area).
Predictor kinds 1,2,10..15 (`Predictor {n}`); PNG row tags, Paeth, TIFF 8/16/sub-byte; `apply` works in place. rows::for_each_row streams rows through flate::Decoder, error `imagen truncada: {io error}` (io text of read_exact matters). predictor/parallel inflate_predicted: unfilter blocks on worker threads while inflate_chunks_windowed delivers out of order (BLOCK 4 MiB, AHEAD 32 MiB, IN_FLIGHT 96 MiB, SERIAL_INPUT 1 MiB, BATCH 64 KiB; Mutex<Links> with HashMaps); performance only, returns Ok(false) to fall back.
ccitt: Params::parse(&Dict); decode and decode_mmr (returns bytes consumed); errors `CCITTFaxDecode: ...`; tables are lists of bit strings turned into a [(u8,u16);8192] LUT by const fn (LUT_BITS 13): generate at startup.
filters.rs `flate()` uses inflate_parallel_limited when the raw input is >= 8 MiB and propagates its error, so on a damaged large stream the message can come from the parallel decoder (see U12).
Blood shape: `parse<F: FnMut>` deref closure (pass &Document or a small enum), `&mut dyn FnMut(&[u8])` row callback, `Sink = dyn Fn(u64,&[u8])+Sync`, const generic pixel size N in unfilter.
Proof: filters/tests.rs (ccitt_matches_libtiff, ccitt_matches_reference_encoder, png/tiff predictor shapes, every_filter_respects_the_cap, hostile_noise_never_panics) and predictor/parallel/tests.rs (parallel equals serial); fixture vectors are inline in the test files.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// filters.rs
pub use predictor::Predictor;
pub(crate) use predictor::parallel::inflate_predicted;
pub(crate) use rows::for_each_row;
pub const STREAM_LIMIT: usize = 1 << 30;
pub(crate) const PARALLEL_INFLATE_THRESHOLD: usize = 8 << 20;
pub struct Cap { pub bytes: usize, pub truncate: bool, }
[impl Cap] pub fn strict(bytes: usize) -> Self
[impl Cap] pub fn truncated(bytes: usize) -> Self
pub struct Filter { pub name: Vec<u8>, pub parms: Dict, }
pub fn full_name(name: &[u8]) -> &[u8]
pub fn parse<F>(dict: &Dict, mut deref: F) -> Result<Vec<Filter>, Error> where F: FnMut(&Obj) -> Result<Obj, Error>,
pub fn decode(filters: &[Filter], raw: &[u8], cap: Cap) -> Result<Vec<u8>, Error>
// filters/ascii.rs
pub(super) fn hex(input: &[u8], limit: usize) -> Result<Vec<u8>, Error>
pub(super) fn base85(input: &[u8], limit: usize) -> Result<Vec<u8>, Error>
// filters/lzw.rs
pub(super) fn decode(input: &[u8], early: bool, limit: usize) -> Result<Vec<u8>, Error>
// filters/run_length.rs
pub(super) fn decode(input: &[u8], limit: usize) -> Vec<u8>
// filters/rows.rs
pub(crate) fn for_each_row( filters: &[Filter], raw: &[u8], (row_bytes, height): (usize, usize), row: &mut dyn FnMut(&[u8]) -> Result<(), Error>, ) -> Result<bool, Error>
// filters/predictor.rs
pub struct Predictor { png: bool, colors: usize, bits: usize, columns: usize, }
[impl Predictor] pub(crate) fn parse(parms: &Dict) -> Result<Option<Self>, Error>
[impl Predictor] pub(super) fn is_png(&self) -> bool
[impl Predictor] pub(super) fn undo_row( &self, tag: u8, row: &mut [u8], above: Option<&[u8]>, ) -> Result<(), Error>
[impl Predictor] pub(super) fn row_bytes(&self) -> usize
[impl Predictor] pub(super) fn encoded_limit(&self, decoded: usize) -> usize
[impl Predictor] pub(super) fn apply(&self, data: &mut Vec<u8>) -> Result<(), Error>
// filters/predictor/parallel.rs
pub(crate) fn inflate_predicted( input: &[u8], predictor: Predictor, expected: u64, sink: &Sink<'_>, ) -> Result<bool, Error>
// filters/predictor/parallel/unfilter.rs
pub(super) fn row(tag: u8, row: &mut [u8], above: Option<&[u8]>, pixel: usize) -> bool
// filters/ccitt.rs
pub struct Params { pub k: i64, pub columns: usize, pub rows: usize, pub black_is_1: bool, pub byte_align: bool, pub end_of_line: bool, pub end_of_block: bool, }
[impl Params] pub fn parse(parms: &Dict) -> Result<Self, Error>
pub(crate) fn decode_mmr( input: &[u8], columns: usize, rows: usize, ) -> Result<(Vec<u8>, usize), Error>
pub fn decode(input: &[u8], params: &Params, limit: usize) -> Result<Vec<u8>, Error>
```

## U10 brotli: brotli/{mod,block,prefix,transforms}.rs (1016 prod, 112 test)

Depends on: foundation (Error). Used only by filters.rs.
`decode(input, limit)`: returns partial output on damaged input; error only when nothing was produced (`BrotliDecode: datos cortados` / `BrotliDecode: datos no válidos`). Stop{Truncated,Corrupt,Full}. Stops one byte past the limit. Large window extension, MAX_STALLS 1<<16. Prefix codes ROOT_BITS 9.
Assets: include_bytes! `dictionary.bin` (122784 bytes) and `context.bin` (1024). No embed facility was found in the Blood docs read: generate a source file with the literals or load at runtime (changes packaging).
transforms: 121 (prefix, kind, suffix) triples, copy literally (contains UTF-8 NBSP and control bytes).
Proof: brotli/tests.rs with fixtures/*.br (blocks, large, metadata, raw), plus differential decode of random truncations/mutations of real streams comparing output bytes and error.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// brotli/mod.rs
pub(crate) enum Stop { Truncated, Corrupt, Full, }
pub fn decode(input: &[u8], limit: usize) -> Result<Vec<u8>, Error>
// brotli/block.rs
pub(super) struct Decoder<'a> { bits: Bits<'a>, out: Vec<u8>, limit: usize, window: usize, large: bool, last: [usize; 4], }
[impl<'a> Decoder<'a>] pub(super) fn new(input: &'a [u8], limit: usize) -> Self
[impl<'a> Decoder<'a>] pub(super) fn into_output(mut self) -> Vec<u8>
[impl<'a> Decoder<'a>] pub(super) fn run(&mut self) -> Result<(), Stop>
// brotli/prefix.rs
pub(super) struct Bits<'a> { data: &'a [u8], pos: usize, hold: u64, held: u32, }
[impl<'a> Bits<'a>] pub(super) fn new(data: &'a [u8]) -> Self
[impl<'a> Bits<'a>] pub(super) fn peek(&mut self, n: u32) -> u32
[impl<'a> Bits<'a>] pub(super) fn drop_bits(&mut self, n: u32) -> Result<(), Stop>
[impl<'a> Bits<'a>] pub(super) fn read(&mut self, n: u32) -> Result<u32, Stop>
[impl<'a> Bits<'a>] pub(super) fn align(&mut self) -> Result<(), Stop>
[impl<'a> Bits<'a>] pub(super) fn bytes(&mut self, n: usize, out: &mut Vec<u8>) -> Result<(), Stop>
pub(super) struct Code { root: Vec<(u16, u8)>, count: [u16; MAX_BITS + 1], sorted: Vec<u16>, single: Option<u16>, }
[impl Code] pub(super) fn single(symbol: u16) -> Self
[impl Code] pub(super) fn new(lengths: &[u8]) -> Result<Self, Stop>
[impl Code] pub(super) fn decode(&self, bits: &mut Bits<'_>) -> Result<u16, Stop>
pub(super) fn read_code(bits: &mut Bits<'_>, size: usize) -> Result<Code, Stop>
```

## U11 flate-serial: flate.rs (about 1950 prod; the file's tail from line 1951 is test vectors; about 600 test)

Depends on: foundation (Error), sys adler32 (or its own adler32_portable), source (WindowDecoder fetch is a closure).
Users: filters, document, pages/index, content/parallel/stream, shading, fonts/predefined, render dots/stream_image, flate-parallel (BitReader, DecodeTables, build_table, decode_huffman_block, length_only_dist, refill, adler32_update, parse_zlib_header).
API: inflate(input,hint); inflate_limited(input,hint,limit); inflate_reusing(input,&mut Vec)->len; Decoder<'a> (impl Read, BUF 128 KiB, HISTORY 32 KiB); WindowDecoder<F> (4 MiB window, 2 MiB margin). Errors `flate: ...` (copy literals: truncated input, bad method, bad Adler-32, bad distance, etc.).
SEMANTICS TO KEEP: inflate_limited stops when output exceeds limit and returns the longer buffer; how much longer depends on the growth step (step = clamp(len*4, 4096, 128 KiB), doubling). Callers may truncate or compare lengths, so keep the same chunk stepping. Decoder errors after partial output: rows and ordered readers deliver bytes before failing.
Internals: DecodeTables{cl[128], litlen[2048], litlen_sub[8192], dist[256], dist_sub[4096], combined[u64;4096]}; decode_fast (combined table) and legacy path; copy_match may write up to 16 bytes past (HUFFMAN_SLACK = 2*258+16). thread_local SPARE_TABLES with Drop returns tables for reuse (Blood: allocate per decoder or a free list). Test-only REFERENCE_PATH.
Blood shape: traits Read -> explicit `read(mut dst) -> u64` method; generic F on WindowDecoder; unaligned u64 loads (std.bytes u64_le); wrapping shifts.
Proof: in-file tests (known_errors gives the error strings, chunked_decoder_matches, literal_run_with_match_fits_huffman_slack, hostile_inputs_no_panic_or_loop), flate/parallel/difftests.rs generator (xorshift, self-checking), and differential fuzz of (output, error) against Rust.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// flate.rs
pub(crate) use parallel::clear_pools;
pub use parallel::{
pub(crate) struct BitReader<'a> { pub(crate) input: &'a [u8], pub(crate) pos: usize, pub(crate) bitbuf: u64, pub(crate) bitcount: u32, }
[impl<'a> BitReader<'a>] pub(crate) fn new(input: &'a [u8]) -> Self
[impl<'a> BitReader<'a>] pub(crate) fn bit_position(&self) -> u64
[impl<'a> BitReader<'a>] pub(crate) fn ensure_bits(&mut self, n: u32) -> Result<(), Error>
[impl<'a> BitReader<'a>] pub(crate) fn read_bits(&mut self, n: u32) -> Result<u32, Error>
[impl<'a> BitReader<'a>] pub(crate) fn consume(&mut self, n: u32)
[impl<'a> BitReader<'a>] pub(crate) fn align_to_byte(&mut self)
[impl<'a> BitReader<'a>] pub(crate) fn read_aligned_exact(&mut self, out: &mut [u8]) -> Result<(), Error>
pub(crate) enum TableKind { LitLen, Dist, CodeLen, }
pub(crate) struct DecodeTables { pub(crate) cl: [u32; CODE_LEN_SIZE], pub(crate) litlen: [u32; LITLEN_PRIMARY_SIZE], pub(crate) litlen_sub: [u32; LITLEN_SUB_SIZE], pub(crate) dist: [u32; DIST_PRIMARY_SIZE], pub(crate) dist_sub: [u32; DIST_SUB_SIZE], pub(crate) combined: [u64; COMBINED_SIZE], pub(crate) use_combined: bool, }
pub(crate) fn build_table( table: &mut [u32], sub: &mut [u32], kind: TableKind, lengths: &[u8], max_bits: u8, primary_bits: u32, ) -> Result<(), Error>
[impl DecodeTables] pub(crate) fn build_fixed(&mut self)
[impl DecodeTables] pub(crate) fn build_dynamic(&mut self, bits: &mut BitReader<'_>) -> Result<(), Error>
pub(crate) struct HuffmanOutcome { pub(crate) end: usize, pub(crate) eob: bool, }
pub(crate) fn length_only_dist( tables: &DecodeTables, bitbuf: u64, entry: u64, ) -> Option<(usize, usize, u32)>
pub(crate) fn refill(input: &[u8], in_pos: &mut usize, bitbuf: &mut u64, bitcount: &mut u32)
pub(crate) fn decode_huffman_block( bits: &mut BitReader<'_>, tables: &DecodeTables, buf: &mut [u8], mut out_pos: usize, ) -> Result<HuffmanOutcome, Error>
pub(crate) fn adler32_update(adler: u32, data: &[u8]) -> u32
pub(crate) fn adler32_portable(adler: u32, data: &[u8]) -> u32
pub(crate) fn parse_zlib_header(input: &[u8]) -> Result<&[u8], Error>
pub fn inflate(input: &[u8], size_hint: Option<usize>) -> Result<Vec<u8>, Error>
pub fn inflate_limited( input: &[u8], size_hint: Option<usize>, limit: usize, ) -> Result<Vec<u8>, Error>
pub fn inflate_reusing(input: &[u8], buf: &mut Vec<u8>) -> Result<usize, Error>
pub struct Decoder<'a> { core: InflateCore<'a>, buf: Vec<u8>, start: usize, end: usize, adler: u32, done: bool, failed: bool, }
[impl<'a> Decoder<'a>] pub fn new(input: &'a [u8]) -> Result<Self, Error>
pub struct WindowDecoder<F> { fetch: F, total: usize, window: Vec<u8>, window_start: usize, pos: usize, bitbuf: u64, bitcount: u32, tables: Option<SpareTables>, state: BlockState, buf: Vec<u8>, start: usize, end: usize, adler: u32, done: bool, failed: bool, }
[impl<F: FnMut(usize, &mut [u8]) -> Result<usize, Error>> WindowDecoder<F>] pub fn new(total: usize, fetch: F) -> Result<Self, Error>
```

## U12 flate-parallel-chain: flate/parallel/chain.rs, chain/ordered.rs (about 2490 prod, about 2500 test)

Depends on: flate-serial, flate-parallel-marker, pool (thread_count), sys::threads::wait, handoff/pauses, error.
Public: inflate_parallel, inflate_parallel_limited, inflate_chunks, inflate_chunks_bounded, inflate_chunks_windowed, OrderedReader, inflate_ordered(_with_ahead).
Stub for a first port (all in terms of U11): inflate_parallel -> inflate; inflate_parallel_limited -> inflate_limited; inflate_chunks* -> inflate then f(0, all) (nothing if empty); inflate_ordered -> serial Decoder. The Rust code itself takes this path when payload < 1 KiB or threads == 1. Check predictor/parallel and stream_image callers accept one big delivery within their budgets (memory).
Design: speculative chunk decoding with marker symbols (u16), a Plan/Shared chain state machine (redo, recovery, continuations) behind one Mutex+Condvar, worker_loop inside guarded_worker (catch_unwind, resume on the caller), spawns its own threads with std::thread::scope on each call (not the pool). inflate_capped retries with a bigger buffer on overflow and falls back to serial above the limit. ordered.rs: OrderedReader{next_slice(max)->io::Result<&[u8]>, Read, Drop stops workers}; on any failure it restarts serially and skips delivered bytes, WORKERS 3, CHUNK 384 KiB, AHEAD 8 MiB.
Error equivalence: ordered and difftests promise serial-identical output; difftests only require that damaged streams also error in parallel, NOT with the same message. inflate_parallel* can therefore report a different `flate:` string than serial on bad input (stated in the difftests header); such strings could reach stdout only if a caller propagates them. Compare on damaged PDFs.
Blood shape: hardest synchronisation in the area (scoped threads, condvar, Drop, shared &mut slices of the output buffer, pools).
Proof: flate/parallel/tests.rs (tiny chunk configs forcing markers and redo, adler_combine_matches_whole, budget tests), difftests.rs, chain/ordered_tests.rs, window tests.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// flate/parallel/chain.rs
pub use ordered::{OrderedReader, inflate_ordered, inflate_ordered_with_ahead};
pub(super) fn adler32_combine(adler1: u32, adler2: u32, len2: u64) -> u32
pub(super) struct Stats { pub(super) spec_chunks: usize, pub(super) exact_chunks: usize, pub(super) redone: usize, pub(super) capped: usize, pub(super) skipped: usize, pub(super) max_in_flight_bytes: usize, pub(super) resumes: usize, pub(super) resumed_spec_chunks: usize, }
pub(super) fn inflate_chunks_with_config_stats( input: &[u8], cfg: Config, f: &(dyn Fn(u64, &[u8]) + Sync), ) -> Result<(u64, Stats), Error>
pub(super) fn inflate_chunks_ahead( input: &[u8], cfg: Config, ahead: u64, f: &(dyn Fn(u64, &[u8]) + Sync), ) -> Result<(u64, Stats), Error>
pub(super) fn inflate_parallel_with_config( input: &[u8], size_hint: Option<usize>, cfg: Config, ) -> Result<Vec<u8>, Error>
pub fn inflate_chunks(input: &[u8], f: impl Fn(u64, &[u8]) + Sync) -> Result<u64, Error>
pub fn inflate_chunks_bounded( input: &[u8], size_hint: Option<usize>, in_flight_limit: usize, f: impl Fn(u64, &[u8]) + Sync, ) -> Result<u64, Error>
pub fn inflate_chunks_windowed( input: &[u8], size_hint: Option<usize>, in_flight_limit: usize, ahead: u64, f: impl Fn(u64, &[u8]) + Sync, ) -> Result<u64, Error>
pub fn inflate_parallel_limited( input: &[u8], size_hint: Option<usize>, limit: usize, ) -> Result<Vec<u8>, Error>
pub fn inflate_parallel(input: &[u8], size_hint: Option<usize>) -> Result<Vec<u8>, Error>
// flate/parallel/chain/ordered.rs
pub(super) struct Piece { head: Vec<u8>, tail: Vec<u8>, }
pub(super) fn deliver( shared: &Mutex<Shared<'_>>, cv: &Condvar, delivery: Delivery<'_>, pools: &Pools, )
pub struct OrderedReader<'s, 'a> { input: &'a [u8], chain: Option<Chain<'s, 'a>>, piece: Piece, at: usize, delivered: u64, serial: Option<Serial<'a>>, pools: &'static Pools, }
[impl<'s, 'a> OrderedReader<'s, 'a>] pub fn next_slice(&mut self, max: usize) -> std::io::Result<&[u8]>
pub fn inflate_ordered<T>( input: &[u8], consume: impl FnOnce(&mut OrderedReader<'_, '_>) -> T, ) -> T
pub fn inflate_ordered_with_ahead<T>( input: &[u8], ahead: usize, consume: impl FnOnce(&mut OrderedReader<'_, '_>) -> T, ) -> T
pub(super) fn inflate_ordered_with<T>( input: &[u8], cfg: Config, ahead: usize, consume: impl FnOnce(&mut OrderedReader<'_, '_>) -> T, ) -> T
```

## U13 flate-parallel-marker: flate/parallel/{marker,search,mod,window}.rs (1699 prod, 92 test)

Depends on: flate-serial (BitReader, DecodeTables), source (Source::backing_of, read_at), pool. Used only by U12 (and clear_pools by document.rs, shading.rs, stream_image.rs).
mod.rs: SERIAL_THRESHOLD 1 KiB, chunk sizes 64 B..2 MiB, MEMORY_BUDGET 300 MiB, IN_FLIGHT_BUDGET 192 MiB (96 MiB for streams over 208 MiB), Config{chunk_bytes,threads,max_output,expansion_percent,in_flight_limit}, global OnceLock pools of Vec<u16>/Vec<u8>.
window.rs: Feed reads compressed windows by pread when the input is a mapped file >= 32 MiB (keeps RSS low), max window 4 MiB, margin 256 KiB.
search.rs: find_candidate(payload, from_bit, to_bit) heuristic dynamic-block search (u128 window, static CL4_SUM, REVERSE7); false positives are handled by U12.
marker.rs: U16Buf, markers = 256 + position in the unknown 32 KiB window, decode_marker_huffman (fast and combined paths), should_switch, ResolveLut (64 KiB), resolve_adler, window_after_body, history_values.
Whole unit can be skipped by the serial stub. Blood shape: large fixed arrays, const tables, u128, global pools.
Proof: only through U12 tests; window.rs has its own tests.

Signatures (extracted by script from the source; `[impl ..]` marks the receiver; non-public items are omitted):
```rust
// flate/parallel/mod.rs
pub use chain::{
pub(super) const SERIAL_THRESHOLD: usize = 1 << 10;
pub(super) const HUGE_STREAM: usize = 208 << 20;
pub(super) const IN_FLIGHT_BUDGET: usize = 192 << 20;
pub(super) const HUGE_IN_FLIGHT_BUDGET: usize = 96 << 20;
pub(super) const U16_POOL_BUDGET: usize = 300 << 20;
pub(super) const U8_POOL_BUDGET: usize = 16 << 20;
pub(super) fn decode_reserve(max_output: usize) -> usize
pub(super) fn invalid(what: &'static str) -> Error
pub(super) struct Pools { pub(super) u16_pool: Mutex<Vec<Vec<u16>>>, pub(super) u8_pool: Mutex<Vec<Vec<u8>>>, }
pub(super) fn global_pools() -> &'static Pools
pub(crate) fn clear_pools()
pub(super) struct Config { pub(super) chunk_bytes: usize, pub(super) threads: usize, pub(super) max_output: usize, pub(super) expansion_percent: usize, pub(super) in_flight_limit: Option<usize>, }
[impl Config] pub(super) fn for_fixed_output(mut self, payload_len: usize, size_hint: Option<usize>) -> Self
pub(super) fn default_max_output(threads: usize) -> usize
pub(super) fn default_config(payload_len: usize) -> Config
// flate/parallel/window.rs
pub(super) struct Feed<'a> { pub(super) payload: &'a [u8], file: Option<(Source, usize)>, }
[impl<'a> Feed<'a>] pub(super) fn new(payload: &'a [u8]) -> Self
[impl<'a> Feed<'a>] pub(super) fn file_of(bytes: &[u8]) -> Option<(Source, usize)>
pub(super) struct Window { buf: Vec<u8>, base: usize, }
[impl Window] pub(super) fn load( &mut self, feed: &Feed<'_>, start_bit: u64, limit: Option<u64>, ) -> Option<(&[u8], u64)>
// flate/parallel/search.rs
pub(super) fn find_candidate(payload: &[u8], from_bit: u64, to_bit: u64) -> Option<u64>
// flate/parallel/marker.rs
pub(super) const HISTORY: usize = 1 << 15;
pub(super) const MARKER_BASE: u16 = 256;
pub(super) enum ChunkBody { U16 { values: Vec<u16>, start: usize, len: usize, }, Split { old: Vec<u16>, tail: Vec<u8> }, Plain(Vec<u8>), }
pub(super) struct U16Buf<'a> { values: &'a mut Vec<u16>, pub(super) len: usize, step: usize, }
[impl<'a> U16Buf<'a>] pub(super) fn new(values: &'a mut Vec<u16>, est_entries: usize) -> Result<Self, Error>
[impl<'a> U16Buf<'a>] pub(super) fn ensure(&mut self, need: usize) -> Result<(), Error>
[impl<'a> U16Buf<'a>] pub(super) fn push(&mut self, value: u16)
[impl<'a> U16Buf<'a>] pub(super) fn with_history( values: &'a mut Vec<u16>, est_entries: usize, history: &[u16], ) -> Result<Self, Error>
[impl<'a> U16Buf<'a>] pub(super) fn as_slice(&self) -> &[u16]
[impl<'a> U16Buf<'a>] pub(super) fn into_parts(self) -> (Vec<u16>, usize)
pub(super) fn copy_chunk_u16(values: &mut [u16], src: usize, dst: usize, len: usize)
pub(super) fn decode_marker_huffman( bits: &mut BitReader<'_>, tables: &DecodeTables, out: &mut U16Buf, ) -> Result<(), Error>
pub(super) fn should_switch(out: &U16Buf) -> bool
pub(super) fn should_switch_slice(slice: &[u16]) -> bool
pub(super) fn body_len(body: &ChunkBody) -> usize
pub(super) fn needs_window(body: &ChunkBody) -> bool
pub(super) fn update_window_slice(window: &mut Vec<u8>, bytes: &[u8])
pub(super) struct ResolveLut { lut: [u8; 65536], }
[impl ResolveLut] pub(super) fn new(window: &[u8]) -> Option<Self>
[impl ResolveLut] pub(super) fn resolve(&self, values: &[u16], dest: &mut [u8])
pub(super) fn resolve_adler( values: &[u16], lut: Option<&ResolveLut>, window: &[u8], dest: &mut [u8], mut adler: u32, ) -> Result<u32, Error>
pub(super) fn resolve_values_into( values: &[u16], window: &[u8], dest: &mut [u8], ) -> Result<(), Error>
pub(super) fn window_after_body( body: &ChunkBody, marks: &[u8], window: &[u8], ) -> Result<Vec<u8>, Error>
pub(super) fn history_values(values: &[u16]) -> Vec<u16>
```

