# spike-threads: parallelism in the Blood port

Blood 0.0.19, macOS arm64, 10 cores. The machine had a load average of 47-88 during every run, so read minimums as the
cost of the mechanism and p50/p90 as "under heavy contention". Sources: /tmp/teseo-blood/spikes/spike-threads/.

## Decision

1. Use `std.tasks.PoolTasks`. No pool on raw threads: under the same load its region start was at or below that of
   Teseo's own Rust pool (src/sys.rs `threads`, compiled standalone).
2. Provide it once at the root; every function that starts a region, and every caller above it, declares
   `needs { std.tasks.Tasks }`. A helper cannot provide it. Leaf code run inside a worker needs nothing.
   A bundle shortens the row: `pub bundle Engine = { std.tasks.Tasks, CMem }`, then `needs { Engine, std.Unsafe }`
   (`std.Unsafe` must be named apart).
3. A worker that needs `std.Unsafe` (anything calling `keep`) must be a `fork` inside `scope`, never a `par_*`,
   `parallel_for` or `for_n_*` closure: those refuse it.
4. Coupled threads (producer and consumers) also use one `fork` per role, or `parallel_for(exact_count)`.
   `par_for_chunks_mut` starts only `width()` threads and hung with BLOOD_THREADS=1.
5. To survive a trap, build Teseo with `--emit staticlib` and enter through `@export` functions from a tiny C `main`.
   A trap in the page or in one of its workers then returns 0 plus a code. In a normal executable it exits with 101.
6. Results that must not depend on threads: write by index, or merge by index; report the failure of the lowest index.

## Which primitive for which Rust shape

| Rust | Blood |
|---|---|
| `parallel_map(len, f)` | `std.tasks.for_n_bounded(len, Tasks.width()) { i => .. }` (dynamic, ordered); `par_map(items, f)` for even cost |
| `parallel_chunks`, `run_workers` | `std.tasks.parallel_for(Tasks.width()) { w => .. }` with an `Atomic` cursor; caller is worker 0 |
| worker returning a value | `std.tasks.run_workers(n) { i => .. }` |
| rows of one image, independent | `std.tasks.par_for_chunks_mut(mut image, stride * rows) { band, mut px => .. }` |
| rows of one image, fed by a queue | one `Mutex<Vec<u8>>` per band, held by its fork for the whole run, joined at the end |
| scoped threads + bounded inbox | `scope { fork .. }` + `Channel.new(cap)`; `Channel.close` is the abort |
| `Mutex` + `Condvar` (chain.rs) | `Mutex` + `Bells` (one semaphore per worker) below, or two channels + reorder window |
| `catch_unwind` per page | `@export` boundary in a staticlib |
| 64 MiB thread stacks | none for workers: 8 MiB, constant `WORKER_STACK_BYTES`; the main thread's is the C host's choice |

`all_n` stops at the first `Err` recorded, so with several failures the one returned may vary; `lowest` below does not.

## Measurements

Last worker started, ns after the region began (min / p50 / p90). Gap = serial busy time before the region.

| | gap 0 | gap 100 us | gap 2 ms |
|---|---|---|---|
| Blood, 4 threads | 333 / 708 / 750 | 375 / 8917 / 93291 | 9834 / 25458 / 1523542 |
| Rust pool, 4 | 584 / 8125 / 427000 | 625 / 16625 / 395084 | 9833 / 39291 / 1885458 |
| Blood, 8 | 583 / 1750 / 3041 | 916 / 16375 / 200167 | 14500 / 63625 / 3008292 |
| Rust pool, 8 | 7208 / 23709 / 276542 | 9334 / 45041 / 687208 | 19500 / 83041 / 1987333 |

One run each, not interleaved; Blood repeats gave the same picture. The Rust pool's advantage is spinning for
milliseconds, which a loaded machine punishes, so this does not show how they compare on a quiet or slow-to-wake machine.

- Whole empty region (start + join): 1 thread 41-83 ns, 4 threads min 333-375 ns, 8 threads min 583-667 ns. Forks by hand cost the same as `parallel_for`.
- Per empty item, 1 / 4 / 8 threads (first run): par_map 8.3 / 2.7 / 2.0 ns; for_n_bounded 3.0 / 18.8 / 35.2; par_map_dynamic with
  chunk 1 11.7 / 21.4 / 55.1; par_for_chunks_mut with 4-byte chunks 8.6 / 8.5 / 12.3. Later runs varied up to 20x from contention.
  Dynamic claiming is one contended atomic per item: group items below about 1 us.
- Scaling, 1200 units of 1000 steps, min of 400: 1.095 ms, 0.596 (1.84x), 0.354 (3.1x), 0.216 (5.1x) for 1, 2, 4, 8 threads.
- Channel round trip between two threads: min 166 ns, p50 209-291 with 4 and 8 threads; p50 2125 with 1. Adding a 50 us `try_recv` spin gave no clear gain.
- Channel of capacity 64, small items: about 1.0-1.5 us per item. Send blocks, not small values.
- Mutex: 15-18 ns free with 4 and 8 threads, 89-180 ns contended.
- Staticlib against executable: 1577379599 vs 1568006615 instructions (hash loop), 1589485708 vs 1589565421 (checked table loop). No real cost.
- Determinism: same output for BLOOD_THREADS 1,2,3,4,6,8,16 in 21 runs (par), 1,2,3,5,8,16 in 24 runs (bands2), 1,2,4,8 in 24 runs (monitor).

## Traps

- Executable: a trap in a worker prints `blood trap: ...` with a backtrace and exits 101. Output already written stays.
- Staticlib: guard/ ran 200 rounds of 8 pages, two of them trapping (one inside a nested worker), with 1, 4 and 8 threads:
  400 traps contained, other pages right every round, pool still working. lib/ did 2100 calls with 600 traps from C.
- After a call read `blood_last_trap_code()` on the same thread at once: 0 is success, 4 was `bounds_check`.
- Stack overflow is NOT contained: SIGSEGV kills the process. A small recursive function reached depth 80000 on a worker and died at 200000.
  With a 512 MiB pthread made by the C host (`blood_thread_enter` first) the main side reached 1000000. Keep explicit depth limits.
- In a staticlib `std.os.args()` is empty: pass argv from C.
- Program builds do not emit `@export` symbols, so the boundary only links in a library build.

## Compiler errors met, and the fix

| Message | Fix |
|---|---|
| `service_wiring: std.Unsafe cannot be captured by a par_map / parallel task closure` | use `scope { fork { f(..) } }` |
| `service_wiring: cannot provide std.Unsafe inside a closure` | provide at the root, pass by `needs` |
| `service_wiring: cannot provide layer PoolTasks in a non-entry function` | `needs { std.tasks.Tasks }` |
| `service_wiring: an @export function is a native library root` | call it through a `shareable extern service` bound to its symbol |
| `worker_violation: ... values moved across threads must be Portable` | a slice is not `Portable`; return `Kept` (an address) or an owned `Vec` |
| `old_syntax: trait method cannot declare needs` | no generic "job" trait; write the fork loop per region |
| `jump_out_of_defer: ? cannot leave a concurrent arm` | move the body of the fork to a named `fn` |
| `unsupported closure ... inside fork, move inline closure calls` | same: `m.with {..}` goes in a named `fn` |
| `block_expand: a block that changes the caller's locals` | `with`/`drain_with` closures cannot push captured values; call a named `fn` with `mut`, or `for t in move tasks {..}` |
| `moved_read_param` when moving into `m.with` | put it in `let slot: Option<T> = .Some(move p)` and `std.mem.swap(mut v, mut slot)` |
| `type_mismatch: the operand of ?` on `m.with(..)?` | `Mutex.with` forwards no failure: return a value and `fail` outside (`Shared.with_mutex` does forward) |
| `linear_not_consumed` at an `assert` | assert after joining tasks and releasing channels |
| `not_copyable` in `for b in bands` over linear items | loop by index |
| overlapping `mut img[..]` in two forks | not accepted even when disjoint; use a `Mutex` per band or `par_for_chunks_mut` |
| `cannot_mutate_immutable_borrow` on a slice read with `Ptr.read` | such slices are read only; I found no way to a writable slice over raw memory |
| `convention_mismatch: takes argument by move` on `v[i]` of a Copy generic | `v[i].clone()` |
| `ffi.symbols does not admit C symbol` | list exported names too |
| `region` is a keyword | rename |

Silent one: a `Vec` is freed after its last use. An address taken from its slice (a context struct passed as `u64`) then reads garbage;
page 0 printed 1060995 instead of 4 and no check fired. Always `keep` what an address will reach.

## Not tested, or failed

- A pool on raw pthreads was not written. A prototype that keeps `fork`ed members spinning between regions (un/crew) hung with 4 and 8
  threads: `sample` showed members asleep in `__ulock_wait` while the caller waited. Not fixed; do not copy it.
- Machines that take milliseconds to wake a thread. std.tasks looks for work only briefly before sleeping (`SPIN_SCANS` = 24), while the Rust pool can spin.
- A quiet machine, Linux, a trap while holding a `Mutex` or with channels open in a staticlib, memory lost per contained trap.
- chain.rs and stream.rs were read for structure only; the code below is their shape, not a port.

## Working code

Each compiled and ran.

### Regions, ordered results, disjoint rows (par/shapes.blood)

```blood
namespace par

/// Shape 1a: index-parallel region with an ordered result. `f` borrows whatever it reads.
pub fn map_ranges(data: [u8], chunk: u64) -> Vec<u64> needs { std.tasks.Tasks } {
    let n = (data.len() + chunk - 1) / chunk
    std.tasks.for_n_bounded(n, std.tasks.Tasks.width()) { i =>
        let hi = std.num.min((i + 1) * chunk, data.len())
        checksum(data[i * chunk..hi])
    }
}

@overflow(wrap)
pub fn checksum(d: [u8]) -> u64 {
    let h: u64 = 14695981039346656037
    for b in d { h = (h ^ b.to_u64()) * 1099511628211 }
    h
}

/// Shape 1b: workers pulling from one shared atomic queue, no results.
pub fn drain_queue(total: u64) -> u64 needs { std.tasks.Tasks } {
    let next: std.sync.Atomic<u64> = std.sync.Atomic.new(0)
    let sum: std.sync.Atomic<u64> = std.sync.Atomic.new(0)
    std.tasks.parallel_for(std.tasks.Tasks.width()) { _w =>
        let mine: u64 = 0
        loop {
            let i = next.fetch_add(1, .Relaxed)
            if i >= total { break }
            mine += i
        }
        let _ = sum.fetch_add(mine, .Relaxed)
    }
    sum.load(.Relaxed)
}

/// Shape 2: every worker owns whole rows of one image.
pub fn paint_rows(mut image: [u8], stride: u64, rows: u64, seed: u64) needs { std.tasks.Tasks } {
    std.tasks.par_for_chunks_mut(mut image, stride * rows) { band, mut px =>
        let y0 = band * rows
        for i in 0..px.len() {
            px[i] = (((y0 + i / stride) * 31 + (i % stride) * 7 + seed) & 255).to_u8()
        }
    }
}
```

### Workers that keep memory for ever: forks + `Kept` (un/region5)

```blood
namespace region5
pub shareable extern service CMem { fn c_malloc(n: std.ffi.CSize) -> std.ffi.MutPtr<u8> = "malloc"; }
@derive(Copy) @repr(C) priv struct RawSlice { addr: u64, len: u64 }

/// Copies `v` into memory that is never freed. `from {}`: the result borrows nothing.
pub fn keep<T: std.Copy>(v: [T]) -> [T] from {} needs { CMem, std.Unsafe } {
    let n = v.len()
    let raw = CMem.c_malloc(std.ffi.CSize.from_u64(n * std.mem.size_of<T>() + 16)).raw()
    let base = std.ffi.MutPtr.from_raw<T>(raw + 16)
    for i in 0..n { base.write_at(i, v[i].clone()) }
    std.ffi.MutPtr.from_raw<RawSlice>(raw).write(RawSlice { addr: raw + 16, len: n })
    std.ffi.Ptr.from_raw<[T]>(raw).read()
}

/// A never-freed value as a number: slices are not `Portable`, so results cross threads as this.
@derive(Copy) pub struct Kept { priv addr: u64 }

pub fn Kept.of<T: std.Copy>(v: T) -> Kept needs { CMem, std.Unsafe } {
    let raw = CMem.c_malloc(std.ffi.CSize.from_u64(std.mem.size_of<T>() + 1)).raw()
    std.ffi.MutPtr.from_raw<T>(raw).write(v.clone())
    Kept { addr: raw }
}
pub fn Kept.get<T: std.Copy>(k: Kept) -> T from {} needs { std.Unsafe } { std.ffi.Ptr.from_raw<T>(k.addr).read() }

@derive(Copy) struct Part { at: u64, items: [u64] }
struct Doubling { input: [u64], next: std.sync.Atomic<u64> }

fn worker(job: Doubling) -> Vec<Kept> needs { CMem, std.Unsafe } {
    let mine: Vec<Kept> = []
    loop {
        let i = job.next.fetch_add(1, .Relaxed)
        if i >= job.input.len() { break }
        let v: Vec<u64> = [job.input[i], job.input[i] * 2]
        mine.push(Kept.of(Part { at: i, items: keep(v) }))
    }
    mine
}

/// Forks, not `par_*`: only a fork may reach `std.Unsafe`. The caller is worker 0.
pub fn double_all(input: [u64]) -> Vec<Part> from {} needs { CMem, std.Unsafe, std.tasks.Tasks } {
    let job = Doubling { input, next: std.sync.Atomic.new(0) }
    let parts: Vec<Kept> = []
    scope {
        let tasks: Vec<std.tasks.Task<Vec<Kept>, std.tasks.NoError>> = Vec.new_linear()
        for _ in 1..std.tasks.Tasks.width() { tasks.push_linear(fork { worker(job) }) }
        parts = worker(job)
        for t in move tasks { parts.append_move(t.join_ok()) }
    }
    let out: Vec<Part> = [p.get<Part>() for p in parts]
    out.sort_by { a, b => a.at.cmp(b.at) }
    out
}

pub fn main() -> u8 needs { std.sys.Stdio } {
    let t: u64 = 0
    let input: Vec<u64> = [i for i in 0..1000]
    provide { std.tasks.PoolTasks, CMem, std.Unsafe } {
        for p in double_all(input) { t = t * 3 % 1000003 + p.items[1] }
    }
    let _ = std.sys.Stdio.write_out("$t\n") catch { std.sys.IoError { .. } => () }
    0
}
```

### Ordered pipeline, bounded window, deterministic failure (un/ordered)

```blood
namespace ordered

@overflow(wrap)
pub fn work(seed: u64, n: u64) -> u64 {
    let h = seed
    for i in 0..n { h = (h ^ i) * 1099511628211 }
    h
}

/// What a worker hands back: any owned (`Portable`) payload or the reason it failed.
pub enum Outcome { Block(Vec<u64>), Failed(u64) }
pub struct Done { index: u64, outcome: Outcome }
@derive(Copy, Eq) pub struct Broken { pub index: u64 }

struct Queues { jobs: std.sync.Channel<u64>, done: std.sync.Channel<Done> }

fn decode(i: u64, bad: u64) -> Outcome {
    if i == bad || i == bad + 3 { return .Failed(i) }
    .Block([work(i, 2000), i])
}

fn next<T: std.Portable>(ch: std.sync.Channel<T>) -> Option<T> {
    try { .Some(ch.recv()?) } catch { std.sync.ChannelClosed {} => .None }
}

fn worker(q: Queues, bad: u64) {
    while next(q.jobs) is .Some(i) {
        let _ = q.done.send(Done { index: i, outcome: decode(i, bad) })
    }
}

/// The caller hands out indices and takes the blocks back in index order. At most `window` blocks
/// are being made or waiting, and both queues hold that many, so no send ever blocks.
fn consume(q: Queues, blocks: u64, window: u64, mut out: Vec<u64>) fails { Broken } {
    let stash: Vec<Option<Outcome>> = []
    for _ in 0..window { stash.push(.None) }
    let issued: u64 = 0
    while issued < window && issued < blocks { let _ = q.jobs.send(issued); issued += 1 }
    let due: u64 = 0
    while due < blocks {
        while std.mem.take(mut stash[due % window]) is .Some(o) {
            match o {
                .Block(b) => { for x in b { out.push(x) } }
                // Raised when its turn comes, so the same failure wins for any number of threads.
                .Failed(_) => { fail Broken { index: due } }
            }
            due += 1
            if issued < blocks { let _ = q.jobs.send(issued); issued += 1 }
        }
        if due == blocks { break }
        let .Some(d) = next(q.done) else { break }
        let Done { index, outcome } = move d
        stash[index % window] = .Some(move outcome)
    }
}

fn serial(blocks: u64, bad: u64) -> Vec<u64> fails { Broken } {
    let out: Vec<u64> = []
    for i in 0..blocks {
        match decode(i, bad) {
            .Block(b) => { for x in b { out.push(x) } }
            .Failed(_) => { fail Broken { index: i } }
        }
    }
    out
}

pub fn run(blocks: u64, window: u64, workers: u64, bad: u64) -> Vec<u64> needs { std.tasks.Tasks } fails { Broken } {
    if std.tasks.Tasks.width() <= 1 { return serial(blocks, bad)? }
    let q = Queues { jobs: std.sync.Channel.new(window), done: std.sync.Channel.new(window) }
    let out: Vec<u64> = []
    let verdict = scope {
        let tasks: Vec<std.tasks.Task<(), std.tasks.NoError>> = Vec.new_linear()
        for _ in 0..workers { tasks.push_linear(fork { worker(q, bad) }) }
        let v = try consume(q, blocks, window, mut out)
        q.jobs.close()
        for t in move tasks { t.join_ok() }
        v
    }
    let Queues { jobs, done } = move q
    jobs.release()
    done.release()
    if verdict is .Err(e) { fail e }
    out
}

pub fn main() -> u8 needs { std.sys.Stdio } {
    provide { std.tasks.PoolTasks } {
        let w = std.tasks.Tasks.width()
        let t0 = std.perf.now_ns()
        let v = run(20000, 16, w, 99999999) ?? []
        let t1 = std.perf.now_ns()
        let h: u64 = 0
        for x in v { h = work(h ^ x, 1) }
        let e = try { let _ = run(20000, 16, w, 777)?; 0 } catch { Broken { index } => index }
        let _ = std.sys.Stdio.write_out("w $w n ${v.len()} h $h err at $e, ${(t1 - t0) / 20000} ns/block\n") catch { std.sys.IoError { .. } => () }
    }
    0
}
```

### Producer to bands, with abort (un/bands2)

```blood
namespace bands2

@derive(Copy) pub struct Block { index: u64, value: u8 }

/// One band: its pixels, locked once by its thread for the whole run, and its queue.
struct Band { px: std.sync.Mutex<Vec<u8>>, inbox: std.sync.Channel<Block>, y0: u64 }

fn next(ch: std.sync.Channel<Block>) -> Option<Block> { try { .Some(ch.recv()?) } catch { std.sync.ChannelClosed {} => .None } }

fn close_all(bands: [Band]) { for k in 0..bands.len() { bands[k].inbox.close() } }

fn paint(mut px: [u8], b: Block, at: u64) { for i in 0..px.len() { px[i] = px[i].wrapping_mul(3).wrapping_add(b.value).wrapping_add(((at + i) & 63).to_u8()) } }

fn draw_blocks(mut px: [u8], bands: [Band], k: u64, stride: u64, bad: u64) -> u64 {
    let drawn: u64 = 0
    while next(bands[k].inbox) is .Some(b) {
        if k == bad && b.index == 100 { close_all(bands); return 0 }
        paint(mut px, b, bands[k].y0 * stride)
        drawn += 1
    }
    drawn
}

fn band_worker(bands: [Band], k: u64, stride: u64, bad: u64) -> u64 {
    bands[k].px.with { mut px => draw_blocks(mut px, bands, k, stride, bad) }
}

fn produce(bands: [Band], blocks: u64) -> bool {
    for i in 0..blocks {
        for k in 0..bands.len() { if bands[k].inbox.send(Block { index: i, value: (i % 251).to_u8() }).is_err() { return false } }
    }
    close_all(bands)
    true
}

/// The bands' pixels joined in order, or `.None` when a band gave up.
pub fn stream(stride: u64, height: u64, count: u64, blocks: u64, bad: u64) -> Option<Vec<u8>> needs { std.tasks.Tasks } {
    let rows = height / count
    let bands: Vec<Band> = Vec.new_linear()
    for k in 0..count { bands.push_linear(Band { px: std.sync.Mutex.new(Vec.filled(rows * stride, 0)), inbox: std.sync.Channel.new(4), y0: k * rows }) }
    let whole = true
    scope {
        // One fork per band, not `par_*`: those start only `width()` threads, and a band without
        // a thread fills its queue and stops the producer for ever.
        let tasks: Vec<std.tasks.Task<u64, std.tasks.NoError>> = Vec.new_linear()
        for k in 0..count { tasks.push_linear(fork { band_worker(bands, k, stride, bad) }) }
        whole = produce(bands, blocks)
        for t in move tasks { if t.join_ok() != blocks { whole = false } }
    }
    let image: Vec<u8> = Vec.with_capacity(stride * height)
    for band in move bands {
        let Band { px, inbox, .. } = move band
        inbox.release()
        let part = std.sync.Mutex.into_inner(move px)
        image.push_bytes(part)
    }
    if whole { .Some(image) } else { .None }
}

pub fn main() -> u8 needs { std.sys.Stdio } {
    let h: u64 = 7
    provide { std.tasks.PoolTasks } {
        let a = stream(64, 60, 6, 5000, 99) ?? []
        for b in a { h = h.wrapping_mul(1099511628211) ^ b.to_u64() }
        let b = stream(64, 60, 6, 5000, 3)
        let _ = std.sys.Stdio.write_out("bytes ${a.len()} hash $h aborted ${b.is_none()}\n") catch { std.sys.IoError { .. } => () }
    }
    0
}
```

### Mutex + condvar replacement (un/monitor)

```blood
namespace monitor

/// Condvar for a fixed set of workers. Blood has none, so each worker sleeps on a semaphore of its own.
/// Whoever changes the state calls `ring` after letting go of the lock.
pub struct Bells { waiting: std.sync.Atomic<u64>, sems: Vec<std.sync.Semaphore> }

pub fn Bells.new(workers: u64) -> Bells requires workers <= 64 {
    Bells { waiting: std.sync.Atomic.new(0), sems: [std.sync.Semaphore.new(0) for _ in 0..workers] }
}
/// Call under the state's lock, once the state shows there is nothing to do.
pub fn Bells.enlist(b: Bells, worker: u64) { let _ = b.waiting.fetch_or(1u64 << worker, .SeqCst) }
/// Call after unlocking. Returns after the next `ring`.
pub fn Bells.sleep(b: Bells, worker: u64) { b.sems[worker].acquire(1) }
pub fn Bells.ring(b: Bells) {
    let who = b.waiting.swap(0, .SeqCst)
    for w in 0..b.sems.len() { if (who >> w) & 1 == 1 { b.sems[w].release(1) } }
}

/// The state of a chain of blocks: decode in any order, deliver strictly in order.
struct State { issued: u64, due: u64, ready: Vec<Option<u64>>, blocks: u64, window: u64, out: Vec<u64> }
enum Work { Decode(u64), Wait, Finished }

fn pick(mut s: State, bells: Bells, worker: u64) -> Work {
    if s.due == s.blocks { return .Finished }
    if s.issued < s.blocks && s.issued < s.due + s.window { s.issued += 1; return .Decode(s.issued - 1) }
    bells.enlist(worker)
    .Wait
}
fn store(mut s: State, i: u64, v: u64) {
    s.ready[i % s.window] = .Some(v)
    while std.mem.take(mut s.ready[s.due % s.window]) is .Some(x) { s.out.push(x); s.due += 1 }
}
struct Shared { state: std.sync.Mutex<State>, bells: Bells }

@overflow(wrap)
fn work(seed: u64, n: u64) -> u64 { let h = seed; for i in 0..n { h = (h ^ i) * 1099511628211 }; h }

fn pick_work(sh: Shared, worker: u64) -> Work { sh.state.with { mut s => pick(mut s, sh.bells, worker) } }
fn store_block(sh: Shared, i: u64, v: u64) { sh.state.with { mut s => store(mut s, i, v) } }

fn worker_loop(sh: Shared, worker: u64) {
    loop {
        match pick_work(sh, worker) {
            .Decode(i) => { let v = work(i, 500); store_block(sh, i, v); sh.bells.ring() }
            .Wait => sh.bells.sleep(worker)
            .Finished => { sh.bells.ring(); break }
        }
    }
}

pub fn chain(blocks: u64, window: u64, workers: u64) -> Vec<u64> needs { std.tasks.Tasks } {
    let ready: Vec<Option<u64>> = [.None for _ in 0..window]
    let sh = Shared { state: std.sync.Mutex.new(State { issued: 0, due: 0, ready, blocks, window, out: [] }), bells: Bells.new(workers) }
    std.tasks.parallel_for(workers) { w => worker_loop(sh, w) }
    let Shared { state, .. } = move sh
    let State { out, .. } = std.sync.Mutex.into_inner(move state)
    out
}
pub fn main() -> u8 needs { std.sys.Stdio } {
    provide { std.tasks.PoolTasks } {
        let v = chain(50000, 6, 4)
        let h: u64 = 0
        for x in v { h = work(h ^ x, 1) }
        let _ = std.sys.Stdio.write_out("n ${v.len()} hash $h\n") catch { std.sys.IoError { .. } => () }
    }
    0
}
```

### Stopping on error (un/alln)

```blood
namespace alln
/// Everything a render function may need, under one name.
pub bundle Engine = { std.tasks.PoolTasks }
@derive(Copy, Eq) pub struct Broken { pub at: u64 }
fn part(i: u64, seen: std.sync.Atomic<u64>, bad: u64) -> Result<u64, Broken> {
    let _ = seen.fetch_add(1, .Relaxed)
    if i >= bad { .Err(Broken { at: i }) } else { .Ok(i * i) }
}
/// Stops handing out work at the first failure. Which failure comes back depends on the threads.
fn quick(n: u64, bad: u64, seen: std.sync.Atomic<u64>) -> Vec<u64> needs { std.tasks.Tasks } fails { Broken } {
    std.tasks.all_n(n, std.tasks.Tasks.width()) { i => part(i, seen, bad) }?
}
/// The same failure for any number of threads: the lowest index wins, and nothing past it starts.
fn lowest(n: u64, bad: u64, seen: std.sync.Atomic<u64>) -> Vec<u64> needs { std.tasks.Tasks } fails { Broken } {
    let stop: std.sync.Atomic<u64> = std.sync.Atomic.new(n)
    let out = std.tasks.for_n_bounded(n, std.tasks.Tasks.width()) { i => step(i, bad, seen, stop) }
    let vals: Vec<u64> = []
    for r in out { match r { .Some(.Ok(v)) => vals.push(v), .Some(.Err(e)) => { fail e }, .None => {} } }
    vals
}
fn step(i: u64, bad: u64, seen: std.sync.Atomic<u64>, stop: std.sync.Atomic<u64>) -> Option<Result<u64, Broken>> {
    if i > stop.load(.Relaxed) { return .None }
    let r = part(i, seen, bad)
    if r is .Err(_) { let cur = stop.load(.Relaxed); while cur > i { let (now, won) = stop.compare_exchange(cur, i, .Relaxed, .Relaxed); if won { break }; cur = now } }
    .Some(r)
}
pub fn main() -> u8 needs { std.sys.Stdio } {
    provide { Engine } {
        let s1: std.sync.Atomic<u64> = std.sync.Atomic.new(0)
        let s2: std.sync.Atomic<u64> = std.sync.Atomic.new(0)
        let a = try { quick(10000, 500, s1)?.len() } catch { Broken { at } => 100000 + at }
        let b = try { lowest(10000, 500, s2)?.len() } catch { Broken { at } => 100000 + at }
        let c = (quick(10000, 90000, s1) ?? []).len()
        let _ = std.sys.Stdio.write_out("all_n $a, lowest $b, ran ${s2.load(.Relaxed)}, ok $c\n") catch { std.sys.IoError { .. } => () }
    }
    0
}
```

### Mutex patterns (un/mutexvec)

```blood
namespace mutexvec
struct Part { at: u64, items: Vec<u64> }
fn put(mut v: Vec<Part>, at: u64) { v.push(Part { at, items: [at, at * 2] }) }
/// Mutable state behind a lock: compute first, then hand over plain values.
fn note(m: std.sync.Mutex<Vec<Part>>, at: u64) { m.with { mut v => put(mut v, at) } }
/// A failure inside the critical section unlocks and leaves through `?`.
@derive(Copy) struct Full { at: u64 }
fn note_or_fail(m: std.sync.Mutex<Vec<Part>>, at: u64) fails { Full } {
    let ok = m.with { mut v => if v.len() >= 2 { false } else { put(mut v, at); true } }
    if !ok { fail Full { at } }
}
/// Takes work out under the lock, runs it outside.
fn next_job(m: std.sync.Mutex<Vec<u64>>) -> Option<u64> { m.with { mut v => v.try_pop() } }
/// Moving an owned value in.
fn give(m: std.sync.Mutex<Option<Part>>, move p: Part) { let slot: Option<Part> = .Some(move p); m.with { mut v => std.mem.swap(mut v, mut slot) } }
pub fn main() -> u8 {
    let m: std.sync.Mutex<Vec<Part>> = std.sync.Mutex.new([])
    note(m, 1)
    let a = try { note_or_fail(m, 2)?; 0 } catch { Full { at } => at }
    let b = try { note_or_fail(m, 3)?; 0 } catch { Full { at } => at }
    let v = std.sync.Mutex.into_inner(move m)
    let q: std.sync.Mutex<Vec<u64>> = std.sync.Mutex.new([5, 6])
    let c = next_job(q) ?? 0
    let _ = std.sync.Mutex.into_inner(move q)
    let g: std.sync.Mutex<Option<Part>> = std.sync.Mutex.new(.None)
    give(g, Part { at: 9, items: [] })
    let d = std.sync.Mutex.into_inner(move g)
    (v.len() * 10 + a + b + c + (if d.is_some() { 100 } else { 0 })).to_u8()
}
```

### Containing traps per page (guard/)

```blood
namespace guard

pub shareable extern service CMem { fn c_malloc(n: std.ffi.CSize) -> std.ffi.MutPtr<u8> = "malloc"; }

/// The library's own exports, called through C so that a trap inside comes back as a code.
shareable extern service Guard {
    fn page(ctx: u64, n: u64) -> u64 = "tb_page";
    fn code() -> i32 = "blood_last_trap_code";
}

@derive(Copy) @repr(C) priv struct RawSlice { addr: u64, len: u64 }

/// Copies `v` into memory that is never freed. `from {}`: the result borrows nothing.
pub fn keep<T: std.Copy>(v: [T]) -> [T] from {} needs { CMem, std.Unsafe } {
    let n = v.len()
    let raw = CMem.c_malloc(std.ffi.CSize.from_u64(n * std.mem.size_of<T>() + 16)).raw()
    let base = std.ffi.MutPtr.from_raw<T>(raw + 16)
    for i in 0..n { base.write_at(i, v[i].clone()) }
    std.ffi.MutPtr.from_raw<RawSlice>(raw).write(RawSlice { addr: raw + 16, len: n })
    std.ffi.Ptr.from_raw<[T]>(raw).read()
}

/// Everything a page needs, in memory that is never freed. It crosses the boundary as an address.
@derive(Copy) struct Ctx { doc: [u64], pages: u64 }

fn ctx_at(addr: u64) -> Ctx from {} needs { std.Unsafe } { std.ffi.Ptr.from_raw<Ctx>(addr).read() }
fn ctx_new(c: Ctx) -> u64 needs { CMem, std.Unsafe } {
    let raw = CMem.c_malloc(std.ffi.CSize.from_u64(std.mem.size_of<Ctx>())).raw()
    std.ffi.MutPtr.from_raw<Ctx>(raw).write(c.clone())
    raw
}

/// A page with its own parallel region: page 3 fails inside a worker, page 5 on the page's thread.
fn render(c: Ctx, n: u64) -> u64 needs { std.tasks.Tasks } {
    let sum: std.sync.Atomic<u64> = std.sync.Atomic.new(0)
    std.tasks.parallel_for(3) { w =>
        let at = if n == 3 && w == 2 { 100000 } else { w + n }
        let _ = sum.fetch_add(c.doc[at], .Relaxed)
    }
    if n == 5 { return c.doc[5000] }
    sum.load(.Relaxed) + 1
}

@export("tb_page") pub fn page(ctx: u64, n: u64) -> u64 {
    provide { std.tasks.PoolTasks, std.Unsafe } { render(ctx_at(ctx), n) }
}

pub enum PageResult { Ink(u64), Trapped(i32) }

fn guarded(ctx: u64, n: u64) -> PageResult needs { Guard } {
    let v = Guard.page(ctx, n)
    let code = Guard.code()
    if code != 0 { .Trapped(code) } else { .Ink(v) }
}

fn show(r: PageResult) -> str { match r { .Ink(v) => "ink $v", .Trapped(c) => "trapped $c" } }

fn run() -> i32 needs { std.sys.Stdio, std.sys.Env, Guard, CMem, std.Unsafe, std.tasks.Tasks } {
    let doc: Vec<u64> = [i for i in 0..100]
    let ctx = ctx_new(Ctx { doc: keep(doc), pages: 8 })
    let traps: u64 = 0
    let first: str = ""
    for round in 0..200 {
        let out = std.tasks.for_n_bounded(8, std.tasks.Tasks.width()) { n => guarded(ctx, n) }
        let line: str = ""
        for r in out { line.push(show(r)); line.push("; "); if r is .Trapped(_) { traps += 1 } }
        if round == 0 { first = line } else { assert line == first }
    }
    let args = std.os.args().len()
    try { std.sys.Stdio.write_out("w ${std.tasks.Tasks.width()} args $args $first traps $traps\n")? } catch { std.sys.IoError { .. } => {} }
    0
}

@export("tb_main") pub fn tb_main() -> i32 {
    provide { std.sys.Host, std.tasks.PoolTasks, Guard, CMem, std.Unsafe } { run() }
}
```

Manifest, C host and build:

```blood
Package { name: "guard", version: "0.1.0", ffi: Ffi { symbols: ["tb_*", "blood_last_trap_code", "malloc"] } }
```

```c
#include <stdint.h>
int32_t tb_main(void);
int main(void) { return tb_main(); }
```

```sh
blood build guard --emit staticlib -o libtb.a && cc host.c libtb.a -o host
```

### Large main stack (stk/host.c)

```c
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
uint64_t tb_deep(uint64_t, uint64_t); int32_t blood_last_trap_code(void); const char *blood_last_trap_msg(void); int32_t blood_thread_enter(void); void blood_thread_leave(void);
static uint64_t n, w;
static void *body(void *p) { (void)p; int e = blood_thread_enter(); uint64_t v = tb_deep(n, w); int32_t c = blood_last_trap_code(); printf("enter %d depth %llu worker %llu -> %llu trap %d %s\n", e, n, w, v, c, c ? blood_last_trap_msg() : ""); blood_thread_leave(); return 0; }
int main(int c, char **v) { (void)c; n = strtoull(v[1], 0, 10); w = strtoull(v[2], 0, 10); pthread_attr_t a; pthread_attr_init(&a); pthread_attr_setstacksize(&a, 512ul << 20); pthread_t t; pthread_create(&t, &a, body, 0); pthread_join(t, 0); puts("alive"); return 0; }
```
