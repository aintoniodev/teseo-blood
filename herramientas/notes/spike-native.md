# spike-native: Metal, mmap/rusage, window

Blood 0.0.19, macOS arm64 (M5). Machine load was 50-60 during all runs, so wall times are noisy upper bounds.
Sources: `/tmp/teseo-blood/spikes/spike-native/{metal,gpu,gpu_thread,gpu_bad,mem,win,start_dl,start_link}`.
Build any of them with `blood build <name>.main -o m` in its directory (`mem` needs a 64 MiB `big.bin`; path hard-coded).
No C or Objective-C sources, no package dependencies.

## Answer
- **Metal**: works in pure Blood with `@objc("selector:")` ops in a local `extern service`. Keep `dlopen` + `MTLCopyAllDevices`
  (function pointer via `@indirect`), as in Rust; link only `libobjc`. `gpu/` is a port of `sys::metal` with the unmodified MSL text.
- **pkg/gpu does not fit**: read its README; it is a backend-free contract plus simulator ("Backend drivers (Metal, ...) stay outside").
- **pkg/objc not needed**: its handles are linear and closure-scoped, which is heavy here. Declare your own
  `@derive(Copy) @repr(transparent) struct Obj { priv raw: u64 }`. Its class_builder was the model for the class_addMethod calls. Read, not used.
- **mmap**: std has `std.sys.Fs.mmap_ro_fd(fd) -> std.ReadMap` + `.view_of() -> [u8]`. std has no ranged madvise for a caller's mapping, and
  `std.sys.advise_file` WillNeed/DontNeed are no-ops on macOS (read in std/sys/advise.blood). Declare the C calls.
- **Window**: use raw AppKit. pkg/ui compiles its own .m files (shell_mac.m, metal_mac.m), and grep found no magnify or file-drop
  handling in it (read, not run). `ui.desktop.open_files` offers an open dialog through desktop_mac.m (read, not run).

## Conventions
1. One `extern service` per native area. Slices pass as `(ptr, len)`; `@ptr x: [T]` passes only the pointer (then pass BYTES yourself);
   `mut out: S` is `S *`; `move s: S` is by value (MTLSize, NSRect, NSPoint worked); struct returns by value worked (NSRect, NSPoint declared; `frame` ran).
2. Nullable object result: `Option<Obj>`. `NSError **`: `mut err: Option<Obj>`.
3. An `@indirect` op makes its service unsafe to provide: `provide { std.Unsafe } { provide { Metal } { .. } }` in main.
4. Native owners are `linear struct` + `close(move g)`; callers write `defer Gpu.close(move g)`. Use `errdefer` in constructors
   (`gpu/` covers device and queue only; add it for a, b, tables and pipelines in the port).
5. Mark the service `shareable` to call it from `par_map`/`fork` workers (gpu_thread ran on a worker). Mark it only if every op is thread-safe.
6. `main` takes NO parameters. Read arguments with `std.os.args()` and `needs { std.sys.Env }`.
7. Helpers never `provide` host layers or std.Unsafe; they declare `needs`. A `@c_fn` root may provide std.Unsafe and extern services.
8. AppKit: pump `nextEventMatchingMask:` in a Blood loop so state stays in locals; callbacks write into a calloc'd `Inbox` whose
   address is in an ivar. Wrap each loop turn in an autorelease pool. Wake the loop from workers by posting an application-defined NSEvent.

## Runs
metal (715 ms first run, 60 ms second):
```
Apple M5 ok: 7 9 2005 in 59599 us
```
gpu: Teseo's whole MSL source, `general_rounds` 5001 rounds (two dispatches) then `settle`, 4096 lanes, compared with a scalar Blood loop:
```
run true same true in 141195 us      (range over 8 runs: 141 to 702 ms, includes compiling the library)
```
Only `general_rounds` and `settle` pipelines were created and run. The other four kernels compiled as part of the library but were not executed.
gpu_thread: `on worker true ok true values 1 4`. gpu_bad (typo in the MSL): `run false same false`, exit 1, no crash.

mem (64 MiB file):
```
read_ahead true, bad fd false
rss MiB: start 1 touched 65 dontneed(true) 65 release(true) 1 willneed(true) 65; same true; out-of-range refused true
cpu 7830 us, peak 65 MiB (std 65), faults 4096, disk 4096, in 0, switches 65
map_forever on 4 tasks same true
```
So on macOS DONTNEED does not lower RSS, and the MAP_FIXED remap does, as the Rust comment says. `std.perf.peak_rss_bytes()` equals ru_maxrss.
That read_ahead returned true shows the call was accepted; its effect on cold reads was not measured.

win:
```
window 10540 320.0x200.0 scale 2.0 present true after 1460582 us; drag types 1
layer pixels top (0,200,0) left (220,0,0) right (0,0,220); identical to the buffer true
drop entered 1 performed true
scroll dx 12.0 dy -30.0 precise true
dropped file: /tmp/prueba acento é.pdf
magnify 0.25
key 'a' code 0 cmd false
key 'o' code 31 cmd true
wake 1234 from another thread
visible true occlusion bit 1 app active false
resizes 1 -> 400.0x260.0; menu opens 1; close asked 1
open dialog returned 0 (0 = cancel)
```
Later start times to first present: 156 to 908 ms under load.

What these events were: scroll, magnify, key and Cmd+O were synthesized in-process and went through the real NSApp queue; resize was
`setContentSize:`; close was `performClose:`; the wake came from a forked task. The drop called our own
`performDragOperation:` with a fake NSDraggingInfo over a real private NSPasteboard. The NSOpenPanel really ran modally and was cancelled by a timer.
Pixels were read back from the CALayer with `renderInContext:`, not from the screen: `screencapture -l` failed with
"could not create image from window". No person looked at the window.

start_dl / start_link (program that never touches Metal, 3 runs each after two warm-ups):
| | instructions | max RSS |
|---|---|---|
| libobjc only | 16.8-17.2 M | 1.8 MB |
| Metal framework linked | 26.9-28.8 M | 5.8 MB |

## Errors met and fixes
| Message | Cause and fix |
|---|---|
| `service_wiring: this call needs X.Metal, which the enclosing definition does not hold` although main provides it | service has an `@indirect` op: nest inside `provide { std.Unsafe }` |
| same message, no `@indirect` | `main(args: Vec<str>)` is not a root: use `main()` + `std.os.args()` |
| `cannot provide std.Unsafe outside std ... without holding needs` | a helper provided it: move to main, or a `@c_fn` |
| `cannot provide layer std.tasks.PoolTasks in a non-entry function` | helper `needs { std.tasks.Tasks }`, main provides PoolTasks |
| `moved_read_param: cannot move out of read parameter why` | `move why: str` |
| `no method .min on u64`; `std.math.min is not bound` | `std.num.min(a, b)` |
| `no method .view_mut on std.Vec<i32>` | pass `mut v` directly where `mut [T]` is expected |
| `type_mismatch: found ?1 ... still open` on `[5; 64]` or `0` in a tuple | `[5 for _ in 0..64]`; suffix literals (`0i32`) |
| `invalid_error_type` on `fail "io"` | only error structs/enums can be failed |
| `no method println on std.sys.Stdio` | `eprintln`, or `write_out` for stdout |
| `std.vec.with_capacity`, `std.panic` not bound | `Vec.with_capacity(n)`; `assert false` |
| `assert false, "msg"` is a syntax error | assert takes no message in this form |
| `unsupported closure: a closure is second-class` | cannot store a closure in a `let`: write a named fn |
| `unhandled_failure: std.tasks.sleep raises Cancelled` | `let _ = (try std.tasks.sleep(d)).ok()` |
| link: `Undefined symbols: _objc_getClass` | `libs: ["objc"]` in Link when calling runtime functions by name |
| scroll dy was 1868375215 (no diagnostic) | wrong place for `...`: it goes before the first VARIADIC parameter. Check each variadic prototype (fcntl arg 3, CGEventCreateScrollWheelEvent wheel2) |

There is no address-of for a local. `map_forever` therefore writes the 16-byte slice header in malloc'd memory (never freed).

## Not tested
Live resize by mouse (AppKit runs a tracking loop then, so the Blood loop stops; redraw from `windowDidResize:`/`setFrameSize:` would be needed),
real trackpad/keyboard/Finder drags, choosing a file in the dialog, IME/dead keys, activation policy 0 (regular app with focus), moving between
displays, softbuffer-like repaint speed, Linux, Intel Macs, GPU speed against Rust, the four other kernels.

## Code: metal: minimal compute

`package.blood`

```blood
Package {
    name: "metalspk"
    version: "0.1.0"
    entry: "metalspk.main"
    ffi: Ffi {
        symbols: [
            "dlopen", "dlsym", "@indirect", "objc_getClass", "objc_autoreleasePoolPush", "objc_autoreleasePoolPop",
            "count", "objectAtIndex:", "retain", "release", "alloc", "init", "stringWithUTF8String:", "UTF8String",
            "setFastMathEnabled:", "newLibraryWithSource:options:error:", "newFunctionWithName:",
            "newComputePipelineStateWithFunction:error:", "newBufferWithLength:options:", "newCommandQueue",
            "contents", "commandBuffer", "computeCommandEncoder", "setComputePipelineState:",
            "setBuffer:offset:atIndex:", "setBytes:length:atIndex:", "maxTotalThreadsPerThreadgroup",
            "dispatchThreads:threadsPerThreadgroup:", "endEncoding", "commit", "waitUntilCompleted", "status",
            "name", "localizedDescription",
        ]
        macos: Link { libs: ["objc"] }
    }
}
```

`main.blood`

```blood
namespace metalspk

/// Un `id` de Objective-C. Copiable: la propiedad se lleva a mano con `release`.
@derive(Copy) @repr(transparent) pub struct Obj { priv raw: u64 }
@derive(Copy) @repr(C) pub struct Size { width: u64, height: u64, depth: u64 }
@derive(Copy) @repr(C) pub struct RawSlice { addr: u64, len: u64 }


@target(os: "macos")
extern service Metal {
    fn dlopen(path: std.ffi.CStr, mode: i32) -> u64 = "dlopen";
    fn dlsym(handle: u64, name: std.ffi.CStr) -> u64 = "dlsym";
    @indirect fn copy_devices(fp: u64) -> Option<Obj>;
    fn class(name: std.ffi.CStr) -> Option<Obj> = "objc_getClass";
    fn pool_push() -> u64 = "objc_autoreleasePoolPush";
    fn pool_pop(pool: u64) = "objc_autoreleasePoolPop";
    @objc("count") fn count(o: Obj) -> u64;
    @objc("objectAtIndex:") fn at(o: Obj, i: u64) -> Option<Obj>;
    @objc("retain") fn retain(o: Obj) -> Option<Obj>;
    @objc("release") fn release(o: Obj);
    @objc("alloc") fn alloc(c: Obj) -> Option<Obj>;
    @objc("init") fn init(o: Obj) -> Option<Obj>;
    @objc("stringWithUTF8String:") fn string(c: Obj, s: std.ffi.CStr) -> Option<Obj>;
    @objc("UTF8String") fn utf8(o: Obj) -> Option<std.ffi.CStr>;
    @objc("name") fn name(o: Obj) -> Option<Obj>;
    @objc("localizedDescription") fn describe(o: Obj) -> Option<Obj>;
    @objc("setFastMathEnabled:") fn fast_math(o: Obj, on: bool);
    @objc("newLibraryWithSource:options:error:") fn library(d: Obj, src: Obj, opt: Option<Obj>, mut err: Option<Obj>) -> Option<Obj>;
    @objc("newFunctionWithName:") fn function(l: Obj, name: Obj) -> Option<Obj>;
    @objc("newComputePipelineStateWithFunction:error:") fn pipeline(d: Obj, f: Obj, mut err: Option<Obj>) -> Option<Obj>;
    @objc("newBufferWithLength:options:") fn buffer(d: Obj, bytes: u64, options: u64) -> Option<Obj>;
    @objc("newCommandQueue") fn queue(d: Obj) -> Option<Obj>;
    @objc("contents") fn contents(b: Obj) -> std.ffi.MutPtr<i32>;
    @objc("commandBuffer") fn commands(q: Obj) -> Option<Obj>;
    @objc("computeCommandEncoder") fn encoder(c: Obj) -> Option<Obj>;
    @objc("setComputePipelineState:") fn set_pipeline(e: Obj, p: Obj);
    @objc("setBuffer:offset:atIndex:") fn set_buffer(e: Obj, b: Obj, offset: u64, index: u64);
    @objc("setBytes:length:atIndex:") fn set_u32(e: Obj, v: std.ffi.Ptr<u32>, len: u64, index: u64);
    @objc("maxTotalThreadsPerThreadgroup") fn max_threads(p: Obj) -> u64;
    @objc("dispatchThreads:threadsPerThreadgroup:") fn dispatch(e: Obj, move grid: Size, move group: Size);
    @objc("endEncoding") fn end(e: Obj);
    @objc("commit") fn commit(c: Obj);
    @objc("waitUntilCompleted") fn wait(c: Obj);
    @objc("status") fn status(c: Obj) -> u64;
}

const SOURCE: std.ffi.CStr = c"#include <metal_stdlib>
using namespace metal;
kernel void twice_plus(device int *a [[buffer(0)]], constant uint &k [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    a[i] = a[i] * 2 + int(k);
}
"

pub struct NoGpu { pub why: str }

fn need(o: Option<Obj>, move why: str) -> Obj fails { NoGpu } {
    match o { .Some(v) => v, .None => fail NoGpu { why } }
}

fn text(o: Option<Obj>) -> str needs { Metal } {
    let .Some(s) = o else { return "" }
    let .Some(c) = Metal.utf8(s) else { return "" }
    let t = c.to_str() catch { std.Malformed { .. } => "" }
    t.clone()
}

/// Aplica el kernel a `data` en el sitio.
pub fn run(mut data: Vec<i32>, k: u32) -> str needs { Metal, std.Unsafe } fails { NoGpu } {
    let lib = Metal.dlopen(c"/System/Library/Frameworks/Metal.framework/Metal", 2)
    if lib == 0 { fail NoGpu { why: "dlopen" } }
    let fp = Metal.dlsym(lib, c"MTLCopyAllDevices")
    if fp == 0 { fail NoGpu { why: "dlsym" } }
    let pool = Metal.pool_push()
    defer Metal.pool_pop(pool)
    let list = need(Metal.copy_devices(fp), "devices")?
    defer Metal.release(list)
    if Metal.count(list) == 0 { fail NoGpu { why: "no device" } }
    let dev = need(Metal.at(list, 0), "device 0")?
    let name = text(Metal.name(dev))

    let ns = need(Metal.class(c"NSString"), "NSString")?
    let opts = need(Metal.init(need(Metal.alloc(need(Metal.class(c"MTLCompileOptions"), "options class")?), "alloc")?), "init")?
    defer Metal.release(opts)
    Metal.fast_math(opts, false)
    let err: Option<Obj> = .None
    let library = match Metal.library(dev, need(Metal.string(ns, SOURCE), "source")?, .Some(opts), mut err) {
        .Some(l) => l
        .None => fail NoGpu { why: text(match err { .Some(e) => Metal.describe(e), .None => .None }) }
    }
    defer Metal.release(library)
    let func = need(Metal.function(library, need(Metal.string(ns, c"twice_plus"), "name")?), "function")?
    defer Metal.release(func)
    let pipe = need(Metal.pipeline(dev, func, mut err), "pipeline")?
    defer Metal.release(pipe)
    let queue = need(Metal.queue(dev), "queue")?
    defer Metal.release(queue)
    let n = data.len()
    let buf = need(Metal.buffer(dev, n * 4, 0), "buffer")?
    defer Metal.release(buf)
    let p = Metal.contents(buf)
    for i in 0..n { p.write_at(i, data[i]) }

    let cmds = need(Metal.commands(queue), "commands")?
    let enc = need(Metal.encoder(cmds), "encoder")?
    Metal.set_pipeline(enc, pipe)
    Metal.set_buffer(enc, buf, 0, 0)
    let kb = need(Metal.buffer(dev, 4, 0), "k")?
    defer Metal.release(kb)
    Metal.contents(kb).write(k.to_i32())
    Metal.set_u32(enc, std.ffi.Ptr.from_raw<u32>(Metal.contents(kb).raw()), 4, 1)
    Metal.dispatch(enc, Size { width: n, height: 1, depth: 1 }, Size { width: Metal.max_threads(pipe), height: 1, depth: 1 })
    Metal.end(enc)
    Metal.commit(cmds)
    Metal.wait(cmds)
    if Metal.status(cmds) != 4 { fail NoGpu { why: "command buffer failed" } }
    for i in 0..n { data[i] = p.read_at(i) }
    name
}

pub fn main() -> u8 needs { std.sys.Stdio } {
    let v: Vec<i32> = [i for i in 0..1000i32]
    let t0 = std.perf.now_ns()
    let r: Result<str, NoGpu> = provide { std.Unsafe } { provide { Metal } { try run(mut v, 7) } }
    let t1 = std.perf.now_ns()
    match r {
        .Ok(name) => {
            for i in 0..1000u64 { assert v[i] == i.to_i32() * 2 + 7 }
            std.sys.Stdio.eprintln("$name ok: ${v[0]} ${v[1]} ${v[999]} in ${(t1 - t0) / 1000} us")
            0
        }
        .Err(e) => { std.sys.Stdio.eprintln("no gpu: ${e.why}"); 1 }
    }
}
```

## Code: gpu: port of sys::metal

`package.blood`

```blood
Package {
    name: "gpu"
    version: "0.1.0"
    entry: "gpu.main"
    ffi: Ffi {
        symbols: [
            "dlopen", "memcpy", "dlsym", "@indirect", "objc_getClass", "objc_autoreleasePoolPush", "objc_autoreleasePoolPop",
            "count", "objectAtIndex:", "retain", "release", "alloc", "init", "stringWithUTF8String:", "UTF8String",
            "setFastMathEnabled:", "newLibraryWithSource:options:error:", "newFunctionWithName:",
            "newComputePipelineStateWithFunction:error:", "newBufferWithLength:options:", "newCommandQueue",
            "contents", "commandBuffer", "computeCommandEncoder", "setComputePipelineState:",
            "setBuffer:offset:atIndex:", "setBytes:length:atIndex:", "maxTotalThreadsPerThreadgroup",
            "dispatchThreads:threadsPerThreadgroup:", "endEncoding", "commit", "waitUntilCompleted", "status",
            "name", "localizedDescription",
        ]
        macos: Link { libs: ["objc"] }
    }
}
```

`main.blood`

```blood
namespace gpu

@derive(Copy) @repr(transparent) pub struct Obj { priv raw: u64 }
@derive(Copy) @repr(C) pub struct Size { width: u64, height: u64, depth: u64 }
@derive(Copy) @repr(C) pub struct RawSlice { addr: u64, len: u64 }


@target(os: "macos")
extern service Metal {
    fn dlopen(path: std.ffi.CStr, mode: i32) -> u64 = "dlopen";
    fn dlsym(handle: u64, name: std.ffi.CStr) -> u64 = "dlsym";
    @indirect fn copy_devices(fp: u64) -> Option<Obj>;
    fn class(name: std.ffi.CStr) -> Option<Obj> = "objc_getClass";
    fn copy_in(dst: std.ffi.MutPtr<u8>, @ptr src: [i32], bytes: u64) -> u64 = "memcpy";
    fn copy_out(@ptr mut dst: [i32], src: std.ffi.MutPtr<u8>, bytes: u64) -> u64 = "memcpy";
    fn pool_push() -> u64 = "objc_autoreleasePoolPush";
    fn pool_pop(pool: u64) = "objc_autoreleasePoolPop";
    @objc("count") fn count(o: Obj) -> u64;
    @objc("objectAtIndex:") fn at(o: Obj, i: u64) -> Option<Obj>;
    @objc("retain") fn retain(o: Obj) -> Option<Obj>;
    @objc("release") fn release(o: Obj);
    @objc("alloc") fn alloc(c: Obj) -> Option<Obj>;
    @objc("init") fn init(o: Obj) -> Option<Obj>;
    @objc("stringWithUTF8String:") fn string(c: Obj, s: std.ffi.CStr) -> Option<Obj>;
    @objc("UTF8String") fn utf8(o: Obj) -> Option<std.ffi.CStr>;
    @objc("name") fn name(o: Obj) -> Option<Obj>;
    @objc("localizedDescription") fn describe(o: Obj) -> Option<Obj>;
    @objc("setFastMathEnabled:") fn fast_math(o: Obj, on: bool);
    @objc("newLibraryWithSource:options:error:") fn library(d: Obj, src: Obj, opt: Option<Obj>, mut err: Option<Obj>) -> Option<Obj>;
    @objc("newFunctionWithName:") fn function(l: Obj, name: Obj) -> Option<Obj>;
    @objc("newComputePipelineStateWithFunction:error:") fn pipeline(d: Obj, f: Obj, mut err: Option<Obj>) -> Option<Obj>;
    @objc("newBufferWithLength:options:") fn buffer(d: Obj, bytes: u64, options: u64) -> Option<Obj>;
    @objc("newCommandQueue") fn queue(d: Obj) -> Option<Obj>;
    @objc("contents") fn contents(b: Obj) -> std.ffi.MutPtr<u8>;
    @objc("commandBuffer") fn commands(q: Obj) -> Option<Obj>;
    @objc("computeCommandEncoder") fn encoder(c: Obj) -> Option<Obj>;
    @objc("setComputePipelineState:") fn set_pipeline(e: Obj, p: Obj);
    @objc("setBuffer:offset:atIndex:") fn set_buffer(e: Obj, b: Obj, offset: u64, index: u64);
    @objc("setBytes:length:atIndex:") fn set_word(e: Obj, @ptr v: [u32], len: u64, index: u64);
    @objc("maxTotalThreadsPerThreadgroup") fn max_threads(p: Obj) -> u64;
    @objc("dispatchThreads:threadsPerThreadgroup:") fn dispatch(e: Obj, move grid: Size, move group: Size);
    @objc("endEncoding") fn end(e: Obj);
    @objc("commit") fn commit(c: Obj);
    @objc("waitUntilCompleted") fn wait(c: Obj);
    @objc("status") fn status(c: Obj) -> u64;
}

const SOURCE: str = r#"
#include <metal_stdlib>
using namespace metal;

// `(x, y) -> (x + y (a y + c) + k, y)`, con `table[r] = (k, c, a, m)`: el nuevo
// valor queda en el primer operando. Con `square`, `a = 1` y `c = 0` en todas.
#define ROUND(to, from, r) { float4 e = table[r]; \
    float4 factor = square ? from : fma(from, float4(e.z), float4(e.y)); \
    float4 s = fma(from, factor, to + e.x); \
    to = fma(-rint(s * inverse), float4(m), s); }

template <bool square>
static void fixed_rounds(device int4 *pa, device int4 *pb, const device float4 *table, uint count) {
    float4 x = float4(*pa), y = float4(*pb);
    const float m = table[0].w, inverse = 1.0 / m;
    uint r = 0;
    // Ocho rondas por vuelta: la GPU pierde menos en el control del bucle.
    for (; r + 7 < count; r += 8) {
        ROUND(x, y, r) ROUND(y, x, r + 1) ROUND(x, y, r + 2) ROUND(y, x, r + 3)
        ROUND(x, y, r + 4) ROUND(y, x, r + 5) ROUND(x, y, r + 6) ROUND(y, x, r + 7)
    }
    for (; r < count; r++) {
        ROUND(x, y, r)
        float4 last = x;
        x = y;
        y = last;
    }
    *pa = int4(x);
    *pb = int4(y);
}

kernel void fixed_modulus(device int *a [[buffer(0)]], device int *b [[buffer(1)]],
    const device float4 *table [[buffer(2)]], constant uint &count [[buffer(3)]],
    uint i [[thread_position_in_grid]]) {
    fixed_rounds<false>((device int4 *)a + i, (device int4 *)b + i, table, count);
}

kernel void square_modulus(device int *a [[buffer(0)]], device int *b [[buffer(1)]],
    const device float4 *table [[buffer(2)]], constant uint &count [[buffer(3)]],
    uint i [[thread_position_in_grid]]) {
    fixed_rounds<true>((device int4 *)a + i, (device int4 *)b + i, table, count);
}

kernel void mixed_modulus(device int *a [[buffer(0)]], device int *b [[buffer(1)]],
    const device float4 *table [[buffer(2)]], constant uint &count [[buffer(3)]],
    uint i [[thread_position_in_grid]]) {
    device int4 *pa = (device int4 *)a + i, *pb = (device int4 *)b + i;
    float4 x = float4(*pa), y = float4(*pb);
    for (uint r = 0; r < count; r++) {
        float4 e = table[r];
        float4 s = fma(y, fma(y, float4(e.z), float4(e.y)), x + e.x);
        float4 rest = fma(-rint(s / e.w), float4(e.w), s);
        x = y;
        y = select(rest, rest + e.w, rest < 0.0);
    }
    *pa = int4(x);
    *pb = int4(y);
}

// Rondas con máscara: solo cuentan los 16 bits bajos.
#define MASKED(to, from, r) { ushort4 e = table[2 * (r)]; \
    ushort4 s = from * (from * e.z + e.y) + e.x; \
    to = select(to ^ s, to + s, bool4(e.w != 0)); }

kernel void mask_rounds(device int *a [[buffer(0)]], device int *b [[buffer(1)]],
    const device ushort4 *table [[buffer(2)]], constant uint &count [[buffer(3)]],
    uint i [[thread_position_in_grid]]) {
    device int4 *pa = (device int4 *)a + i, *pb = (device int4 *)b + i;
    ushort4 x = ushort4(*pa), y = ushort4(*pb);
    uint r = 0;
    for (; r + 7 < count; r += 8) {
        MASKED(x, y, r) MASKED(y, x, r + 1) MASKED(x, y, r + 2) MASKED(y, x, r + 3)
        MASKED(x, y, r + 4) MASKED(y, x, r + 5) MASKED(x, y, r + 6) MASKED(y, x, r + 7)
    }
    for (; r < count; r++) {
        MASKED(x, y, r)
        ushort4 last = x;
        x = y;
        y = last;
    }
    ushort mask = table[1].x;
    *pa = int4(x & mask);
    *pb = int4(y & mask);
}

kernel void general_rounds(device int *a [[buffer(0)]], device int *b [[buffer(1)]],
    const device int4 *table [[buffer(2)]], constant uint &count [[buffer(3)]],
    uint i [[thread_position_in_grid]]) {
    device int4 *pa = (device int4 *)a + i, *pb = (device int4 *)b + i;
    int4 x = *pa, y = *pb;
    for (uint r = 0; r < count; r++) {
        int4 e = table[2 * r], f = table[2 * r + 1];
        int4 s = y * (y * e.z + e.y) + e.x;
        int4 rest = (((x ^ s) + (x & s) * e.w) % f.x) & f.z;
        x = y;
        y = rest;
    }
    *pa = x;
    *pb = y;
}

// Deja exactos los valores de un tramo modular antes de pasar al siguiente:
// `table` es `(da, db, ma, mb)`.
kernel void settle(device int *a [[buffer(0)]], device int *b [[buffer(1)]],
    const device int4 *table [[buffer(2)]], constant uint &count [[buffer(3)]],
    uint i [[thread_position_in_grid]]) {
    device int4 *pa = (device int4 *)a + i, *pb = (device int4 *)b + i;
    int4 e = table[0];
    int4 x = (*pa - e.x) % e.z, y = (*pb - e.y) % e.w;
    *pa = select(x, x + e.z, x < 0);
    *pb = select(y, y + e.w, y < 0);
}
"#

const DISPATCH_ROUNDS: u64 = 5000

@derive(Copy, Eq, Show) pub enum OpenError { NoDevice, Build }
@derive(Copy, Eq) pub enum GpuKernel { Fixed, Square, Mixed, Mask, General, Settle }

/// `table`: palabras de 16 bytes, ya como i32 (los f32 pasan por `to_bits`).
pub struct GpuStage { pub kernel: GpuKernel, pub table: Vec<i32>, pub rounds: u64 }
@derive(Copy) struct Loaded { pipeline: Obj, table: Obj, rounds: u64, stride: u64 }
/// Sin destructor: quien la abre llama a `close`. `linear` obliga a hacerlo.
pub linear struct Gpu { queue: Obj, device: Obj, stages: Vec<Loaded>, a: Obj, b: Obj, capacity: u64 }

fn GpuKernel.name(k: GpuKernel) -> std.ffi.CStr {
    match k {
        .Fixed => c"fixed_modulus"
        .Square => c"square_modulus"
        .Mixed => c"mixed_modulus"
        .Mask => c"mask_rounds"
        .General => c"general_rounds"
        .Settle => c"settle"
    }
}

fn some(o: Option<Obj>, e: OpenError) -> Obj fails { OpenError } {
    match o { .Some(v) => v, .None => fail e }
}

fn string(s: std.ffi.CStr) -> Obj needs { Metal } fails { OpenError } {
    some(Metal.string(some(Metal.class(c"NSString"), .Build)?, s), .Build)?
}

fn first_device() -> Obj needs { Metal } fails { OpenError } {
    let lib = Metal.dlopen(c"/System/Library/Frameworks/Metal.framework/Metal", 2)
    if lib == 0 { fail OpenError.NoDevice }
    let fp = Metal.dlsym(lib, c"MTLCopyAllDevices")
    if fp == 0 { fail OpenError.NoDevice }
    let list = some(Metal.copy_devices(fp), .NoDevice)?
    defer Metal.release(list)
    if Metal.count(list) == 0 { fail OpenError.NoDevice }
    some(Metal.retain(some(Metal.at(list, 0), .NoDevice)?), .NoDevice)?
}

fn compile(device: Obj) -> Obj needs { Metal } fails { OpenError } {
    let class = some(Metal.class(c"MTLCompileOptions"), .Build)?
    let options = some(Metal.init(some(Metal.alloc(class), .Build)?), .Build)?
    defer Metal.release(options)
    Metal.fast_math(options, false)
    let err: Option<Obj> = .None
    provide { std.mem.Arena } {
        let src = std.ffi.CStr.from_str(SOURCE) catch { std.Malformed { .. } => fail OpenError.Build }
        some(Metal.library(device, string(src)?, .Some(options), mut err), .Build)?
    }
}

fn pipeline(device: Obj, library: Obj, name: std.ffi.CStr) -> Obj needs { Metal } fails { OpenError } {
    let kernel = some(Metal.function(library, string(name)?), .Build)?
    defer Metal.release(kernel)
    let err: Option<Obj> = .None
    some(Metal.pipeline(device, kernel, mut err), .Build)?
}

/// `capacity` es el maximo de carriles de un `run`.
pub fn Gpu.open(stages: [GpuStage], capacity: u64) -> Gpu needs { Metal } fails { OpenError } {
    let pool = Metal.pool_push()
    defer Metal.pool_pop(pool)
    let device = first_device()?
    errdefer Metal.release(device)
    let library = compile(device)?
    defer Metal.release(library)
    let queue = some(Metal.queue(device), .Build)?
    errdefer Metal.release(queue)
    let a = some(Metal.buffer(device, capacity * 4, 0), .Build)?
    let b = some(Metal.buffer(device, capacity * 4, 0), .Build)?
    let loaded: Vec<Loaded> = []
    for s in stages {
        let bytes = s.table.len() * 4
        let table = some(Metal.buffer(device, bytes, 0), .Build)?
        let _ = Metal.copy_in(Metal.contents(table), s.table.view_of(), bytes)
        loaded.push(Loaded { pipeline: pipeline(device, library, s.kernel.name())?, table, rounds: s.rounds, stride: bytes / s.rounds })
    }
    Gpu { queue, device, stages: loaded, a, b, capacity }
}

pub fn Gpu.close(move g: Gpu) needs { Metal } {
    let Gpu { queue, device, stages, a, b, .. } = g
    for s in stages { Metal.release(s.table); Metal.release(s.pipeline) }
    for o in [a, b, queue, device] { Metal.release(o) }
}

/// Aplica las rondas en el sitio. Si devuelve `false`, `a` y `b` quedan como estaban.
pub fn Gpu.run(mut g: Gpu, mut a: [i32], mut b: [i32]) -> bool needs { Metal } {
    assert a.len == b.len && a.len % 4 == 0 && a.len <= g.capacity
    let bytes = a.len * 4
    let pool = Metal.pool_push()
    defer Metal.pool_pop(pool)
    let pa = Metal.contents(g.a)
    let pb = Metal.contents(g.b)
    let _ = Metal.copy_in(pa, a, bytes)
    let _ = Metal.copy_in(pb, b, bytes)
    let done = g.submit(a.len / 4)
    if done {
        let _ = Metal.copy_out(mut a, pa, bytes)
        let _ = Metal.copy_out(mut b, pb, bytes)
    }
    done
}

fn Gpu.submit(g: Gpu, threads: u64) -> bool needs { Metal } {
    let .Some(cmds) = Metal.commands(g.queue) else { return false }
    for s in g.stages {
        let width = Metal.max_threads(s.pipeline)
        let first: u64 = 0
        while first < s.rounds {
            let count = std.num.min(s.rounds - first, DISPATCH_ROUNDS)
            let .Some(enc) = Metal.encoder(cmds) else { return false }
            Metal.set_pipeline(enc, s.pipeline)
            Metal.set_buffer(enc, g.a, 0, 0)
            Metal.set_buffer(enc, g.b, 0, 1)
            Metal.set_buffer(enc, s.table, first * s.stride, 2)
            let word: [u32; 1] = [count.to_u32()]
            Metal.set_word(enc, word, 4, 3)
            Metal.dispatch(enc, Size { width: threads, height: 1, depth: 1 }, Size { width, height: 1, depth: 1 })
            Metal.end(enc)
            first += count
        }
    }
    Metal.commit(cmds)
    Metal.wait(cmds)
    Metal.status(cmds) == 4
}

fn check(mut a: Vec<i32>, mut b: Vec<i32>, stages: [GpuStage]) -> Result<bool, OpenError> needs { Metal } {
    try {
        let g = Gpu.open(stages, a.len())?
        defer Gpu.close(move g)
        g.run(mut a, mut b)
    }
}

pub fn main() -> u8 needs { std.sys.Stdio } {
    // Dos despachos (5001 rondas) de `general_rounds` y luego `settle`.
    let n: u64 = 4096
    let rounds: u64 = 5001
    let table: Vec<i32> = []
    for r in 0..rounds {
        let k = (r % 97).to_i32()
        for w in [k, 3 + k % 5, 1, 2, 1009, 0, -1, 0] { table.push(w) }
    }
    let a: Vec<i32> = [i % 1009 for i in 0..n.to_i32()]
    let b: Vec<i32> = [(i * 7) % 1009 for i in 0..n.to_i32()]
    let want_a: Vec<i32> = []
    let want_b: Vec<i32> = []
    for i in 0..n {
        let x = a[i]
        let y = b[i]
        for r in 0..rounds {
            let k = (r % 97).to_i32()
            let s = y * (y + 3 + k % 5) + k
            let next = (x + s) % 1009
            x = y
            y = next
        }
        want_a.push(x)
        want_b.push(y)
    }
    let stages: Vec<GpuStage> = [
        GpuStage { kernel: .General, table, rounds },
        GpuStage { kernel: .Settle, table: [0, 0, 1009, 1009], rounds: 1 },
    ]
    let t0 = std.perf.now_ns()
    let r = provide { std.Unsafe } { provide { Metal } { check(mut a, mut b, stages.view_of()) } }
    let t1 = std.perf.now_ns()
    let same = a.view_of() == want_a.view_of() && b.view_of() == want_b.view_of()
    std.sys.Stdio.eprintln("run ${r is Result.Ok(true)} same $same in ${(t1 - t0) / 1000} us")
    if same { 0 } else { 1 }
}
```

## Code: mem: mmap, madvise, read-ahead, rusage

`package.blood`

```blood
Package {
    name: "memspk"
    version: "0.1.0"
    entry: "memspk.main"
    ffi: Ffi { symbols: ["mmap", "malloc", "madvise", "fcntl", "getrusage", "getpagesize"] }
}
```

`main.blood`

```blood
namespace memspk

@derive(Copy) @repr(C) pub struct ReadAdvisory { offset: i64, count: i32 }
@derive(Copy) @repr(C) pub struct RawUsage { words: [i64; 18] }
@derive(Copy) @repr(C) pub struct RawSlice { addr: u64, len: u64 }

/// Una rebanada pasa como `(ptr, len)`: `madvise` y el `mmap` que sustituye páginas
/// reciben así un trozo del mapeo sin tocar direcciones a mano.
shareable extern service Mem {
    fn madvise(range: [u8], advice: i32) -> i32 = "madvise";
    fn remap(range: [u8], prot: i32, flags: i32, fd: i32, offset: i64) -> u64 = "mmap";
    fn map(addr: u64, len: u64, prot: i32, flags: i32, fd: i32, offset: i64) -> u64 = "mmap";
    fn malloc(n: u64) -> std.ffi.MutPtr<u8> = "malloc";
    fn getpagesize() -> i32 = "getpagesize";
    fn getrusage(who: i32, mut out: RawUsage) -> i32 = "getrusage";
    @target(os: "macos") fn read_advise(fd: i32, cmd: i32, ...mut arg: ReadAdvisory) -> i32 = "fcntl";
}

@derive(Copy, Eq) pub enum Advice { Random, Sequential, WillNeed, DontNeed }

@derive(Copy) pub struct Usage { pub cpu_us: i64, pub peak: i64, pub faults: i64, pub disk_faults: i64, pub blocks_in: i64, pub switches: i64 }

pub fn usage() -> Usage needs { Mem } {
    let raw = RawUsage { words: [0; 18] }
    if Mem.getrusage(0, mut raw) != 0 { return Usage { cpu_us: 0, peak: 0, faults: 0, disk_faults: 0, blocks_in: 0, switches: 0 } }
    let w = raw.words
    Usage {
        cpu_us: (w[0] + w[2]) * 1_000_000 + (w[1] & 0xFFFF_FFFF) + (w[3] & 0xFFFF_FFFF)
        peak: w[4], faults: w[8], disk_faults: w[9], blocks_in: w[11], switches: w[16] + w[17]
    }
}

/// `map` empieza en página (viene de mmap), así que basta alinear los desplazamientos.
pub fn advise(map: [u8], advice: Advice, from: u64, to: u64) -> bool needs { Mem } {
    if from > to || to > map.len { return false }
    if from == to { return true }
    let page = Mem.getpagesize().to_u64()
    let code: i32 = match advice { .Random => 1, .Sequential => 2, .WillNeed => 3, .DontNeed => 4 }
    Mem.madvise(map[from & ~(page - 1)..to], code) == 0
}

/// Vuelve a mapear páginas enteras encima (MAP_FIXED): dejan de ser residentes.
pub fn release(map: [u8], fd: i32, from: u64, to: u64) -> bool needs { Mem } {
    let page = Mem.getpagesize().to_u64()
    let start = (from + page - 1) & ~(page - 1)
    let end = std.num.min(to, map.len) & ~(page - 1)
    if start >= end { return true }
    Mem.remap(map[start..end], 1, 0x12, fd, start.to_i64()) != ~0u64
}

pub fn read_ahead(fd: i32, len: u64) -> bool needs { Mem } {
    let offset: u64 = 0
    while offset < len {
        let count = std.num.min(len - offset, 1u64 << 30)
        let ra = ReadAdvisory { offset: offset.to_i64(), count: count.to_i32() }
        if Mem.read_advise(fd, 44, mut ra) != 0 { return false }
        offset += count
    }
    true
}

/// El archivo entero como `[u8]` sin origen: el mapeo no se deshace nunca.
pub fn map_forever(fd: i32, len: u64) -> Option<[u8]> needs { Mem, std.Unsafe } {
    if len == 0 { return .Some(b"") }
    let addr = Mem.map(0, len, 1, 2, fd, 0)
    if addr == ~0u64 { return .None }
    let head = Mem.malloc(16).raw()
    std.ffi.MutPtr.from_raw<RawSlice>(head).write(RawSlice { addr, len })
    .Some(std.ffi.Ptr.from_raw<[u8]>(head).read())
}

fn touch(m: [u8]) -> u64 { let t: u64 = 0; let i: u64 = 0; while i < m.len { t += m[i].to_u64(); i += 4096 }; t }
fn mib(x: Option<u64>) -> u64 { (x ?? 0) >> 20 }

fn demo(path: str) needs { std.sys.Stdio, std.sys.Fs, Mem, std.Unsafe, std.tasks.Tasks } fails { std.sys.IoError, std.os.Errno } {
    let fd = std.sys.Fs.open(path, std.sys.OpenHow.Read)?
    defer std.sys.close_quiet(move fd)
    let raw = fd.borrow().raw_fd()
    let map = std.sys.Fs.mmap_ro_fd(fd)?
    defer { let _ = (try std.ReadMap.close(move map)).ok() }
    let m = map.view_of()
    std.sys.Stdio.eprintln("read_ahead ${read_ahead(raw, m.len)}, bad fd ${read_ahead(-1, 4096)}")
    let u0 = usage()
    let r0 = mib(std.perf.rss_bytes())
    let sum = touch(m)
    let r1 = mib(std.perf.rss_bytes())
    let dn = advise(m, .DontNeed, 0, m.len)
    let r2 = mib(std.perf.rss_bytes())
    let rel = release(m, raw, 0, m.len)
    let r3 = mib(std.perf.rss_bytes())
    let wn = advise(m, .WillNeed, 5000, m.len - 3)
    let r4 = mib(std.perf.rss_bytes())
    let same = touch(m) == sum
    let bad = advise(m, .Random, 0, m.len + 1)
    let u1 = usage()
    std.sys.Stdio.eprintln("rss MiB: start $r0 touched $r1 dontneed($dn) $r2 release($rel) $r3 willneed($wn) $r4; same $same; out-of-range refused ${!bad}")
    std.sys.Stdio.eprintln("cpu ${u1.cpu_us - u0.cpu_us} us, peak ${u1.peak >> 20} MiB (std ${mib(std.perf.peak_rss_bytes())}), faults ${u1.faults - u0.faults}, disk ${u1.disk_faults - u0.disk_faults}, in ${u1.blocks_in}, switches ${u1.switches - u0.switches}")
    let .Some(f) = map_forever(raw, m.len) else { return }
    {
        let ids: Vec<u64> = [0, 1, 2, 3]
        let parts = std.tasks.par_map(ids, { i => touch(f[i * 16_777_216..(i + 1) * 16_777_216]) })
        std.sys.Stdio.eprintln("map_forever on 4 tasks same ${parts[0] + parts[1] + parts[2] + parts[3] == sum}")
    }
}

pub fn main() -> u8 needs { std.sys.Stdio, std.sys.Fs } {
    provide { Mem, std.Unsafe, std.tasks.PoolTasks } {
        try { demo("/tmp/teseo-blood/spikes/spike-native/mem/big.bin")?; 0 } catch {
            std.sys.IoError { .. } => 1
            std.os.Errno { .. } => 2
        }
    }
}
```

## Code: win: AppKit window

`package.blood`

```blood
Package {
    name: "winspk"
    version: "0.1.0"
    entry: "winspk.main"
    ffi: Ffi {
        symbols: [
            "renderInContext:", "occlusionState", "isVisible", "isActive", "CGBitmapContextCreate", "CGContextScaleCTM",
            "CFDataCreate",
            "CFRelease",
            "CGColorSpaceCreateDeviceRGB",
            "CGDataProviderCreateWithCFData",
            "CGEventCreate",
            "CGEventCreateScrollWheelEvent",
            "CGEventSetDoubleValueField",
            "CGEventSetIntegerValueField",
            "CGEventSetType",
            "CGImageCreate",
            "UTF8String",
            "addItem:",
            "alloc",
            "arrayWithObject:",
            "backingScaleFactor",
            "calloc",
            "characters",
            "class_addIvar",
            "class_addMethod",
            "clearContents",
            "close",
            "count",
            "data1",
            "dateWithTimeIntervalSinceNow:",
            "draggingEntered:",
            "draggingPasteboard",
            "eventWithCGEvent:",
            "fileURLWithPath:",
            "finishLaunching",
            "firstObject",
            "frame",
            "hasPreciseScrollingDeltas",
            "init",
            "initWithContentRect:styleMask:backing:defer:",
            "initWithFrame:",
            "initWithTitle:action:keyEquivalent:",
            "keyCode",
            "keyEventWithType:location:modifierFlags:timestamp:windowNumber:context:characters:charactersIgnoringModifiers:isARepeat:keyCode:",
            "layer",
            "locationInWindow",
            "magnification",
            "makeFirstResponder:",
            "modifierFlags",
            "nextEventMatchingMask:untilDate:inMode:dequeue:",
            "objc_allocateClassPair",
            "objc_autoreleasePoolPop",
            "objc_autoreleasePoolPush",
            "objc_getClass",
            "objc_registerClassPair",
            "object_getInstanceVariable",
            "object_setInstanceVariable",
            "openPanel",
            "orderFrontRegardless",
            "orderOut:",
            "otherEventWithType:location:modifierFlags:timestamp:windowNumber:context:subtype:data1:data2:",
            "pasteboardWithUniqueName",
            "path",
            "performClose:",
            "performDragOperation:",
            "performSelector:withObject:afterDelay:inModes:",
            "postEvent:atStart:",
            "readObjectsForClasses:options:",
            "registerForDraggedTypes:",
            "registeredDraggedTypes",
            "release",
            "releaseGlobally",
            "retain",
            "runModal",
            "scrollingDeltaX",
            "scrollingDeltaY",
            "sel_registerName",
            "sendEvent:",
            "setActivationPolicy:",
            "setAllowedFileTypes:",
            "setContentSize:",
            "setContentView:",
            "setContents:",
            "setContentsScale:",
            "setDelegate:",
            "setMainMenu:",
            "setNeedsDisplay:",
            "setReleasedWhenClosed:",
            "setSubmenu:",
            "setTarget:",
            "setTitle:",
            "setWantsLayer:",
            "sharedApplication",
            "stringWithUTF8String:",
            "subtype",
            "type",
            "visor_dragging_entered",
            "visor_fake_pasteboard",
            "visor_open",
            "visor_perform_drop",
            "visor_resized",
            "visor_should_close",
            "visor_yes",
            "windowNumber",
            "writeObjects:",
        ]
        macos: Link { frameworks: ["AppKit"] }
    }
}
```

`main.blood`

```blood
namespace winspk

@derive(Copy) @repr(transparent) pub struct Obj { priv raw: u64 }
@derive(Copy) @repr(transparent) pub struct Sel { priv raw: u64 }
@derive(Copy) @repr(C) pub struct Point { x: f64, y: f64 }
@derive(Copy) @repr(C) pub struct Rect { x: f64, y: f64, w: f64, h: f64 }
@derive(Copy) @repr(C) pub struct Extent { w: f64, h: f64 }

/// Lo que los métodos de la vista dejan al bucle: un ivar apunta a este bloque.
@derive(Copy) @repr(C) pub struct Inbox { dropped: Option<Obj>, resizes: u64, opens: u64, closes: u64 }

extern service Rt {
    fn class(name: std.ffi.CStr) -> Option<Obj> = "objc_getClass";
    fn sel(name: std.ffi.CStr) -> Sel = "sel_registerName";
    fn new_class(parent: Obj, name: std.ffi.CStr, extra: u64) -> Option<Obj> = "objc_allocateClassPair";
    fn add_ivar(c: Obj, name: std.ffi.CStr, size: u64, log2: u8, types: std.ffi.CStr) -> bool = "class_addIvar";
    fn add_method(c: Obj, s: Sel, imp: u64, types: std.ffi.CStr) -> bool = "class_addMethod";
    fn register(c: Obj) = "objc_registerClassPair";
    fn set_ivar(o: Obj, name: std.ffi.CStr, v: u64) -> u64 = "object_setInstanceVariable";
    fn get_ivar(o: Obj, name: std.ffi.CStr, mut v: u64) -> u64 = "object_getInstanceVariable";
    fn pool_push() -> u64 = "objc_autoreleasePoolPush";
    fn pool_pop(pool: u64) = "objc_autoreleasePoolPop";
    fn calloc(n: u64, size: u64) -> u64 = "calloc";
    @c_symbol("visor_dragging_entered") fn imp_entered() -> std.ffi.CFn<fn(Obj, Sel, Obj) -> u64>;
    @c_symbol("visor_perform_drop") fn imp_drop() -> std.ffi.CFn<fn(Obj, Sel, Obj) -> bool>;
    @c_symbol("visor_open") fn imp_open() -> std.ffi.CFn<fn(Obj, Sel, Obj) -> ()>;
    @c_symbol("visor_resized") fn imp_resized() -> std.ffi.CFn<fn(Obj, Sel, Obj) -> ()>;
    @c_symbol("visor_should_close") fn imp_close() -> std.ffi.CFn<fn(Obj, Sel, Obj) -> bool>;
    @c_symbol("visor_yes") fn imp_yes() -> std.ffi.CFn<fn(Obj, Sel) -> bool>;
    @c_symbol("visor_fake_pasteboard") fn imp_fake() -> std.ffi.CFn<fn(Obj, Sel) -> Option<Obj>>;
}

/// Mensajes que se pueden mandar desde cualquier hilo.
shareable extern service Post {
    @objc("otherEventWithType:location:modifierFlags:timestamp:windowNumber:context:subtype:data1:data2:")
    fn other(c: Obj, kind: u64, move at: Point, flags: u64, time: f64, window: i64, ctx: Option<Obj>, subtype: i16, d1: i64, d2: i64) -> Option<Obj>;
    @objc("postEvent:atStart:") fn post(app: Obj, e: Obj, start: bool);
    fn pool_push() -> u64 = "objc_autoreleasePoolPush";
    fn pool_pop(pool: u64) = "objc_autoreleasePoolPop";
}

extern service Kit {
    @objc("alloc") fn alloc(c: Obj) -> Obj;
    @objc("init") fn init(o: Obj) -> Obj;
    @objc("retain") fn retain(o: Obj) -> Obj;
    @objc("release") fn release(o: Obj);
    @objc("sharedApplication") fn shared(c: Obj) -> Obj;
    @objc("setActivationPolicy:") fn policy(app: Obj, p: i64) -> bool;
    @objc("finishLaunching") fn finish(app: Obj);
    @objc("nextEventMatchingMask:untilDate:inMode:dequeue:") fn next(app: Obj, mask: u64, until: Obj, mode: Obj, take: bool) -> Option<Obj>;
    @objc("sendEvent:") fn send(app: Obj, e: Obj);
    @objc("setMainMenu:") fn main_menu(app: Obj, m: Obj);
    @objc("dateWithTimeIntervalSinceNow:") fn date_in(c: Obj, s: f64) -> Obj;
    @objc("stringWithUTF8String:") fn string(c: Obj, s: std.ffi.CStr) -> Obj;
    @objc("UTF8String") fn utf8(o: Obj) -> Option<std.ffi.CStr>;
    @objc("initWithContentRect:styleMask:backing:defer:") fn init_window(w: Obj, move r: Rect, style: u64, backing: u64, later: bool) -> Obj;
    @objc("initWithFrame:") fn init_view(v: Obj, move r: Rect) -> Obj;
    @objc("setTitle:") fn title(w: Obj, s: Obj);
    @objc("setContentView:") fn content(w: Obj, v: Obj);
    @objc("setDelegate:") fn delegate(w: Obj, d: Obj);
    @objc("setReleasedWhenClosed:") fn keep(w: Obj, on: bool);
    @objc("orderFrontRegardless") fn show(w: Obj);
    @objc("makeFirstResponder:") fn focus(w: Obj, v: Obj) -> bool;
    @objc("close") fn close(w: Obj);
    @objc("performClose:") fn ask_close(w: Obj, from: Option<Obj>);
    @objc("windowNumber") fn number(w: Obj) -> i64;
    @objc("backingScaleFactor") fn scale(w: Obj) -> f64;
    @objc("setContentSize:") fn resize(w: Obj, move s: Extent);
    @objc("frame") fn frame(v: Obj) -> Rect;
    @objc("setWantsLayer:") fn wants_layer(v: Obj, on: bool);
    @objc("layer") fn layer(v: Obj) -> Option<Obj>;
    @objc("setContents:") fn contents(l: Obj, image: Obj);
    @objc("setContentsScale:") fn contents_scale(l: Obj, s: f64);
    @objc("setNeedsDisplay:") fn dirty(v: Obj, on: bool);
    @objc("arrayWithObject:") fn array1(c: Obj, o: Obj) -> Obj;
    @objc("count") fn count(o: Obj) -> u64;
    @objc("firstObject") fn first(o: Obj) -> Option<Obj>;
    @objc("registerForDraggedTypes:") fn accept(v: Obj, types: Obj);
    @objc("registeredDraggedTypes") fn accepted(v: Obj) -> Obj;
    @objc("draggingPasteboard") fn board(info: Obj) -> Option<Obj>;
    @objc("readObjectsForClasses:options:") fn read(b: Obj, classes: Obj, opt: Option<Obj>) -> Option<Obj>;
    @objc("pasteboardWithUniqueName") fn new_board(c: Obj) -> Obj;
    @objc("clearContents") fn clear(b: Obj) -> i64;
    @objc("writeObjects:") fn write(b: Obj, objs: Obj) -> bool;
    @objc("releaseGlobally") fn free_board(b: Obj);
    @objc("fileURLWithPath:") fn file_url(c: Obj, p: Obj) -> Obj;
    @objc("path") fn path(u: Obj) -> Option<Obj>;
    @objc("performDragOperation:") fn drop(v: Obj, info: Obj) -> bool;
    @objc("draggingEntered:") fn entered(v: Obj, info: Obj) -> u64;
    @objc("renderInContext:") fn render(l: Obj, ctx: Obj);
    @objc("occlusionState") fn occlusion(w: Obj) -> u64;
    @objc("isVisible") fn visible(w: Obj) -> bool;
    @objc("isActive") fn active(app: Obj) -> bool;
    // Eventos.
    @objc("type") fn kind(e: Obj) -> u64;
    @objc("scrollingDeltaX") fn dx(e: Obj) -> f64;
    @objc("scrollingDeltaY") fn dy(e: Obj) -> f64;
    @objc("hasPreciseScrollingDeltas") fn precise(e: Obj) -> bool;
    @objc("magnification") fn magnification(e: Obj) -> f64;
    @objc("modifierFlags") fn flags(e: Obj) -> u64;
    @objc("keyCode") fn code(e: Obj) -> u16;
    @objc("characters") fn chars(e: Obj) -> Option<Obj>;
    @objc("locationInWindow") fn at(e: Obj) -> Point;
    @objc("subtype") fn subtype(e: Obj) -> i16;
    @objc("data1") fn data1(e: Obj) -> i64;
    @objc("eventWithCGEvent:") fn from_cg(c: Obj, e: Obj) -> Option<Obj>;
    @objc("keyEventWithType:location:modifierFlags:timestamp:windowNumber:context:characters:charactersIgnoringModifiers:isARepeat:keyCode:")
    fn key(c: Obj, kind: u64, move at: Point, flags: u64, time: f64, window: i64, ctx: Option<Obj>, chars: Obj, plain: Obj, again: bool, code: u16) -> Option<Obj>;
    // Menús y diálogo.
    @objc("initWithTitle:action:keyEquivalent:") fn init_item(i: Obj, t: Obj, action: Sel, key: Obj) -> Obj;
    @objc("setTarget:") fn target(i: Obj, t: Obj);
    @objc("addItem:") fn add(m: Obj, i: Obj);
    @objc("setSubmenu:") fn submenu(i: Obj, m: Obj);
    @objc("openPanel") fn open_panel(c: Obj) -> Obj;
    @objc("setAllowedFileTypes:") fn file_types(p: Obj, t: Obj);
    @objc("performSelector:withObject:afterDelay:inModes:") fn later(o: Obj, s: Sel, arg: Option<Obj>, delay: f64, modes: Obj);
    @objc("runModal") fn modal(p: Obj) -> i64;
    @objc("orderOut:") fn hide(p: Obj, from: Option<Obj>);
}

extern service Cg {
    fn space() -> Obj = "CGColorSpaceCreateDeviceRGB";
    fn data(alloc: u64, bytes: [u8]) -> Obj = "CFDataCreate";
    fn provider(d: Obj) -> Obj = "CGDataProviderCreateWithCFData";
    fn image(w: u64, h: u64, bpc: u64, bpp: u64, row: u64, space: Obj, info: u32, p: Obj, decode: u64, smooth: bool, intent: i32) -> Option<Obj> = "CGImageCreate";
    fn release(o: Obj) = "CFRelease";
    fn bitmap(@ptr mut px: [u8], w: u64, h: u64, bpc: u64, row: u64, space: Obj, info: u32) -> Option<Obj> = "CGBitmapContextCreate";
    fn scale(ctx: Obj, x: f64, y: f64) = "CGContextScaleCTM";
    fn scroll(src: u64, unit: u32, wheels: u32, dy: i32, ...dx: i32) -> Obj = "CGEventCreateScrollWheelEvent";
    fn event(src: u64) -> Obj = "CGEventCreate";
    fn set_type(e: Obj, kind: u32) = "CGEventSetType";
    fn set_int(e: Obj, field: u32, v: i64) = "CGEventSetIntegerValueField";
    fn set_f64(e: Obj, field: u32, v: f64) = "CGEventSetDoubleValueField";
}

fn cls(name: std.ffi.CStr) -> Obj needs { Rt } {
    match Rt.class(name) { .Some(c) => c, .None => { assert false; Obj { raw: 0 } } }
}
fn ns(s: std.ffi.CStr) -> Obj needs { Rt, Kit } { Kit.string(cls(c"NSString"), s) }
fn text(o: Option<Obj>) -> str needs { Kit } {
    let .Some(s) = o else { return "" }
    let .Some(c) = Kit.utf8(s) else { return "" }
    let t = c.to_str() catch { std.Malformed { .. } => "" }
    t.clone()
}

fn inbox(view: Obj) -> std.ffi.MutPtr<Inbox> needs { Rt, std.Unsafe } {
    let raw: u64 = 0
    let _ = Rt.get_ivar(view, c"inbox", mut raw)
    std.ffi.MutPtr.from_raw<Inbox>(raw)
}

@c_fn("visor_dragging_entered")
pub fn on_entered(this: Obj, cmd: Sel, info: Obj) -> u64 { 1 }

@c_fn("visor_perform_drop")
pub fn on_drop(this: Obj, cmd: Sel, info: Obj) -> bool {
    provide { std.Unsafe, Rt, Kit } {
        let .Some(board) = Kit.board(info) else { return false }
        let classes = Kit.array1(cls(c"NSArray"), cls(c"NSURL"))
        let .Some(urls) = Kit.read(board, classes, .None) else { return false }
        let .Some(url) = Kit.first(urls) else { return false }
        let .Some(path) = Kit.path(url) else { return false }
        let p = inbox(this)
        let b = p.read()
        b.dropped = .Some(Kit.retain(path))
        p.write(b)
        true
    }
}

@c_fn("visor_open")
pub fn on_open(this: Obj, cmd: Sel, from: Obj) {
    provide { std.Unsafe, Rt } { let p = inbox(this); let b = p.read(); b.opens += 1; p.write(b) }
}
@c_fn("visor_resized")
pub fn on_resized(this: Obj, cmd: Sel, note: Obj) {
    provide { std.Unsafe, Rt } { let p = inbox(this); let b = p.read(); b.resizes += 1; p.write(b) }
}
@c_fn("visor_should_close")
pub fn on_close(this: Obj, cmd: Sel, from: Obj) -> bool {
    provide { std.Unsafe, Rt } { let p = inbox(this); let b = p.read(); b.closes += 1; p.write(b) }
    false
}
@c_fn("visor_yes")
pub fn on_yes(this: Obj, cmd: Sel) -> bool { true }
/// Solo para la prueba: un `NSDraggingInfo` de mentira que devuelve su portapapeles.
@c_fn("visor_fake_pasteboard")
pub fn on_fake(this: Obj, cmd: Sel) -> Option<Obj> {
    provide { Rt } { let raw: u64 = 0; let _ = Rt.get_ivar(this, c"inbox", mut raw); if raw == 0 { .None } else { .Some(Obj { raw }) } }
}

/// Copia `pixels` (RGBA, w*h*4) a un CGImage y lo pone como contenido de la capa.
fn present(view: Obj, pixels: [u8], w: u64, h: u64, scale: f64) -> bool needs { Kit, Cg } {
    let space = Cg.space()
    defer Cg.release(space)
    let data = Cg.data(0, pixels)
    defer Cg.release(data)
    let provider = Cg.provider(data)
    defer Cg.release(provider)
    // kCGImageAlphaNoneSkipLast = 5: bytes R, G, B, x.
    let .Some(image) = Cg.image(w, h, 8, 32, w * 4, space, 5, provider, 0, false, 0) else { return false }
    defer Cg.release(image)
    let .Some(layer) = Kit.layer(view) else { return false }
    Kit.contents_scale(layer, scale)
    Kit.contents(layer, image)
    true
}

/// Dibuja la capa en un mapa de bits RGBA para comprobar lo que contiene.
fn read_back(view: Obj, w: u64, h: u64, scale: f64) -> Vec<u8> needs { Kit, Cg } {
    let px: Vec<u8> = [0 for _ in 0..w * h * 4]
    let space = Cg.space()
    defer Cg.release(space)
    let .Some(ctx) = Cg.bitmap(mut px, w, h, 8, w * 4, space, 1) else { return px }
    Cg.scale(ctx, scale, scale)
    if Kit.layer(view) is .Some(l) { Kit.render(l, ctx) }
    Cg.release(ctx)
    px
}

fn paint(w: u64, h: u64) -> Vec<u8> {
    let out: Vec<u8> = Vec.with_capacity(w * h * 4)
    for y in 0..h { for x in 0..w {
        // Mitad izquierda roja, derecha azul, franja verde arriba.
        if y < h / 4 { out.push(0); out.push(200); out.push(0) }
        else if x < w / 2 { out.push(220); out.push(0); out.push(0) }
        else { out.push(0); out.push(0); out.push(220) }
        out.push(255)
    } }
    out
}

fn pixel(px: [u8], w: u64, x: u64, y: u64) -> str {
    let i = (y * w + x) * 4
    "(${px[i]},${px[i + 1]},${px[i + 2]})"
}

fn say(s: str) needs { std.sys.Stdio } { std.sys.Stdio.eprintln(s) }

fn run() needs { std.sys.Stdio, Rt, Kit, Cg, Post, std.Unsafe, std.tasks.Tasks } {
    let pool = Rt.pool_push()
    defer Rt.pool_pop(pool)
    let t0 = std.perf.now_ns()
    let app = Kit.shared(cls(c"NSApplication"))
    // 1 = accessory: ni Dock ni robar el foco. El visor real usa 0 (regular).
    let _ = Kit.policy(app, 1)

    let .Some(vc) = Rt.new_class(cls(c"NSView"), c"TeseoView", 0) else { say("class exists"); return }
    assert Rt.add_ivar(vc, c"inbox", 8, 3, c"^v")
    assert Rt.add_method(vc, Rt.sel(c"draggingEntered:"), Rt.imp_entered().raw(), c"Q@:@")
    assert Rt.add_method(vc, Rt.sel(c"performDragOperation:"), Rt.imp_drop().raw(), c"B@:@")
    assert Rt.add_method(vc, Rt.sel(c"openDocument:"), Rt.imp_open().raw(), c"v@:@")
    assert Rt.add_method(vc, Rt.sel(c"windowDidResize:"), Rt.imp_resized().raw(), c"v@:@")
    assert Rt.add_method(vc, Rt.sel(c"windowShouldClose:"), Rt.imp_close().raw(), c"B@:@")
    assert Rt.add_method(vc, Rt.sel(c"acceptsFirstResponder"), Rt.imp_yes().raw(), c"B@:")
    Rt.register(vc)

    let view = Kit.init_view(Kit.alloc(vc), Rect { x: 0.0, y: 0.0, w: 320.0, h: 200.0 })
    let _ = Rt.set_ivar(view, c"inbox", Rt.calloc(1, std.mem.size_of<Inbox>()))
    let box = inbox(view)
    let win = Kit.init_window(Kit.alloc(cls(c"NSWindow")), Rect { x: 200.0, y: 200.0, w: 320.0, h: 200.0 }, 15, 2, false)
    Kit.keep(win, false)
    Kit.title(win, ns(c"Teseo spike"))
    Kit.wants_layer(view, true)
    Kit.content(win, view)
    Kit.delegate(win, view)
    let _ = Kit.focus(win, view)
    Kit.accept(view, Kit.array1(cls(c"NSArray"), ns(c"public.file-url")))

    // Barra de menus: Archivo > Abrir (Cmd+O).
    let bar = Kit.init(Kit.alloc(cls(c"NSMenu")))
    let top = Kit.init(Kit.alloc(cls(c"NSMenuItem")))
    let menu = Kit.init(Kit.alloc(cls(c"NSMenu")))
    let item = Kit.init_item(Kit.alloc(cls(c"NSMenuItem")), ns(c"Abrir"), Rt.sel(c"openDocument:"), ns(c"o"))
    Kit.target(item, view)
    Kit.add(menu, item)
    Kit.submenu(top, menu)
    Kit.add(bar, top)
    Kit.main_menu(app, bar)
    Kit.finish(app)

    let sf = Kit.scale(win)
    let f = Kit.frame(view)
    let w = (f.w * sf).to_u64()
    let h = (f.h * sf).to_u64()
    let px = paint(w, h)
    let ok = present(view, px.view_of(), w, h, sf)
    Kit.show(win)
    say("window ${Kit.number(win)} ${f.w}x${f.h} scale $sf present $ok after ${(std.perf.now_ns() - t0) / 1000} us; drag types ${Kit.count(Kit.accepted(view))}")

    let back = read_back(view, w, h, sf)
    say("layer pixels top ${pixel(back, w, 5, 5)} left ${pixel(back, w, 5, h - 5)} right ${pixel(back, w, w - 5, h - 5)}; identical to the buffer ${back.view_of() == px.view_of()}")

    // Eventos sinteticos, dentro del proceso.
    let events = cls(c"NSEvent")
    let num = Kit.number(win)
    let wheel = Cg.scroll(0, 0, 2, -30, 12)
    let .Some(we) = Kit.from_cg(events, wheel) else { return }
    Post.post(app, we, false)
    let z = Cg.event(0)
    Cg.set_type(z, 29)
    Cg.set_int(z, 110, 8)
    Cg.set_f64(z, 113, 0.25)
    let .Some(ze) = Kit.from_cg(events, z) else { return }
    Post.post(app, ze, false)
    let zero = Point { x: 0.0, y: 0.0 }
    let .Some(ke) = Kit.key(events, 10, zero, 0, 0.0, num, .None, ns(c"a"), ns(c"a"), false, 0) else { return }
    Post.post(app, ke, false)
    let .Some(co) = Kit.key(events, 10, zero, 1 << 20, 0.0, num, .None, ns(c"o"), ns(c"o"), false, 31) else { return }
    Post.post(app, co, false)
    Kit.resize(win, Extent { w: 400.0, h: 260.0 })
    Kit.ask_close(win, .None)

    // Arrastre con un NSDraggingInfo de mentira y un portapapeles propio.
    let .Some(dc) = Rt.new_class(cls(c"NSObject"), c"FakeDrag", 0) else { return }
    assert Rt.add_ivar(dc, c"inbox", 8, 3, c"^v")
    assert Rt.add_method(dc, Rt.sel(c"draggingPasteboard"), Rt.imp_fake().raw(), c"@@:")
    Rt.register(dc)
    let drag = Kit.init(Kit.alloc(dc))
    let board = Kit.new_board(cls(c"NSPasteboard"))
    let _ = Kit.clear(board)
    let _ = Kit.write(board, Kit.array1(cls(c"NSArray"), Kit.file_url(cls(c"NSURL"), ns(c"/tmp/prueba acento é.pdf"))))
    let _ = Rt.set_ivar(drag, c"inbox", board.raw)
    say("drop entered ${Kit.entered(view, drag)} performed ${Kit.drop(view, drag)}")
    Kit.free_board(board)

    let mode = ns(c"kCFRunLoopDefaultMode")
    scope {
        // Un hilo despierta al bucle, como el proxy de winit.
        let waker = fork {
            let _ = (try std.tasks.sleep(std.time.millis(700))).ok()
            let p = Post.pool_push()
            defer Post.pool_pop(p)
            match Post.other(events, 15, Point { x: 0.0, y: 0.0 }, 0, 0.0, 0, .None, 77, 1234, 0) {
                .Some(e) => Post.post(app, e, false)
                .None => ()
            }
        }
        let woken = false
        let end = std.perf.now_ns() + 1_500_000_000
        while std.perf.now_ns() < end {
            let turn = Rt.pool_push()
            defer Rt.pool_pop(turn)
            let left = (end - std.num.min(end, std.perf.now_ns())).to_f64() / 1e9
            let .Some(e) = Kit.next(app, ~0u64, Kit.date_in(cls(c"NSDate"), left), mode, true) else { continue }
            match Kit.kind(e) {
                22 => say("scroll dx ${Kit.dx(e)} dy ${Kit.dy(e)} precise ${Kit.precise(e)}")
                30 => say("magnify ${Kit.magnification(e)}")
                10 => say("key '${text(Kit.chars(e))}' code ${Kit.code(e)} cmd ${(Kit.flags(e) >> 20) & 1 == 1}")
                15 => if Kit.subtype(e) == 77 && !woken { woken = true; say("wake ${Kit.data1(e)} from another thread"); break }
                _ => ()
            }
            Kit.send(app, e)
            let b = box.read()
            if b.dropped is .Some(p) { say("dropped file: ${text(.Some(p))}"); Kit.release(p); b.dropped = .None; box.write(b) }
        }
        std.tasks.Task.join_ok(move waker)
    }
    say("visible ${Kit.visible(win)} occlusion bit ${(Kit.occlusion(win) >> 1) & 1} app active ${Kit.active(app)}")
    let b = box.read()
    let g = Kit.frame(view)
    say("resizes ${b.resizes} -> ${g.w}x${g.h}; menu opens ${b.opens}; close asked ${b.closes}")

    // Dialogo de abrir, que se cancela solo.
    let panel = Kit.open_panel(cls(c"NSOpenPanel"))
    Kit.file_types(panel, Kit.array1(cls(c"NSArray"), ns(c"pdf")))
    Kit.later(panel, Rt.sel(c"cancel:"), .None, 0.4, Kit.array1(cls(c"NSArray"), ns(c"NSModalPanelRunLoopMode")))
    say("open dialog returned ${Kit.modal(panel)} (0 = cancel)")
    Kit.hide(panel, .None)
    Kit.close(win)
}

pub fn main() -> u8 needs { std.sys.Stdio } {
    provide { std.Unsafe, Rt, Kit, Cg, Post, std.tasks.PoolTasks } { run() }
    0
}
```

## Code: gpu_thread main (rest identical to gpu, with `shareable extern service Metal`)

```blood
pub fn main() -> u8 needs { std.sys.Stdio } {
    let main_id = std.perf.thread_id()
    let r = provide { std.Unsafe } { provide { Metal, std.tasks.PoolTasks } {
        let jobs: Vec<i32> = [1, 2]
        std.tasks.par_map(jobs, { j =>
            if j == 1 {
                let a: Vec<i32> = [5 for _ in 0..64]
                let b: Vec<i32> = [6 for _ in 0..64]
                let st: Vec<GpuStage> = [GpuStage { kernel: .Settle, table: [1, 2, 3, 5], rounds: 1 }]
                let ok = check(mut a, mut b, st.view_of())
                (std.perf.thread_id(), ok is Result.Ok(true), a[63], b[63])
            } else { (std.perf.thread_id(), false, 0i32, 0i32) }
        })
    } }
    let (tid, ok, x, y) = r[0]
    std.sys.Stdio.eprintln("on worker ${tid != main_id} ok $ok values $x $y")
    0
}
```
