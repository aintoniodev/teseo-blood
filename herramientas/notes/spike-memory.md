# spike-memory: memory and sharing conventions

Blood v0.0.19, macOS arm64 (M5), 2026-12-23. Everything under "Code" compiled, and its 8 tests passed in dev and in
`--release` (7 release runs). The package is `/tmp/teseo-blood/spikes/spike-memory/pkg`: run `blood test` there,
or `blood build tmem.main -o tmem`. `old/` holds two rejected designs. Probes are in `probe2` (only the last one is left there).

## The convention

1. **Data is `Copy` and made of slices.** `Arc<[T]>`, `Box<[T]>`, `Vec<T>` that no longer changes -> `[T]`. `Arc<T>`, `Box<T>` -> `[T]` of
   one item, read as `x[0]`. Build with a `Vec`, then `a.keep(move v)`.
2. **One `mem.Arena` per document**, 16 bytes, `Copy`. Worker `w` uses `a.on(w)`. `a.close()` frees all of it.
3. **`needs { mem.Mem }` only where something is allocated.** Reading `[T]` or `Cache.get` / `Once.get` needs nothing.
   `Mem` is a bundle of `mem.Sys` and `std.Unsafe`. A root writes `provide { mem.Sys, std.Unsafe }`: `provide { mem.Mem }` is refused.
4. **Every function that returns arena data says `from {}`**: `-> Obj from {} needs { mem.Mem }`. Without it the compiler ties the
   result to the parameters, above all to a `mut` receiver.
5. **Workers that allocate are started with `par.run`, not `std.tasks`.** The compiler never lets `std.Unsafe` into a `par_map` or
   `fork` worker. A thread entry marked `@c_fn` is a root and may provide it. One `Job` variant and one arm per parallel region.
   Work that only reads and returns owned or `Copy` values can stay in `par_map`.
6. **Object cache = `mem.Cache<T>`** (one atomic word per object number, no lock, two workers may compute the same value).
   **`OnceLock` = `mem.Once<T>`** (locks, computes once, traps if it re-enters itself).
7. **Scratch = `Vec` locals of the worker's `run` function, passed as `mut`** (see `jobs.Names`). Inside a `mut` struct whose methods
   return slices use `mem.List<T>`, which is plain bits.
8. **Structs that are passed as `mut` and return slices hold no `[T]` and no `Vec<T>`**: `mem.Held<u8>` for the input, `mem.List<T>` for stacks.
9. **Short borrows stay plain Blood**: `struct Rows { data: [u8], width: u64 }` over a local `Vec` needs no arena, and the compiler checks it.

### Handle or ambient service
Both work and cost the same. `mem.Doc` (stateful layer `mem.Doc.Of(a)`) removes the `a` parameter: `mem.keep(move v)` with
`needs { mem.DocMem }`. The handle is what the lexer, caches and workers here use. Recommended: the handle, stored in the structs that
allocate, because `Cache.put` and `Once.get_or` must receive the arena of their own document and a wrong ambient one would dangle.

## Limits and risks

- `[T]` without origin is unchecked: after `close` a read is a segmentation fault (checked by hand: SIGSEGV, exit 139).
- `Arena.hold` is an unchecked promise that the slice lives as long as the document.
- 1 GiB of address space per worker (`SHARD_BYTES`), 32 workers. Past it, `assert` traps with exit code 101 (checked). More space costs time in open + close:
  4 GiB 290 us, 1 GiB 90 us, 256 MiB 43 us of CPU.
- Memory is never reused before `close`. A decoded page that is temporary belongs in a `Vec`, not in the arena.
- Every thread `par.run` starts leaves about 18 KB behind (RSS 2 MB -> 186 MB after 1000 regions of 7 threads). Fine for a few regions
  per document; keep a persistent pool if there are thousands.
- A trap in a worker ends the process. Nothing here catches it.
- `Cache` copies the value out: keep `T` small (put big records behind a `[T]` of one).

## Measurements

The machine had a load of 40 to 100, so these are instructions retired and CPU time (`/usr/bin/time -l`), `(run(n) - run(0)) / n`, best CPU of 3. CPU time has a 10 ms step.

| Operation | instr | CPU ns |
|---|---|---|
| `a.one(u64)` | 51 | 4 |
| `a.dup` 16 bytes | 83 | 6 |
| `a.dup` 100 bytes | 154 | 14 |
| `mem.dup` 16 bytes, ambient service | 84 | 6 |
| `a.keep` of a new `Vec` of 3 `Obj` | 336 | 20 |
| std `Vec<u8>` of 16 bytes, freed at once | 318 | 14.5 |
| std `Vec<u8>` of 16 bytes, all kept | 551 | 42 |
| `List.push` / `Vec.push` | 18 / 11 | 0.8 to 1 / 0.8 |
| `Cache.put` (cold pages) | 136 | 10 |
| `Cache.get`, 65536 keys | 26 | 3.5 |
| `Mutex<Map>` get, 65536 keys, no contention | 257 | 33 |
| `Once.get_or`, already computed (before `Arena` became plain bits) | 34 | 1.6 |
| `a.dup` 32 bytes, 1 thread / 8 threads | 75 / 78 | 6.5 / 7 |
| `Arena.open` + `close` | 890,000 | 87,000 |
| `par.run`, 8 threads, nothing to do | 1,300,000 | 260,000 |

The first pages of the arena are included, so small allocations pay for page faults too.

Lexer against the Rust `src/syntax.rs` (same file compiled with `rustc -O -C overflow-checks=yes`, objects leaked in both), 12 rounds:

| File | Blood | Rust |
|---|---|---|
| arbol_hondo.pdf, 600,036 objects | 2393 Minstr, 0.14 s | 4815 Minstr, 0.31 s |
| longitud_cadena.pdf, 805,368 objects | 1801 Minstr, 0.10 s | 3014 Minstr, 0.18 s |

Part of that comes from the design: names and strings without escapes are pieces of the input here, and Rust copies them.

Output of both (tree, error text, error offset, final position) was byte-identical on 34 real PDFs (55,836 objects, final code) and on 80,000 generated
objects, 37,974 of them errors.

## Compiler refusals and their fixes

| Message | Cause | Fix |
|---|---|---|
| ``service_wiring: `std.Unsafe` cannot be captured by a `par_map` / parallel task closure`` | `std.Unsafe` is not shareable, not even inside a `shareable` layer (`layer_service_mismatch`) | `par.run`: threads whose `@c_fn` entry provides it |
| `cannot provide ... inside a par_map` | wiring inside the closure | same |
| ``an `@export` function is a native library root: calling it from Blood ...`` | calling the `@c_fn`/`@export` root directly | only C (`pthread_create`) calls it |
| `[check] unsupported construct: provide` | `provide { Bundle }` with an extern service and `std.Unsafe` | list the services in `provide`; the bundle works in `needs` |
| `BorrowedReturn: function returns a borrowed register as owned` | returning a struct that holds a slice made from a local `Vec` passed as `[T]` | `a.keep(move v)`, not `a.dup(v)` |
| `LenderKilled: lender was overwritten or dropped while a loan was live` | a `mut` struct with a `[u8]`, `[Struct with slices]` or `Vec<T>` field, whose method returned a slice you still hold | `mem.Held<T>` / `mem.List<T>` fields |
| ``live_view: cannot mutate `lx` because it borrows ...`` | same, at the front end: the result is tied to the receiver | `from {}` on the method |
| `view_escapes` on `input[a..b]` with `input` a local | cutting a local slice ties the piece to the local | `mem.sub(input, a, b)` |
| `view_escapes` on `[]` or a `const` array inside a returned value | they are temporaries (`b"text"` is fine) | `a.keep([])` |
| `view_escapes` through a cache closure | `make: () -> T from { make }` ties the value to the captures | `make: () -> T from {}`, and `from {}` on the function it calls |
| `result borrows param N, which its from does not name` on a `t: Token` parameter | returning part of a parameter | name it, or read the token inside the function |
| `a value that is kept ... must be owned` on `let x = o.clone()` | an enum with slices in a local that is reassigned and then returned | reassign the plain-bits part (the `ObjRef`), return the fresh value |
| the same on `f()[i].fetch_add(..)` | atomic reached through a call result | `let s = f()` first |
| `convention_mismatch: takes argument by move, but this argument is view` | generic `T: std.Copy` parameter handed to a `move` parameter | `x.clone()` |
| `invalid_copy: field holds a type not declared @derive(Copy)` | `Pool<Atomic<u64>>` in a `Copy` struct | hold `[Atomic<u64>]` |
| `second-class closure` inside `par_map` or when a closure calls its caller's closure | nested closures | move the inner call to a named `fn` |
| `trait_impl: no impl of Portable` | `Mutex<Vec<Obj>>` with `Obj` holding slices | `Mutex` only for owned data; `Cache` for `Copy` data |
| `reserved_copy: copy` | a method named `copy` | `dup` |
| `inside a function a constant is a let` | `const` in a body | move it out |
| `trait method cannot declare needs` | traits are pure | plain functions |
| `service` with a generic operation: `not_built_yet` | extern and Blood services alike | a plain generic function that `needs` the service |
| `@inline(never) is redundant beside @cold` | both together | `@cold` only |

Ideas that do not work: `@repr(C, union)` to turn an address into a slice (members must be plain C data); extern `memcpy` taking `[Obj]` (check passes on
the declaration, calls are refused when the items hold slices); writing through a `[T]` field of a borrowed struct; naming the failure row `E` in a type.

## Code

### package.blood

```blood
Package {
    name: "tmem"
    version: "0.1.0"
    entry: "tmem.main"
    ffi: Ffi { symbols: ["mmap", "munmap", "memcpy", "pthread_mutexattr_init", "pthread_mutexattr_settype", "pthread_mutex_init", "pthread_mutex_lock", "pthread_mutex_unlock", "pthread_create", "pthread_join", "pthread_attr_init", "pthread_attr_setstacksize", "pthread_attr_destroy", "tmem_worker"] }
}
```

### mem.blood

```blood
/// Memory that lives as long as a document. It replaces `Arc`, `OnceLock` and `Mutex<HashMap>`.
///
/// `keep` returns a plain `[T]` with no origin: it is `Copy`, goes in any struct and is read from any thread with
/// no `needs`. Nothing is freed one by one; `Arena.close` gives everything back at once.
///
/// It is one big reservation of address space, split between workers. A page costs memory only once it is written.
/// Allocating is an atomic add on the worker's own counter, which nobody else touches, and a `memcpy`.
namespace mem

pub extern service Sys {
    fn map(at: u64, bytes: u64, prot: i32, flags: i32, fd: i32, off: i64) -> u64 = "mmap";
    fn unmap(at: u64, bytes: u64) -> i32 = "munmap";
    fn copy(to: u64, from: u64, bytes: u64) -> u64 = "memcpy";
    fn kind_init(kind: u64) -> i32 = "pthread_mutexattr_init";
    fn kind_set(kind: u64, value: i32) -> i32 = "pthread_mutexattr_settype";
    fn lock_init(lock: u64, kind: u64) -> i32 = "pthread_mutex_init";
    fn lock(lock: u64) -> i32 = "pthread_mutex_lock";
    fn unlock(lock: u64) -> i32 = "pthread_mutex_unlock";
}

/// What a function that allocates writes in `needs`. Reading needs nothing.
/// A root provides it as `provide { mem.Sys, std.Unsafe } { .. }`: a bundle does not work there.
pub bundle Mem = { Sys, std.Unsafe }

/// Workers beyond this many share counters, which is slower but still right.
priv const SHARDS: u64 = 32
/// Address space per worker: 1 GiB. Running out of it traps. Opening and closing cost time in proportion: 90 us like this.
priv const SHARD_BYTES: u64 = 1073741824
/// The first bytes of the reservation hold the counters' header, a spare header, and the counters 128 bytes apart.
priv const HEAD_BYTES: u64 = 16384

@derive(Copy) @repr(C) priv struct RawSlice { addr: u64, len: u64 }

/// A `Copy` handle to a document's memory, for one worker. It is plain bits, so any struct may hold it.
@derive(Copy) pub struct Arena { priv base: u64, priv shard: u64 }

/// `len` items at `addr` as a slice without origin. `via` is 16 writable bytes, which may be `addr` itself.
@inline
priv fn slice_at<T: ?Discard>(via: u64, addr: u64, len: u64) -> [T] needs { std.Unsafe } {
    std.ffi.MutPtr.from_raw<RawSlice>(via).write(RawSlice { addr, len })
    std.ffi.Ptr.from_raw<[T]>(via).read()
}
/// The address of a slice's first item.
@inline
priv fn addr_of<T>(via: u64, s: [T]) -> u64 needs { std.Unsafe } {
    std.ffi.MutPtr.from_raw<[T]>(via).write(s.clone())
    std.ffi.Ptr.from_raw<RawSlice>(via).read().addr
}

/// Reserves a document's memory: one system call, and one page really used.
pub fn Arena.open() -> Arena needs { Mem } {
    let bytes = SHARDS * SHARD_BYTES
    // MAP_PRIVATE | MAP_ANON | MAP_NORESERVE, whose values each system picks; 3 is read and write.
    let flags: i32 = if std.os.target() is .MacOs { 0x1042 } else { 0x4022 }
    let base = Sys.map(0, bytes, 3, flags, -1, 0)
    assert base != std.u64.MAX
    let next = base + 1024
    for w in 0..SHARDS { std.ffi.MutPtr.from_raw<u64>(next).write_at(w * 16, base + w * SHARD_BYTES + HEAD_BYTES) }
    std.ffi.MutPtr.from_raw<RawSlice>(base).write(RawSlice { addr: next, len: SHARDS * 16 })
    Arena { base, shard: 0 }
}

/// Gives back everything at once. Reading any slice of this arena afterwards is a segmentation fault.
pub fn Arena.close(a: Arena) needs { Mem } {
    let rc = Sys.unmap(a.base, SHARDS * SHARD_BYTES)
    assert rc == 0
}

/// The same memory for worker `w`: give each worker its own so they never wait for each other.
pub fn Arena.on(a: Arena, w: u64) -> Arena { Arena { shard: w % SHARDS, ..a } }

/// Bytes handed out so far, by all workers.
pub fn Arena.used(a: Arena) -> u64 needs { Mem } {
    let next = a.counters()
    let n: u64 = 0
    for w in 0..SHARDS { n += next[w * 16].load(.Relaxed) - (a.base + w * SHARD_BYTES + HEAD_BYTES) }
    n
}

/// Each worker's next free address.
@inline
priv fn Arena.counters(a: Arena) -> [Atomic<u64>] from {} needs { Mem } { std.ffi.Ptr.from_raw<[Atomic<u64>]>(a.base).read() }

/// `bytes` zeroed bytes, 16-aligned, never fewer than 16.
@inline
priv fn Arena.take(a: Arena, bytes: u64) -> u64 needs { Mem } {
    let n = if bytes < 16 { 16 } else { (bytes + 15) & ~15u64 }
    let next = a.counters()
    let at = next[a.shard * 16].fetch_add(n, .Relaxed)
    assert at + n <= a.base + (a.shard + 1) * SHARD_BYTES
    at
}

/// Copies `xs` to `to`, a new block of the arena, through whose first bytes its header goes before the items land.
@inline
priv fn fill<T: std.Copy>(to: u64, xs: [T]) needs { Mem } {
    let from = addr_of<T>(to, xs)
    let _ = Sys.copy(to, from, xs.len() * std.mem.size_of<T>())
}

/// Copies a slice into the arena: for a literal or a slice the function was given. For a `Vec` of its own use `keep`.
@inline
pub fn Arena.dup<T: std.Copy>(a: Arena, xs: [T]) -> [T] from {} needs { Mem } {
    let to = a.take(xs.len() * std.mem.size_of<T>())
    let out = slice_at<T>(to, to, xs.len())
    fill(to, xs)
    out
}

/// Turns a finished `Vec` into a slice of the arena: `Arc<[T]>::from(vec)`. The compiler refuses to return, inside a
/// struct, a `dup` of a local `Vec`; `keep` takes the `Vec` and has no such trouble.
@inline
pub fn Arena.keep<T: std.Copy>(a: Arena, move xs: Vec<T>) -> [T] from {} needs { Mem } {
    let to = a.take(xs.len() * std.mem.size_of<T>())
    let out = slice_at<T>(to, to, xs.len())
    fill<T>(to, xs)
    out
}

/// Copies one value: what was `Arc<T>` or `Box<T>` is a field `[T]`, read as `x[0]`.
@inline
pub fn Arena.one<T: std.Copy>(a: Arena, x: T) -> [T] from {} needs { Mem } {
    let to = a.take(std.mem.size_of<T>())
    let out = slice_at<T>(to, to, 1)
    std.ffi.MutPtr.from_raw<T>(to).write(x.clone())
    out
}

/// A slice kept as plain bits, for a field of a struct that is passed as `mut`.
///
/// The compiler ties what a `mut x` method returns to every slice `x` can reach, so a lexer with a `[u8]` field could
/// not move on while the caller holds a token. A slice read back with `get` has no origin and is tied to nothing.
@derive(Copy) pub struct Held<T> { priv at: u64 }

/// An unchecked promise that `xs` lives as long as the arena: it must be the mapped file or a slice of the arena.
pub fn Arena.hold<T>(a: Arena, xs: [T]) -> Held<T> needs { Mem } {
    let at = a.take(16)
    std.ffi.MutPtr.from_raw<[T]>(at).write(xs.clone())
    Held { at }
}
@inline
pub fn Held.get<T>(h: Held<T>) -> [T] from {} needs { Mem } { std.ffi.Ptr.from_raw<[T]>(h.at).read() }

/// `xs[from..to]` for returning or storing: the compiler ties a slice cut from a local variable to that variable.
@inline
pub fn sub<T>(xs: [T], from: u64, to: u64) -> [T] { xs[from..to] }

/// `n` zeroed items. Only for types whose zero bytes are a valid value: numbers, `Atomic`, `Mutex` of a number.
/// Untouched pages cost no memory.
pub fn Arena.zeroed<T: ?Discard>(a: Arena, n: u64) -> [T] needs { Mem } {
    let via = a.take(16)
    slice_at<T>(via, a.take(n * std.mem.size_of<T>()), n)
}

// Lists that grow inside the arena.

/// A growable list whose memory is the arena's: a `Vec` that is plain bits. Use it for scratch and for building slices
/// inside a struct passed as `mut`: a struct that owns a `Vec<T>` cannot have methods that return a `[T]`.
/// Growing leaves the old block behind, so a list wastes at most as much as it uses.
@derive(Copy) pub struct List<T> { priv at: u64, priv len: u64, priv cap: u64 }

pub fn List.new<T>() -> List<T> { List { at: 0, len: 0, cap: 0 } }
@inline pub fn List.len<T>(l: List<T>) -> u64 { l.len }
@inline pub fn List.clear<T>(mut l: List<T>) { l.len = 0 }
@inline pub fn List.truncate<T>(mut l: List<T>, len: u64) { if len < l.len { l.len = len } }

/// Room for `more` items. The 16 bytes before the items are for `view`'s header.
@cold
priv fn List.grow<T: std.Copy>(mut l: List<T>, a: Arena, more: u64) needs { Mem } {
    let cap = std.num.max(std.num.max(l.cap * 2, l.len + more), 8)
    let at = a.take(16 + cap * std.mem.size_of<T>()) + 16
    if l.len != 0 { let _ = Sys.copy(at, l.at, l.len * std.mem.size_of<T>()) }
    l.at = at
    l.cap = cap
}
@inline
pub fn List.push<T: std.Copy>(mut l: List<T>, a: Arena, x: T) needs { Mem } {
    if l.len == l.cap { l.grow(a, 1) }
    std.ffi.MutPtr.from_raw<T>(l.at).write_at(l.len, x.clone())
    l.len += 1
}
@inline
pub fn List.get<T: std.Copy>(l: List<T>, i: u64) -> T from {} needs { Mem } {
    assert i < l.len
    std.ffi.Ptr.from_raw<T>(l.at).read_at(i)
}
@inline
pub fn List.set<T: std.Copy>(l: List<T>, i: u64, x: T) needs { Mem } {
    assert i < l.len
    std.ffi.MutPtr.from_raw<T>(l.at).write_at(i, x.clone())
}
/// The items, without copying them. Final only if the list is not written again.
@inline
pub fn List.view<T: std.Copy>(l: List<T>, a: Arena) -> [T] from {} needs { Mem } {
    if l.cap == 0 { return slice_at<T>(a.take(16), 0, 0) }
    slice_at<T>(l.at - 16, l.at, l.len)
}
/// Copies the items from `from` on into the arena for good and removes them: the list goes on as a stack.
@inline
pub fn List.drain<T: std.Copy>(mut l: List<T>, a: Arena, from: u64) -> [T] from {} needs { Mem } {
    assert from <= l.len
    let n = l.len - from
    let size = std.mem.size_of<T>()
    let to = a.take(n * size)
    let out = slice_at<T>(to, to, n)
    if n != 0 { let _ = Sys.copy(to, l.at + from * size, n * size) }
    l.len = from
    out
}

// Values computed once.

/// One slot per small dense number, such as a PDF object number. Reading takes no lock and no `needs`.
/// A slot is 0, or 1 plus the value's position in `all`, which is the whole reservation seen as `T`s.
@derive(Copy) pub struct Cache<T> { priv slots: [Atomic<u64>], priv all: [T] }

/// An empty cache for the keys `0..n`: 8 bytes of address space each.
pub fn Arena.cache<T: std.Copy>(a: Arena, n: u64) -> Cache<T> needs { Mem } {
    Cache { slots: a.zeroed(n), all: slice_at<T>(a.take(16), a.base, SHARDS * SHARD_BYTES / std.mem.size_of<T>()) }
}

@inline
pub fn Cache.get<T: std.Copy>(c: Cache<T>, key: u64) -> Option<T> {
    if key >= c.slots.len() { return .None }
    let at = c.slots[key].load(.Acquire)
    if at == 0 { return .None }
    .Some(c.all[at - 1])
}

/// Stores `x` unless another worker did it first, and returns the value that stayed. A key past the end stores nothing.
pub fn Cache.put<T: std.Copy>(c: Cache<T>, a: Arena, key: u64, x: T) -> T needs { Mem } {
    if key >= c.slots.len() { return x.clone() }
    let size = std.mem.size_of<T>()
    // The value must sit a whole number of `T`s from `base`.
    let at = (a.take(size * 2) - a.base + size - 1) / size
    std.ffi.MutPtr.from_raw<T>(a.base + at * size).write(x.clone())
    let (seen, won) = c.slots[key].compare_exchange(0, at + 1, .AcqRel, .Acquire)
    c.all[if won { at } else { seen - 1 }]
}

/// The cached value, or `make`'s. Two workers may both compute it, so `make` must give equal answers.
/// It holds no lock, so `make` may use this cache for other keys.
@inline
pub fn Cache.get_or<T: std.Copy>(c: Cache<T>, a: Arena, key: u64, make: () -> T from {} fails E) -> T needs { Mem } fails E {
    if c.get(key) is .Some(x) { return x }
    c.put(a, key, make()?)
}

/// `OnceLock`: `make` runs once and the others wait for it. `make` must not come back to the same `Once`: that traps.
@derive(Copy) pub struct Once<T> { priv cell: Cache<T>, priv lock: u64 }

pub fn Arena.once<T: std.Copy>(a: Arena) -> Once<T> needs { Mem } {
    let lock = a.take(128)
    let kind = lock + 64
    // An error-checking lock: taking it twice on one thread is an error, not a silent hang.
    let check: i32 = if std.os.target() is .MacOs { 1 } else { 2 }
    let rc = Sys.kind_init(kind) + Sys.kind_set(kind, check) + Sys.lock_init(lock, kind)
    assert rc == 0
    Once { cell: a.cache(1), lock }
}

@inline
pub fn Once.get<T: std.Copy>(o: Once<T>) -> Option<T> { o.cell.get(0) }

priv fn release(lock: u64) needs { Mem } { let _ = Sys.unlock(lock) }

pub fn Once.get_or<T: std.Copy>(o: Once<T>, a: Arena, make: () -> T from {} fails E) -> T needs { Mem } fails E {
    if o.cell.get(0) is .Some(x) { return x }
    let rc = Sys.lock(o.lock)
    assert rc == 0
    defer release(o.lock)
    o.cell.get_or(a, 0, make)?
}

/// The address of a slice of the arena, for passing it to C.
pub fn address<T>(a: Arena, s: [T]) -> u64 needs { Mem } { addr_of<T>(a.take(16), s) }

// The same arena without passing a handle.

/// The arena of the document being read, for functions that would only pass `a` along.
pub service Doc { fn arena() -> Arena from {}; }
/// A root or a worker provides it with its own handle: `provide { mem.Doc.Of(a.on(w)) } { .. }`.
pub layer Doc.Of(move a: Arena): Doc { fn arena() -> Arena { a } }
pub bundle DocMem = { Doc, Sys, std.Unsafe }

@inline pub fn dup<T: std.Copy>(xs: [T]) -> [T] from {} needs { DocMem } { Doc.arena().dup(xs) }
@inline pub fn keep<T: std.Copy>(move xs: Vec<T>) -> [T] from {} needs { DocMem } { Doc.arena().keep(move xs) }
@inline pub fn one<T: std.Copy>(x: T) -> [T] from {} needs { DocMem } {
    let a = Doc.arena()
    a.one(x)
}
```

### par.blood

```blood
/// Workers that may allocate: `par_map` cannot carry `std.Unsafe` into a worker, but a thread's entry point is a
/// root, so it provides it itself. This is `std::thread::scope` with a shared counter.
namespace par

pub extern service Threads {
    fn create(mut id: u64, attr: u64, start: std.ffi.CFn<fn(u64) -> u64>, arg: u64) -> i32 = "pthread_create";
    fn join(id: u64, ret: u64) -> i32 = "pthread_join";
    fn attr_init(attr: u64) -> i32 = "pthread_attr_init";
    fn attr_stack(attr: u64, bytes: u64) -> i32 = "pthread_attr_setstacksize";
    fn attr_destroy(attr: u64) -> i32 = "pthread_attr_destroy";
    @c_symbol("tmem_worker") fn entry() -> std.ffi.CFn<fn(u64) -> u64>;
}

/// What a function that starts workers writes in `needs`. A root provides `mem.Sys, par.Threads, std.Unsafe`.
pub bundle Par = { mem.Sys, Threads, std.Unsafe }

/// Every kind of parallel work. Adding one: a variant holding its `Copy` inputs, and an arm in `work`.
@derive(Copy) pub enum Job {
    Names(jobs.Names)
    Parse(jobs.Parse)
    Keep(jobs.Keep)
    Once(jobs.Fonts)
}

/// Runs in each worker until the items are used up. A worker's scratch buffers are locals of the arm's function.
priv fn work(t: Team, w: u64) needs { mem.Mem } {
    let a = t.a.on(w)
    match t.job {
        .Names(j) => j.run(a, t)
        .Parse(j) => j.run(a, t)
        .Keep(j) => j.run(a, t)
        .Once(j) => j.run(a, t)
    }
}

/// One parallel region, shared by its workers.
@derive(Copy) pub struct Team { priv a: mem.Arena, priv job: Job, priv n: u64, priv next: [Atomic<u64>], priv workers: [Atomic<u64>] }

/// The next item for the calling worker, or `.None` when there are no more.
@inline
pub fn Team.next(t: Team) -> Option<u64> {
    let i = t.next[0].fetch_add(1, .Relaxed)
    if i < t.n { .Some(i) } else { .None }
}

@c_fn("tmem_worker") pub fn worker(team: u64) -> u64 {
    provide { mem.Sys, std.Unsafe } {
        let t = std.ffi.Ptr.from_raw<Team>(team).read()
        work(t, t.workers[0].fetch_add(1, .Relaxed))
    }
    0
}

/// Runs `job` for the items `0..n` on `width` threads, the caller included, and waits for all of them.
pub fn run(a: mem.Arena, width: u64, n: u64, job: Job) needs { Par } {
    let next: [Atomic<u64>] = a.zeroed(1)
    // The caller is worker 0.
    let workers: [Atomic<u64>] = a.zeroed(1)
    let _ = workers[0].fetch_add(1, .Relaxed)
    let t = Team { a, job, n, next, workers }
    let extra = (if width < n { width } else { n }).saturating_sub(1)
    if extra == 0 { return work(t, 0) }
    let team = mem.address(a, a.one(t))
    let attr = mem.address(a, a.zeroed<u64>(16))
    // Threads other than the first get 512 KiB of stack on macOS, too little for deep recursion.
    let rc = Threads.attr_init(attr) + Threads.attr_stack(attr, 8388608)
    assert rc == 0
    let ids: Vec<u64> = []
    for _i in 0..extra {
        let id: u64 = 0
        // A thread the system refuses is no error: the others do its share.
        if Threads.create(mut id, attr, Threads.entry(), team) == 0 { ids.push(id) }
    }
    work(t, 0)
    for id in ids { let _ = Threads.join(id, 0) }
    let _ = Threads.attr_destroy(attr)
}
```

### jobs.blood

```blood
/// The parallel work of this spike.
namespace jobs

/// Fills a cache from many workers, with a scratch buffer per worker.
@derive(Copy) pub struct Names { pub cache: mem.Cache<[u8]>, pub keys: u64, pub sums: [Atomic<u64>] }
pub fn Names.run(j: Names, a: mem.Arena, t: par.Team) needs { mem.Mem } {
    let buf: Vec<u8> = []
    while t.next() is .Some(i) {
        let name = j.name(a, i % j.keys, mut buf)
        let _ = j.sums[0].fetch_add(name.len() + name[0].to_u64(), .Relaxed)
    }
}
priv fn Names.name(j: Names, a: mem.Arena, k: u64, mut buf: Vec<u8>) -> [u8] needs { mem.Mem } {
    if j.cache.get(k) is .Some(x) { return x }
    buf.clear()
    for _i in 0..k % 7 + 1 { buf.push(k.to_u8()) }
    j.cache.put(a, k, a.dup(buf))
}

/// Allocation speed.
@derive(Copy) pub struct Keep { pub each: u64, pub bytes: u64 }
pub fn Keep.run(j: Keep, a: mem.Arena, t: par.Team) needs { mem.Mem } {
    let buf: Vec<u8> = std.Vec.filled(j.bytes, 7)
    while t.next() is .Some(_) { for _i in 0..j.each { a.dup(buf)[0].black_box() } }
}

/// Everybody asks for the same value, which must be computed once.
@derive(Copy) pub struct Fonts { pub font: mem.Once<u64>, pub made: [Atomic<u64>] }
pub fn Fonts.run(j: Fonts, a: mem.Arena, t: par.Team) needs { mem.Mem } {
    while t.next() is .Some(_) {
        let x = j.font.get_or(a) {
            let _ = j.made[0].fetch_add(1, .Relaxed)
            let s: u64 = 0
            for i in 0..100000 { s += i.black_box() }
            s
        }
        assert x == 4999950000
    }
}

/// Loads every object, each worker starting at a different one, so they meet in the cache.
@derive(Copy) pub struct Parse { pub doc: doc.Doc, pub seen: [Atomic<u64>] }
pub fn Parse.run(j: Parse, a: mem.Arena, t: par.Team) needs { mem.Mem } {
    while t.next() is .Some(i) {
        let _ = j.seen[0].fetch_add(j.doc.weight(a, (i * 7 + 1) % j.doc.offsets.len(), 0), .Relaxed)
    }
}
```

### doc.blood

```blood
/// A document-like value: `Copy`, shared by every worker, with a cache by object number.
namespace doc

@derive(Copy) pub struct Doc {
    pub file: [u8]
    /// Where each object's value starts; 0 for the numbers not in use.
    pub offsets: [u64]
    pub objs: mem.Cache<syntax.Obj>
}

pub fn Doc.open(a: mem.Arena, file: [u8], offsets: [u64]) -> Doc needs { mem.Mem } {
    Doc { file, offsets, objs: a.cache(offsets.len()) }
}

/// The object `num`, read once and then shared. A missing or broken object is null.
pub fn Doc.load(d: Doc, a: mem.Arena, num: u64) -> syntax.Obj needs { mem.Mem } {
    if num >= d.offsets.len() || d.offsets[num] == 0 { return .Null }
    d.objs.get_or(a, num) { d.read(a, num) }
}
priv fn Doc.read(d: Doc, a: mem.Arena, num: u64) -> syntax.Obj from {} needs { mem.Mem } {
    let lx = syntax.Lexer.new(a, d.file, d.offsets[num])
    lx.parse_object() catch { _ => .Null }
}

/// Follows references until something that is not one.
pub fn Doc.resolve(d: Doc, a: mem.Arena, o: syntax.Obj) -> syntax.Obj needs { mem.Mem } {
    // The variable that changes is the reference, which is plain bits: a `let` holding an `Obj` cannot be reassigned
    // and then returned.
    let .Some(r) = o.as_ref() else { return o }
    for _hop in 0..32 {
        let x = d.load(a, r.num.to_u64())
        if x.as_ref() is .Some(next) { r = next } else { return x }
    }
    .Null
}

/// Integers reachable from an object, to check that every worker sees the same tree.
pub fn Doc.weight(d: Doc, a: mem.Arena, num: u64, depth: u64) -> u64 needs { mem.Mem } {
    if depth == 4 { return 1 }
    let .Some(dict) = d.load(a, num).as_dict() else { return 0 }
    let n: u64 = 0
    for e in dict.entries {
        if e.value is .Ref(r) { n += d.weight(a, r.num.to_u64(), depth + 1) }
        if d.resolve(a, e.value) is .Int(i) { n += i.to_u64() }
    }
    n
}

/// A struct that borrows a decoded buffer: no arena and no `needs`. The compiler checks that it does not outlive it.
pub struct Rows { data: [u8], width: u64 }
pub fn Rows.row(r: Rows, y: u64) -> [u8] { r.data[y * r.width..(y + 1) * r.width] }
pub fn Rows.sum(r: Rows, y: u64) -> u64 {
    let n: u64 = 0
    for x in r.row(y) { n += x.to_u64() }
    n
}
/// The longest row of a buffer decoded here and dropped here.
pub fn decoded_sum(n: u64) -> u64 {
    let decoded: Vec<u8> = [(i & 255).to_u8() for i in 0..n * 10]
    let r = Rows { data: decoded, width: 10 }
    r.sum(1) + r.row(0).len()
}
```

### error.blood

```blood
namespace error

/// Why a PDF could not be read. `what` is always a literal, so an error allocates nothing.
@derive(Eq, Show) pub enum Error {
    Syntax { offset: u64, what: str }
}
```

### syntax.blood

```blood
/// PDF objects and their lexer, ported from `src/syntax.rs`.
///
/// `Obj` is `Copy`: every slice in it lives in the document's arena, or in the input itself when the text has no
/// escapes. So the input must live as long as the document.
namespace syntax

/// Indirect reference to an object: number and generation.
@derive(Copy, Eq, Show, Hash) pub struct ObjRef { pub num: u32, pub gen: u16 }

/// A parsed PDF object.
@derive(Copy, Eq) pub enum Obj {
    Null
    Bool(bool)
    Int(i64)
    Real(f64)
    Str([u8])
    Name([u8])
    Array([Obj])
    Dict(Dict)
    /// A slice of one: a stream is big and an object is small.
    Stream([Stream])
    Ref(ObjRef)
}

/// The value as `f64`, whether integer or real.
pub fn Obj.as_f64(o: Obj) -> Option<f64> {
    match o { .Int(n) => .Some(n.to_f64()), .Real(r) => .Some(r), _ => .None }
}
/// The integer. A real is not converted, even without a fraction.
pub fn Obj.as_i64(o: Obj) -> Option<i64> { if o is .Int(n) { .Some(n) } else { .None } }
/// The name without its slash.
pub fn Obj.as_name(o: Obj) -> Option<[u8]> { match o { .Name(n) => .Some(n), _ => .None } }
/// The string without its parentheses.
pub fn Obj.as_str(o: Obj) -> Option<[u8]> { match o { .Str(s) => .Some(s), _ => .None } }
pub fn Obj.as_bool(o: Obj) -> Option<bool> { if o is .Bool(b) { .Some(b) } else { .None } }
pub fn Obj.as_array(o: Obj) -> Option<[Obj]> { match o { .Array(xs) => .Some(xs), _ => .None } }
pub fn Obj.as_dict(o: Obj) -> Option<Dict> { match o { .Dict(d) => .Some(d), .Stream(s) => .Some(s[0].dict), _ => .None } }
pub fn Obj.as_stream(o: Obj) -> Option<Stream> { match o { .Stream(s) => .Some(s[0]), _ => .None } }
pub fn Obj.as_ref(o: Obj) -> Option<ObjRef> { if o is .Ref(r) { .Some(r) } else { .None } }

@derive(Copy, Eq) pub struct Entry { pub key: [u8], pub value: Obj }

/// PDF dictionary, keys in insertion order.
@derive(Copy, Eq) pub struct Dict { pub entries: [Entry] }

/// The value of a key, given without its slash.
pub fn Dict.get(d: Dict, key: [u8]) -> Option<Obj> {
    for e in d.entries { if e.key == key { return .Some(e.value) } }
    .None
}
pub fn Dict.len(d: Dict) -> u64 { d.entries.len() }

/// A stream: its object, its dictionary and its bytes' place in the file.
@derive(Copy, Eq) pub struct Stream { pub id: ObjRef, pub dict: Dict, pub start: u64, pub end: u64 }

@derive(Copy, Eq) pub enum Token {
    Null
    Bool(bool)
    Int(i64)
    Real(f64)
    Str([u8])
    Name([u8])
    ArrayStart
    ArrayEnd
    DictStart
    DictEnd
    Keyword([u8])
    Eof
}

priv const MAX_DEPTH: u64 = 256

priv const POW10: [f64; 23] = [
    1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9, 1e10, 1e11, 1e12, 1e13, 1e14, 1e15, 1e16,
    1e17, 1e18, 1e19, 1e20, 1e21, 1e22,
]

@inline priv fn is_white(b: u8) -> bool { b == 0 || b == 9 || b == 10 || b == 12 || b == 13 || b == 32 }

@inline priv fn is_delimiter(b: u8) -> bool {
    match b { '(' | ')' | '<' | '>' | '[' | ']' | '{' | '}' | '/' | '%' => true, _ => false }
}

@inline priv fn is_digit(b: u8) -> bool { b >= '0' && b <= '9' }

priv fn hex_val(b: u8) -> Option<u8> {
    if is_digit(b) { return .Some(b - '0') }
    if b >= 'a' && b <= 'f' { return .Some(b - 'a' + 10) }
    if b >= 'A' && b <= 'F' { return .Some(b - 'A' + 10) }
    .None
}

/// Lexer over bytes already in memory. The three lists are scratch, reused by every object it reads.
pub struct Lexer {
    priv a: mem.Arena
    priv input: mem.Held<u8>
    priv pos: u64
    priv buf: mem.List<u8>
    priv objs: mem.List<Obj>
    priv entries: mem.List<Entry>
}

/// A lexer that starts at `pos`. `input` must live as long as the document: `a.dup` it first when it does not.
pub fn Lexer.new(a: mem.Arena, input: [u8], pos: u64) -> Lexer needs { mem.Mem } { Lexer { a, input: a.hold(input), pos, buf: mem.List.new(), objs: mem.List.new(), entries: mem.List.new() } }

pub fn Lexer.pos(lx: Lexer) -> u64 { lx.pos }

/// Moves to `pos`, keeping the scratch buffers.
pub fn Lexer.seek(mut lx: Lexer, pos: u64) { lx.pos = pos }

/// The byte at `at`, or 0 past the end, where no caller looks for a 0.
@inline priv fn peek(input: [u8], at: u64) -> u8 { if at < input.len() { input[at] } else { 0 } }

priv fn Lexer.skip_white_and_comments(mut lx: Lexer) needs { mem.Mem } {
    let input = lx.input.get()
    let p = lx.pos
    loop {
        while p < input.len() && is_white(input[p]) { p += 1 }
        if p >= input.len() || input[p] != '%' { break }
        while p < input.len() && input[p] != '\r' && input[p] != '\n' { p += 1 }
    }
    lx.pos = p
}

/// The next token.
pub fn Lexer.next(mut lx: Lexer) -> Token from {} needs { mem.Mem } fails { error.Error } {
    lx.skip_white_and_comments()
    let input = lx.input.get()
    let start = lx.pos
    if start >= input.len() { return .Eof }
    match input[start] {
        '(' => lx.scan_literal()?
        ')' => fail .Syntax { offset: start, what: "paréntesis de cierre inesperado" }
        '<' => if peek(input, start + 1) == '<' {
            lx.pos += 2
            .DictStart
        } else { lx.scan_hex()? }
        '>' => if peek(input, start + 1) == '>' {
            lx.pos += 2
            .DictEnd
        } else { fail .Syntax { offset: start, what: "signo > inesperado" } }
        '[' => { lx.pos += 1; .ArrayStart }
        ']' => { lx.pos += 1; .ArrayEnd }
        '/' => lx.scan_name()?
        '{' | '}' => { lx.pos += 1; .Keyword(mem.sub(input, start, start + 1)) }
        _ => {
            let p = start
            while p < input.len() && !is_white(input[p]) && !is_delimiter(input[p]) { p += 1 }
            lx.pos = p
            classify_word(mem.sub(input, start, p), start)?
        }
    }
}

priv fn classify_word(word: [u8], start: u64) -> Token fails { error.Error } {
    let first = word[0]
    if is_digit(first) || first == '+' || first == '-' || first == '.' {
        if parse_number(word, start)? is .Some(t) { return t }
    } else {
        if word == b"true" { return .Bool(true) }
        if word == b"false" { return .Bool(false) }
        if word == b"null" { return .Null }
    }
    .Keyword(word)
}

priv fn Lexer.scan_literal(mut lx: Lexer) -> Token from {} needs { mem.Mem } fails { error.Error } {
    let input = lx.input.get()
    let start = lx.pos
    // Most strings have no escape, parenthesis or line end inside: those are a piece of the input.
    let p = start + 1
    while p < input.len() && input[p] != '\\' && input[p] != '\r' && input[p] != '(' && input[p] != ')' { p += 1 }
    if p < input.len() && input[p] == ')' {
        lx.pos = p + 1
        return .Str(mem.sub(input, start + 1, p))
    }
    lx.buf.clear()
    let depth: u64 = 1
    p = start + 1
    while p < input.len() {
        let b = input[p]
        p += 1
        match b {
            '(' => { depth += 1; lx.buf.push(lx.a, b) }
            ')' => {
                depth -= 1
                if depth == 0 {
                    lx.pos = p
                    return .Str(lx.buf.drain(lx.a, 0))
                }
                lx.buf.push(lx.a, b)
            }
            '\\' => {
                if p >= input.len() {
                    lx.pos = p
                    fail .Syntax { offset: start, what: "cadena sin cerrar" }
                }
                let e = input[p]
                p += 1
                match e {
                    'n' => lx.buf.push(lx.a, '\n')
                    'r' => lx.buf.push(lx.a, '\r')
                    't' => lx.buf.push(lx.a, '\t')
                    'b' => lx.buf.push(lx.a, 8)
                    'f' => lx.buf.push(lx.a, 12)
                    '\n' => {}
                    '\r' => { if peek(input, p) == '\n' { p += 1 } }
                    _ if e >= '0' && e <= '7' => {
                        let v = (e - '0').to_u32()
                        for _i in 0..2 {
                            let d = peek(input, p)
                            if d < '0' || d > '7' { break }
                            v = v * 8 + (d - '0').to_u32()
                            p += 1
                        }
                        lx.buf.push(lx.a, v.to_u8())
                    }
                    _ => lx.buf.push(lx.a, e)
                }
            }
            '\r' => {
                if peek(input, p) == '\n' { p += 1 }
                lx.buf.push(lx.a, '\n')
            }
            _ => lx.buf.push(lx.a, b)
        }
    }
    lx.pos = p
    fail .Syntax { offset: start, what: "cadena sin cerrar" }
}

priv fn Lexer.scan_hex(mut lx: Lexer) -> Token from {} needs { mem.Mem } fails { error.Error } {
    let input = lx.input.get()
    let start = lx.pos
    let p = start + 1
    lx.buf.clear()
    let high: Option<u8> = .None
    while p < input.len() {
        let b = input[p]
        p += 1
        if b == '>' {
            if high is .Some(h) { lx.buf.push(lx.a, h << 4) }
            lx.pos = p
            return .Str(lx.buf.drain(lx.a, 0))
        }
        if is_white(b) { continue }
        let .Some(v) = hex_val(b) else {
            lx.pos = p
            fail .Syntax { offset: p - 1, what: "dígito hexadecimal no válido" }
        }
        if high is .Some(h) {
            lx.buf.push(lx.a, h << 4 | v)
            high = .None
        } else { high = .Some(v) }
    }
    lx.pos = p
    fail .Syntax { offset: start, what: "cadena hexadecimal sin cerrar" }
}

priv fn Lexer.scan_name(mut lx: Lexer) -> Token from {} needs { mem.Mem } fails { error.Error } {
    let input = lx.input.get()
    let start = lx.pos
    let p = start + 1
    while p < input.len() && !is_white(input[p]) && !is_delimiter(input[p]) && input[p] != '#' { p += 1 }
    if p >= input.len() || input[p] != '#' {
        lx.pos = p
        return .Name(mem.sub(input, start + 1, p))
    }
    lx.buf.clear()
    for b in input[start + 1..p] { lx.buf.push(lx.a, b) }
    while p < input.len() {
        let b = input[p]
        if is_white(b) || is_delimiter(b) { break }
        p += 1
        if b == '#' {
            let .Some(h) = hex_val(peek(input, p)) else {
                lx.pos = p
                fail .Syntax { offset: p - 1, what: "escape # incompleto" }
            }
            let .Some(l) = hex_val(peek(input, p + 1)) else {
                lx.pos = p
                fail .Syntax { offset: p - 1, what: "escape # incompleto" }
            }
            lx.buf.push(lx.a, h << 4 | l)
            p += 2
        } else { lx.buf.push(lx.a, b) }
    }
    lx.pos = p
    .Name(lx.buf.drain(lx.a, 0))
}

/// Reads the whole PDF object at the current position.
pub fn Lexer.parse_object(mut lx: Lexer) -> Obj from {} needs { mem.Mem } fails { error.Error } {
    // A failure may have left items behind.
    lx.objs.clear()
    lx.entries.clear()
    lx.value(0)?
}

priv fn Lexer.value(mut lx: Lexer, depth: u64) -> Obj from {} needs { mem.Mem } fails { error.Error } {
    let t = lx.next()?
    let start = lx.pos
    match t {
        .Null => .Null
        .Bool(b) => .Bool(b)
        .Int(n) => lx.maybe_reference(n)
        .Real(r) => .Real(r)
        .Str(s) => .Str(s)
        .Name(n) => .Name(n)
        .ArrayStart => {
            if depth >= MAX_DEPTH { fail .Syntax { offset: start, what: "anidamiento excesivo" } }
            let base = lx.objs.len()
            loop {
                lx.skip_white_and_comments()
                let input = lx.input.get()
                if lx.pos >= input.len() { fail .Syntax { offset: lx.pos, what: "array sin cerrar" } }
                if input[lx.pos] == ']' { break }
                let x = lx.value(depth + 1)?
                lx.objs.push(lx.a, x)
            }
            lx.pos += 1
            .Array(lx.objs.drain(lx.a, base))
        }
        .DictStart => {
            if depth >= MAX_DEPTH { fail .Syntax { offset: start, what: "anidamiento excesivo" } }
            let base = lx.entries.len()
            loop {
                match lx.next()? {
                    .DictEnd => break
                    .Name(key) => {
                        let x = lx.value(depth + 1)?
                        lx.set_entry(base, key, x)
                    }
                    .Eof => fail .Syntax { offset: lx.pos, what: "diccionario sin cerrar" }
                    _ => fail .Syntax { offset: start, what: "clave de diccionario no es nombre" }
                }
            }
            .Dict(Dict { entries: lx.entries.drain(lx.a, base) })
        }
        .Keyword(_) => fail .Syntax { offset: start, what: "objeto inesperado" }
        .ArrayEnd => fail .Syntax { offset: start, what: "cierre de array inesperado" }
        .DictEnd => fail .Syntax { offset: start, what: "cierre de diccionario inesperado" }
        .Eof => fail .Syntax { offset: lx.pos, what: "fin de archivo inesperado" }
    }
}

/// A repeated key keeps its place and takes the new value.
priv fn Lexer.set_entry(mut lx: Lexer, base: u64, key: [u8], value: Obj) needs { mem.Mem } {
    for i in base..lx.entries.len() {
        if lx.entries.get(i).key == key {
            lx.entries.set(i, Entry { key, value })
            return
        }
    }
    lx.entries.push(lx.a, Entry { key, value })
}

priv fn Lexer.maybe_reference(mut lx: Lexer, num: i64) -> Obj from {} needs { mem.Mem } {
    let after_first = lx.pos
    if num >= 0 && num <= 4294967295 {
        // A bad token after the number is not this object's problem.
        let g = match lx.next() catch { _ => .Eof } { .Int(g) => g, _ => -1 }
        if g >= 0 && g <= 65535 {
            let is_ref = match lx.next() catch { _ => .Eof } { .Keyword(word) => word == b"R", _ => false }
            if is_ref { return .Ref(ObjRef { num: num.to_u32(), gen: g.to_u16() }) }
        }
    }
    lx.pos = after_first
    .Int(num)
}

/// Recognises a PDF number, rounding like `str::parse`.
priv fn parse_number(word: [u8], start: u64) -> Option<Token> fails { error.Error } {
    let n = word.len()
    let negative = word[0] == '-'
    let i: u64 = if negative || word[0] == '+' { 1 } else { 0 }
    let int_start = i
    while i < n && is_digit(word[i]) { i += 1 }
    let int_end = i
    let is_real = false
    if i < n && word[i] == '.' {
        is_real = true
        i += 1
        while i < n && is_digit(word[i]) { i += 1 }
    }
    if i != n || int_end == int_start && !is_real { return .None }
    if is_real && int_end == int_start && i == int_end + 1 { return .None }
    if !is_real {
        // Up to 18 digits fit in an `i64`.
        if int_end - int_start <= 18 {
            let m: i64 = 0
            for d in word[int_start..int_end] { m = m * 10 + (d - '0').to_i64() }
            return .Some(.Int(if negative { 0 - m } else { m }))
        }
        let text = digits(word)
        let v = std.num.parse_i64(text) catch {
            std.Malformed { .. } => fail .Syntax { offset: start, what: "entero fuera de rango" }
            std.Overflow { .. } => fail .Syntax { offset: start, what: "entero fuera de rango" }
        }
        return .Some(.Int(v))
    }
    let v = parse_real(word, negative) ?? {
        std.num.parse_f64(digits(word)) catch { std.Malformed { .. } => fail .Syntax { offset: start, what: "real no válido" } }
    }
    if !v.is_finite() { fail .Syntax { offset: start, what: "real fuera de rango" } }
    .Some(.Real(v))
}

/// The number as text without a leading `+`.
priv fn digits(word: [u8]) -> str {
    let w = if word[0] == '+' { word[1..] } else { word }
    std.text.from_utf8_slice(w) ?? ""
}

/// Exact when the digits fit in 53 bits and the power of ten is exact; otherwise `.None`.
priv fn parse_real(word: [u8], negative: bool) -> Option<f64> {
    let mantissa: u64 = 0
    let frac: u64 = 0
    let after_point = false
    for b in word {
        if b == '.' { after_point = true }
        else if is_digit(b) {
            mantissa = mantissa * 10 + (b - '0').to_u64()
            if mantissa > 9007199254740992 { return .None }
            if after_point { frac += 1 }
        }
    }
    if frac > 22 { return .None }
    let v = if frac == 0 { mantissa.to_f64() } else { mantissa.to_f64() / POW10[frac] }
    .Some(if negative { -v } else { v })
}
```

### mem_tests.blood

```blood
namespace mem

@derive(Copy) struct Node { a: u64, name: [u8], kids: [Node] }

test "keep, one, zeroed and close" {
    provide { Sys, std.Unsafe } {
        let a = Arena.open()
        let x = a.dup(b"hola")
        let e: [u8] = a.keep([])
        let p = a.one(Node { a: 7, name: x, kids: [] })
        let q = a.one(Node { a: 8, name: a.dup(b"q"), kids: p })
        assert x == b"hola" && e.len() == 0
        assert q[0].kids[0].name == b"hola" && q[0].kids[0].a == 7
        let big: Vec<u64> = [i for i in 0..100000]
        let b = a.on(3).keep(move big)
        assert b.len() == 100000 && b[99999] == 99999
        let z: [u32] = a.zeroed(1000)
        assert z.len() == 1000 && z[999] == 0
        assert a.used() > 800000
        a.close()
    }
}

priv fn node(a: Arena, n: u64) -> Node needs { Mem } { Node { a: n, name: a.dup(b"x"), kids: a.keep([]) } }
struct Bad { why: u64 }

test "cache and once on one thread" {
    provide { Sys, std.Unsafe } {
        let a = Arena.open()
        let c: Cache<Node> = a.cache(10)
        assert c.get(3) is .None && c.get(99) is .None
        let x = c.get_or(a, 3) { node(a, 1) }
        let y = c.get_or(a, 3) { node(a, 2) }
        assert x.a == 1 && y.a == 1 && y.name == b"x"
        assert c.put(a, 99, Node { a: 5, name: [], kids: [] }).a == 5
        let o: Once<Node> = a.once()
        let failed = try { let _ = o.get_or(a) { fail Bad { why: 1 } }?; false } catch { Bad { .. } => true }
        assert failed && o.get() is .None
        assert (o.get_or(a) { node(a, 9) }).a == 9
        assert (o.get_or(a) { node(a, 10) }).a == 9
        a.close()
    }
}
```

### ambient_tests.blood

```blood
namespace mem
@derive(Copy) pub struct Pair { x: [u8], more: [Pair] }
priv fn pair(n: u8) -> Pair needs { DocMem } { Pair { x: keep([n, n]), more: keep([]) } }
/// Opens a second document inside a function that already has one.
priv fn other() -> u64 needs { DocMem } {
    let b = Arena.open()
    let n = provide { Doc.Of(b) } { pair(9).x[0].to_u64() }
    b.close()
    n
}
test "an ambient arena" {
    provide { Sys, std.Unsafe } {
        let a = Arena.open()
        provide { Doc.Of(a) } {
            let p = one(pair(3))
            assert p[0].x == [3, 3] && other() == 9 && p[0].x[1] == 3
        }
        a.close()
    }
}
priv fn f1(a: Arena, n: u8) -> [Pair] needs { DocMem } { let p = pair(n)
  a.one(p) }
priv fn f2(a: Arena, p: Pair) -> [Pair] needs { DocMem } { a.one(p) }
priv fn f3(a: Arena, n: u8) -> Pair needs { DocMem } { let p = pair(n)
  Pair { x: p.x, more: a.one(p) } }
priv fn f4(a: Arena, n: u8) -> Pair needs { DocMem } { Pair { x: keep([]), more: a.one(pair(n)) } }
```

### par_tests.blood

```blood
namespace par

test "a cache filled by eight workers" {
    provide { mem.Sys, Threads, std.Unsafe } {
        let a = mem.Arena.open()
        let cache: mem.Cache<[u8]> = a.cache(1000)
        let sums: [Atomic<u64>] = a.zeroed(1)
        run(a, 8, 20000, .Names(jobs.Names { cache, keys: 1000, sums }))
        let want: u64 = 0
        for i in 0..20000 { want += (i % 1000) % 7 + 1 + ((i % 1000) & 255) }
        assert sums[0].load(.Relaxed) == want
        for k in 0..1000 { assert cache.get(k) is .Some(_) }
        a.close()
    }
}

test "a once is computed once" {
    provide { mem.Sys, Threads, std.Unsafe } {
        let a = mem.Arena.open()
        for _round in 0..50 {
            let made: [Atomic<u64>] = a.zeroed(1)
            run(a, 8, 64, .Once(jobs.Fonts { font: a.once(), made }))
            assert made[0].load(.Relaxed) == 1
        }
        a.close()
    }
}
```

### doc_tests.blood

```blood
namespace doc

test "workers share one tree of objects" {
    provide { mem.Sys, par.Threads, std.Unsafe, std.tasks.PoolTasks } {
        let a = mem.Arena.open()
        let n: u64 = 500
        let file = std.bytes.Bytes.new()
        let offsets: Vec<u64> = [0]
        for i in 1..n {
            file.push_str("$i 0 obj")
            offsets.push(file.len())
            file.push_str(" << /Type /Page /N $i /A ${(i * 7) % (n - 1) + 1} 0 R /B [ (x\\n) ${i}.5 ] /C ${(i * 3) % (n - 1) + 1} 0 R >> endobj\n")
        }
        let d = Doc.open(a, a.dup(file), a.keep(move offsets))
        let seen: [Atomic<u64>] = a.zeroed(1)
        par.run(a, 8, 2000, .Parse(jobs.Parse { doc: d, seen }))
        let want: u64 = 0
        for i in 0..2000 { want += d.weight(a, (i * 7 + 1) % n, 0) }
        assert want > 100000 && seen[0].load(.Relaxed) == want
        // Reading needs no capability, so `par_map` works too.
        let ids: Vec<u64> = [i for i in 1..n]
        let ns = std.tasks.par_map(ids, { i => d.number(i) })
        for i in 1..n { assert ns[i - 1] == i.to_i64() }
        assert decoded_sum(3) == 145 + 10
        a.close()
    }
}
priv fn Doc.number(d: Doc, i: u64) -> i64 {
    let .Some(x) = d.objs.get(i) else { return -1 }
    let .Some(dict) = x.as_dict() else { return -2 }
    (dict.get(b"N") ?? .Null).as_i64() ?? -3
}
```

### syntax_tests.blood

```blood
namespace syntax

priv fn tokens(a: mem.Arena, input: [u8]) -> Vec<Token> needs { mem.Mem } fails { error.Error } {
    let lx = Lexer.new(a, input, 0)
    let out: Vec<Token> = []
    loop {
        let t = lx.next()?
        if t is .Eof { break }
        out.push(t)
    }
    out
}
priv fn parse(a: mem.Arena, input: [u8]) -> Obj needs { mem.Mem } fails { error.Error } {
    let lx = Lexer.new(a, a.dup(input), 0)
    lx.parse_object()?
}
priv fn fails(a: mem.Arena, input: [u8]) -> bool needs { mem.Mem } { (try parse(a, input)).is_err() }

test "numbers, strings, names and words" {
    provide { mem.Sys, std.Unsafe } {
        let a = mem.Arena.open()
        assert tokens(a, b"  % comentario\n 1\t2%otro\r\n3")? == [.Int(1), .Int(2), .Int(3)]
        let t = tokens(a, b"0 +.5 4. -.002 -0.0 .5 +4 -12 -0")?
        assert t == [.Int(0), .Real(0.5), .Real(4.0), .Real(-0.002), .Real(-0.0), .Real(0.5), .Int(4), .Int(-12), .Int(0)]
        assert t[4] is .Real(z) && z.to_bits() == 1 << 63
        assert tokens(a, b"(hola (mundo) \\(x\\) \\101\\n\\\r\nfin)")? == [.Str(b"hola (mundo) (x) A\nfin")]
        assert tokens(a, b"(a\r\nb\rc) (\\000\\377\\8) (simple)")? == [.Str(b"a\nb\nc"), .Str(b"\x00\xff8"), .Str(b"simple")]
        assert tokens(a, b"<48 65 6C 6C 6f> <> <4>")? == [.Str(b"Hello"), .Str(b""), .Str(b"@")]
        assert tokens(a, b"/Name /A#20B /")? == [.Name(b"Name"), .Name(b"A B"), .Name(b"")]
        let q = tokens(a, b"q 1 0 0 1 0 0 cm /X Do Q --5")?
        assert q[0] == .Keyword(b"q") && q[10] == .Keyword(b"Q") && q[11] == .Keyword(b"--5")
        for bad in [b"(sin cerrar"[..], b"<4g>"[..], b"/A#2"[..], b"999999999999999999999999999999"[..], b">"[..]] { assert fails(a, bad) }
        assert tokens(a, b"+9223372036854775807 -9223372036854775808 123456789012345678901.5")?
            == [.Int(9223372036854775807), .Int(std.i64.MIN), .Real(123456789012345678901.5)]
        a.close()
    }
}

test "arrays, dictionaries and references" {
    provide { mem.Sys, std.Unsafe } {
        let a = mem.Arena.open()
        let xs = parse(a, b"[1 2 0 R << /A (x) /B true /C null /A (y) >> 3.5]")?.as_array() ?? []
        assert xs.len() == 4 && xs[0] == .Int(1) && xs[1] == .Ref(ObjRef { num: 2, gen: 0 }) && xs[3] == .Real(3.5)
        let .Some(d) = xs[2].as_dict() else { fail error.Error.Syntax { offset: 0, what: "no es diccionario" } }
        assert d.len() == 3 && d.entries[0].key == b"A"
        assert d.get(b"A") == .Some(.Str(b"y")) && d.get(b"B") == .Some(.Bool(true)) && d.get(b"Z") is .None
        let lx = Lexer.new(a, b"1 0 obj", 0)
        assert lx.parse_object()? == .Int(1) && lx.next()? == .Int(0) && lx.next()? == .Keyword(b"obj")
        let deep: Vec<u8> = std.Vec.filled(256, '[')
        for _i in 0..256 { deep.push(']') }
        assert !fails(a, deep)
        let bad: Vec<u8> = std.Vec.filled(301, '[')
        for _i in 0..301 { bad.push(']') }
        assert fails(a, bad)
        a.close()
    }
}
```

### bench.blood

```blood
/// One operation repeated `n` times: count instructions from outside, `(I(n) - I(0)) / n`.
namespace bench

priv fn map_get(m: Mutex<Map<u64, syntax.ObjRef>>, k: u64) -> u64 {
    m.with { mut x => match x.get_view(k) { .Some(r) => r.num.to_u64(), .None => 0 } }
}

priv fn ambient(xs: [u8], n: u64) needs { mem.DocMem } { for _i in 0..n { mem.dup(xs)[0].black_box() } }

pub fn run(a: mem.Arena, what: str, n: u64) needs { par.Par } {
    let sixteen: Vec<u8> = std.Vec.filled(16, 7)
    let hundred: Vec<u8> = std.Vec.filled(100, 7)
    let s: u64 = 0
    match what {
        "nothing" => { for i in 0..n { i.black_box() } }
        "one_u64" => { for i in 0..n { a.one(i)[0].black_box() } }
        "dup_16" => { for _i in 0..n { a.dup(sixteen)[0].black_box() } }
        "dup_100" => { for _i in 0..n { a.dup(hundred)[0].black_box() } }
        "vec_16" => { for _i in 0..n { let v: Vec<u8> = sixteen.clone(); v[0].black_box() } }
        "vec_16_kept" => {
            let all: Vec<Vec<u8>> = Vec.with_capacity(n)
            for _i in 0..n { all.push(sixteen.clone()) }
        }
        "keep_vec_3_obj" => { for i in 0..n { a.keep<syntax.Obj>([.Int(i.to_i64()), .Null, .Bool(true)]).len().black_box() } }
        "list_push" => {
            let l: mem.List<u64> = mem.List.new()
            for i in 0..n { if i & 1023 == 0 { l.clear() }; l.push(a, i) }
        }
        "vec_push" => {
            let v: Vec<u64> = []
            for i in 0..n { if i & 1023 == 0 { v.clear() }; v.push(i) }
            v.len().black_box()
        }
        "cache_get" => {
            let c: mem.Cache<syntax.Obj> = a.cache(65536)
            for i in 0..65536 { let _ = c.put(a, i, .Int(i.to_i64())) }
            for i in 0..n { if c.get((i * 40503) & 65535) is .Some(x) && x is .Int(k) { s += k.to_u64() } }
        }
        "cache_put" => {
            let c: mem.Cache<syntax.Obj> = a.cache(n)
            for i in 0..n { let _ = c.put(a, i, .Int(i.to_i64())) }
        }
        "mutex_map_get" => {
            let m: Mutex<Map<u64, syntax.ObjRef>> = Mutex.new(Map.new())
            for i in 0..65536 { m.with { mut x => x.insert(i, syntax.ObjRef { num: i.to_u32(), gen: 0 }) } }
            for i in 0..n { s += map_get(m, (i * 40503) & 65535) }
            let _ = Mutex.into_inner(move m)
        }
        "once_get_or" => {
            let once: mem.Once<u64> = a.once()
            for _i in 0..n { s += once.get_or(a) { 7 } }
        }
        "open_close" => { for _i in 0..n { let b = mem.Arena.open(); b.dup(sixteen)[0].black_box(); b.close() } }
        "par_8" => { for _i in 0..n { par.run(a, 8, 8, .Keep(jobs.Keep { each: 0, bytes: 1 })) } }
        "ambient_16" => { provide { mem.Doc.Of(a) } { ambient(sixteen, n) } }
        "dup32_t1" => par.run(a, 1, 64, .Keep(jobs.Keep { each: n / 64, bytes: 32 }))
        "dup32_t8" => par.run(a, 8, 64, .Keep(jobs.Keep { each: n / 64, bytes: 32 }))
        _ => {}
    }
    let _ = s.black_box()
}
```

### main.blood

```blood
/// `tmem dump FILE`, `tmem parse FILE ROUNDS` and `tmem bench WHAT N`.
namespace tmem

priv const HEX: [u8; 16] = b"0123456789abcdef"
priv fn hex(mut o: std.bytes.Bytes, xs: [u8]) {
    for x in xs { o.push_byte(HEX[x >> 4]); o.push_byte(HEX[x & 15]) }
}
priv fn dump(mut o: std.bytes.Bytes, x: syntax.Obj) {
    match x {
        .Null => o.push_byte('n')
        .Bool(b) => o.push_byte(if b { 't' } else { 'f' })
        .Int(i) => { o.push_byte('i'); o.push_i64(i) }
        .Real(r) => { o.push_byte('r'); o.push_u64(r.to_bits()) }
        .Str(s) => { o.push_byte('s'); hex(mut o, s) }
        .Name(s) => { o.push_byte('/'); hex(mut o, s) }
        .Array(xs) => { o.push_byte('['); for e in xs { dump(mut o, e); o.push_byte(' ') }; o.push_byte(']') }
        .Dict(d) => {
            o.push_byte('<')
            for e in d.entries { hex(mut o, e.key); o.push_byte('='); dump(mut o, e.value); o.push_byte(' ') }
            o.push_byte('>')
        }
        .Ref(r) => { o.push_byte('R'); o.push_u64(r.num.to_u64()); o.push_byte('.'); o.push_u64(r.gen.to_u64()) }
        .Stream(_) => {}
    }
}

/// Reads the object after every ` obj` of the file.
priv fn scan(a: mem.Arena, f: [u8], mut o: std.bytes.Bytes, print: bool) -> u64 needs { mem.Mem } {
    let lx = syntax.Lexer.new(a, f, 0)
    let n: u64 = 0
    for i in 0..f.len() - 4 {
        if f[i] != ' ' || f[i + 1] != 'o' || f[i + 2] != 'b' || f[i + 3] != 'j' { continue }
        lx.seek(i + 4)
        n += 1
        try {
            let x = lx.parse_object()?
            if print { dump(mut o, x) }
        } catch { error.Error.Syntax { offset, what } => if print { o.push_byte('E'); o.push_u64(offset); o.push_byte(' '); o.push_str(what) } }
        if print { o.push_str(" @"); o.push_u64(lx.pos()); o.push_byte('\n') }
    }
    n
}

pub fn main() -> u8 needs { std.sys.Stdio, std.sys.Fs, std.sys.Env } {
    let args = std.os.args()
    if args.len() < 3 { return 2 }
    let o = std.bytes.Bytes.new()
    provide { mem.Sys, par.Threads, std.Unsafe } {
        let a = mem.Arena.open()
        if args[0] == "bench" { bench.run(a, args[1], std.num.parse_u64(args[2]) ?? 1) }
        else {
            let file: Vec<u8> = std.sys.Fs.read(args[1]) ?? []
            let f = a.dup(file)
            let rounds = std.num.parse_u64(args[2]) ?? 1
            let n: u64 = 0
            let used = a.used()
            for _r in 0..rounds { n += scan(a, f, mut o, rounds == 1) }
            if rounds != 1 { o.push_u64(n); o.push_str(" objects, arena bytes "); o.push_u64(a.used() - used); o.push_byte('\n') }
        }
        a.close()
    }
    let _ = std.sys.Stdio.write_out(o) catch { std.sys.IoError { .. } => () }
    0
}
```

