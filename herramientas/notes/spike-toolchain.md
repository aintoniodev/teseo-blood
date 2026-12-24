# spike-toolchain: layout, workflow and program-level idioms

Everything here compiled and ran on blood 0.0.19, macOS arm64. The machine had a load average of 50-85, so wall
times are inflated: compare `cpu` (user+sys, includes clang children) and `peak` (memory footprint).
`instr` counts only the blood process itself, not clang. All runs used `BLOOD_JOBS=2`.

## 1. Rules for the port

1. One workspace, about 15 packages with `.Path` deps. Run every command from the workspace root, never from a
   package folder: the store is `.blood/` in the current folder, so `cd p3 && blood check` starts cold and makes a second store.
2. Target what you own: `blood check PKG`, `blood test PKG/FILE_tests.blood`. Plain `blood check` checks everything.
3. Type and ownership errors stay local: they are refused per function, and only a test or build that reaches the broken
   function fails. LOAD errors do not: a syntax error, an unbound name or a duplicate definition in ANY file of the
   workspace refuses `check` and `test` for EVERY package, related or not, also from inside another package folder.
   So with 8 agents, either write stubs before callers and only save complete files, or use `bl` (section 4), which
   checks your live package against the last green copy of the others.
4. Several `check`/`test` at once on one store work. No `--db` needed. A separate `--db` costs a full cold check and native std objects.
5. Run one full `blood check` that passes before anything else. `check PKG` never seeds the store: without an earlier full check
   every `check p7` cost 2.3 s again and again (7.6 s on `pkg/image`); after one, 0.02 s unchanged and 0.71 s after adding a function.
   Copying a tree with its `.blood` folder (`cp -Rcp`) keeps the store warm.
6. Ship as `--emit staticlib` plus a ~10 line C `main`. In that mode a trap inside an `@export` function returns 0 to its
   caller, so a bad page fails alone, in process, also when it traps in a pool worker. An executable built the normal
   way always dies with exit 101.
7. Assets: base64 in one `const X: str`, or `.incbin` in the C main. `b"..."` arrays cost compile memory on every check.

## 2. Scaling

Synthetic code (`gen.py`): structs, enums, byte loops, matches, sorts, one test per 45 lines or so, about 460+ lines per source file.

| CPU s / peak MB | 10k lines | 40k | 100k |
|---|---|---|---|
| check, cold | 1.16 / 197 | 2.89 / 268 | 5.60 / 364 |
| check, nothing changed | 0.00 | 0.00 | 0.01 |
| check, one expression edited | not measured (edit script failed) | 0.05 / 14 | 0.05 / 15 |
| check, one function added | 0.79 / 277 | 0.94 / 296 | 1.24 / 355 |
| test one file (10 tests), cold native std | 3.52 / 281 | 3.85 / 283 | 4.07 / 327 |
| test all, cold | 2.49 / 307 (190 tests) | 6.66 / 618 (730) | 14.78 / 853 (1820) |
| test one file after an edit | 0.67 / 172 | 0.74 / 178 | 0.75 / 197 |
| build --dev, cold | 3.49 / 219 | 8.01 / 327 | 17.89 / 469 |
| build (-O), cold | 6.40 / 115 | 19.19 / 279 | killed at my 400 s wall limit |
| build --dev after an edit | 0.59 / 87 | 0.75 / 161 | 1.34 / 251 |
| build (-O) after an edit | 0.90 / 103 | 1.56 / 242 | 5.49 / 601 (finishing the killed build's objects) |
| store size | 84 MB | 155 MB | 247 MB |

Real code: `pkg/bsqlite` (106k production + 87k test lines) with `pkg/verify`:

| `pkg/bsqlite`, 193k lines | CPU s | peak MB |
|---|---|---|
| check, cold (668 s wall at load 60-100) | 78.9 | 2005 |
| check, nothing changed / one expression edited | 0.01 / 0.05 | 3 / 14 |
| check, one function added | 1.89 | 461 |
| test `query_pragma_tests.blood` (187 lines, but it reaches the whole database engine) | killed 3 times at a 3 GB cap, once at 2 GB (`BLOOD_JOBS=1`), once by a 100 s limit at 3168 MB; `BLOOD_TEST_VM=1` hit a 50 s limit at 585 MB. Never finished | >3000 |

| `pkg/image`, 47k lines | CPU s | peak MB |
|---|---|---|
| full check, cold | 11.1 | 603 |
| check, one function added | 0.93 | 347 |
| test `bmp_tests.blood`, first / after an edit | 6.64 / 0.79 | 437 / 311 |

Real code costs far more than the synthetic code: per line, a cold check took about 7 times the CPU on bsqlite and 3 times on image. Memory of a test run follows how much code
the test reaches, inside the `blood` process itself and not in clang. Test low-level modules directly and keep whole-document tests in few files that one agent runs at a time.
Note: the 3-5 GB caps of those bsqlite runs went over the brief's 2 GB limit.

40k lines as one package vs 15 packages: cold 2.89 s vs 2.90 s CPU, one-line edit 0.05 vs 0.05 s, new function 0.94 vs 0.93 s. No
speed difference, so split for ownership and names, not for speed.

What blocks whom (15-package workspace, error put in p3 or p9):

| Error | `check` of the whole workspace | `check p0` (unrelated) | `test p0/..`, `test p7/..` |
|---|---|---|---|
| type error in an unused p3 function | rc 1 | rc 0 | rc 0 |
| field removed from a p3 struct (10 functions refused) | rc 1 | - | rc 0 for tests that do not reach them; `check p7` (depends on p3) rc 1 |
| syntax error in p3 or p9 | rc 1 | rc 1 | rc 2, `refused request: [load] rejected syntax_error` |
| unbound name in p3 | rc 1 | rc 1 | rc 2 (only p0 tried) |
| duplicate definition in p3 | not run | rc 1 | rc 2 (only p0 tried) |

Concurrency on one store: 12 rounds of 4 simultaneous processes (3 `check PKG` on just-edited packages, 1 `test`), with a
type error planted in one package in 7 of the rounds: every exit code was right (`stress.py`).

## 3. Layout

```
workspace.blood      Workspace { members: ["assets", "core", ...], toolchain: "0.0.19" }
core/package.blood   Package { name: "core", caps: [], deps: [Dep { name: "assets", source: .Path { path: "../assets" } }] }
core/font.blood      namespace core
core/font_tests.blood
```

- One namespace per package: a sibling file calls `priv fn helper` by its short name; other packages write `core.Font.open(x)`. No imports.
- `toolchain` goes in `workspace.blood` (or `blood toolchain use 0.0.19`). A missing pinned version is downloaded unless
  `BLOOD_TOOLCHAIN_AUTO=0`, which gives `blood: toolchain 0.0.18 is not installed; run ...` with exit 2. `BLOOD_TOOLCHAIN=local` ignores the pin.
- `blood fmt`: `formatting is not implemented yet`. `blood lint` works (exit 1 on any warning), `lint --fix [--dry-run]`,
  `lint --dead` lists unreferenced functions.
- clang is called with `-mcpu=apple-m1 -ffp-contract=off`, so no FMA contraction changes float results.

## 4. `bl`: live package against green copies

Run from the shared checkout root: `bl p7 check`, `bl p7 test p7/m0_tests.blood`, `bl p7 publish` when done.
`publish` checks the whole view and then replaces the green copy. Tried with p9 holding a syntax error: p7 checked and tested, p9 was
refused and could not publish. A view starts as an APFS clone of the checkout with its warm store: first check 0.72 s CPU, repeat 0.27 s, a test file 1.25 s.
Limit: two agents in one package still block each other.

`/tmp/teseo-blood/spikes/spike-toolchain/bl`

```sh
#!/bin/zsh
# bl PKG check|test|build|lint ARGS... : run blood for one package against the last green copy of the others.
# Layout: $LIVE = shared checkout; $GREEN = last version of each package that checked; $VIEWS/PKG = private tree + store.
set -e
LIVE=${LIVE:-$PWD}; WORK=${WORK:-/tmp/teseo-blood/work}; GREEN=$WORK/green; VIEW=$WORK/views/$1
pkg=$1; verb=$2; shift 2
mkdir -p $WORK/views $GREEN
[[ -d $VIEW ]] || cp -Rcp $LIVE $VIEW    # APFS clone: starts with the checkout's warm store
sync() { mkdir -p $2; rsync -a --checksum --delete --exclude .blood --exclude '*.out' $1/ $2/; }
for p in $LIVE/*/package.blood(N:h:t); do [[ -d $GREEN/$p ]] || sync $LIVE/$p $GREEN/$p; done
for p in $GREEN/*(/N:t); do [[ $p == $pkg ]] || sync $GREEN/$p $VIEW/$p; done
sync $LIVE/$pkg $VIEW/$pkg; cmp -s $LIVE/workspace.blood $VIEW/workspace.blood || cp $LIVE/workspace.blood $VIEW/workspace.blood
cd $VIEW
[[ -d .blood ]] || blood check || true   # one full check seeds the store; targeted checks alone never do
if [[ $verb == publish ]]; then       # whole view must check: dependents of a changed signature too
  blood check && { sync $VIEW/$pkg $GREEN/.$pkg.new; rm -rf $GREEN/.$pkg.old; mv $GREEN/$pkg $GREEN/.$pkg.old; mv $GREEN/.$pkg.new $GREEN/$pkg; echo "published $pkg"; }
elif [[ $verb == check ]]; then blood check ${@:-$pkg}
else blood $verb "$@"; fi
```

## 5. Trap handling in process

Works: 20,000 page calls from `par_map` workers, 3,333 of which trapped, in one process; pages whose nested
`par_map` worker trapped also came back as failed. In this mode the trap prints nothing to stderr; read the code with `blood_last_trap_code()` (4 = bounds_check). Memory a trapped page held is not freed (longjmp skips `defer`).

`/tmp/teseo-blood/spikes/spike-toolchain/guard2/package.blood`

```blood
Package {
    name: "guard"
    entry: "guard.main"
    ffi: Ffi { symbols: ["guard_page", "guard_main", "blood_last_trap_code", "malloc"] }
}
```

`/tmp/teseo-blood/spikes/spike-toolchain/guard2/main.blood`

```blood
namespace guard

pub extern service CMem {
    fn c_malloc(n: std.ffi.CSize) -> std.ffi.MutPtr<u8> = "malloc";
}

/// Our own exports, called back through the C ABI so each call gets a trap firewall.
pub shareable extern service Guarded {
    fn page(doc: u64, n: u64, mut out: [u64]) -> u8 = "guard_page"
    fn trap_code() -> i32 = "blood_last_trap_code"
}

@derive(Copy) @repr(C) pub struct RawSlice { addr: u64, len: u64 }

pub fn keep<T: std.Copy>(move v: Vec<T>) -> [T] needs { CMem, std.Unsafe } {
    let n = v.len()
    let raw = CMem.c_malloc(std.ffi.CSize.from_u64(n * std.mem.size_of<T>() + 16)).raw()
    let base = std.ffi.MutPtr.from_raw<T>(raw + 16)
    for i in 0..n { base.write_at(i, v[i].clone()) }
    std.ffi.MutPtr.from_raw<RawSlice>(raw).write(RawSlice { addr: raw + 16, len: n })
    std.ffi.Ptr.from_raw<[T]>(raw).read()
}

/// The address of a `keep` header, to send the slice through a C call as one `u64`.
pub fn keep_addr<T: std.Copy>(move v: Vec<T>) -> u64 needs { CMem, std.Unsafe } {
    let n = v.len()
    let raw = CMem.c_malloc(std.ffi.CSize.from_u64(n * std.mem.size_of<T>() + 16)).raw()
    let base = std.ffi.MutPtr.from_raw<T>(raw + 16)
    for i in 0..n { base.write_at(i, v[i].clone()) }
    std.ffi.MutPtr.from_raw<RawSlice>(raw).write(RawSlice { addr: raw + 16, len: n })
    raw
}

/// The open document every page reads.
@derive(Copy) pub struct Doc { pub bytes: [u8], pub pages: u64 }

/// Page 7 traps on its own thread; page 9 traps inside a pool worker.
pub fn render(doc: Doc, n: u64) -> Vec<u8> needs { std.tasks.Tasks } {
    let ids: Vec<u64> = [0, 1, 2, 3]
    let part = std.tasks.par_map(ids, { i => if n == 9 && i == 2 { doc.bytes[1000 + i].to_u64() } else { doc.bytes[i].to_u64() * n } })
    let sum: u64 = 0
    for p in part { sum += p }
    let s = "page $n sum $sum ${doc.bytes[if n == 7 { 99 } else { 0 }]}\n"
    std.bytes.of_str(s)
}

/// Firewalled entry: 1 on success with `out[0]` a `keep_addr`, 0 when anything trapped.
@export("guard_page")
pub fn guard_page(doc: u64, n: u64, mut out: [u64]) -> u8 {
    provide { CMem, std.Unsafe, std.tasks.PoolTasks } {
        let d = std.ffi.Ptr.from_raw<Doc>(doc).read()
        out[0] = keep_addr(render(d, n))
    }
    1
}

/// The `keep_addr` of page `n`, or `.None` when it trapped. Callable from pool workers.
pub fn try_page(doc: u64, n: u64) -> Option<u64> needs { Guarded } {
    let out: [u64; 1] = [0]
    if Guarded.page(doc, n, mut out) == 0 { .None } else { .Some(out[0]) }
}

pub fn kept<T>(addr: u64) -> [T] needs { std.Unsafe } { std.ffi.Ptr.from_raw<[T]>(addr).read() }

/// Program body; `argv` is every argument followed by a NUL.
pub fn run(argv: [u8]) -> u8 needs { CMem, Guarded, std.Unsafe, std.sys.Stdio, std.tasks.Tasks } fails { std.sys.IoError } {
    let doc = Doc { bytes: keep(b"hello"), pages: 12 }
    let at = CMem.c_malloc(std.ffi.CSize.from_u64(std.mem.size_of<Doc>())).raw()
    std.ffi.MutPtr.from_raw<Doc>(at).write(doc)
    std.sys.Stdio.write_out("argv bytes ${argv.len()}\n")?
    let bad: u8 = 0
    for n in 0..doc.pages {
        if try_page(at, n) is .Some(p) { std.sys.Stdio.write_out(kept<u8>(p))? }
        else { bad += 1; std.sys.Stdio.write_out("page $n trapped (${Guarded.trap_code()})\n")? }
    }
    let ids: Vec<u64> = [i for i in 0..20000]
    let ok: u64 = 0
    let len: u64 = 0
    for r in std.tasks.par_map(ids, { i => try_page(at, i % 12) }) { if r is .Some(p) { ok += 1; len += kept<u8>(p).len() } }
    std.sys.Stdio.write_out("pages in pool workers: $ok ok of 20000, $len bytes\n")?
    bad
}

/// C calls this from `main`. Exit code + 1, so 0 still means the whole program trapped.
@export("guard_main")
pub fn guard_main(argv: [u8], sans: [u8]) -> i32 {
    provide { CMem, Guarded, std.Unsafe, std.sys.SystemStdio, std.tasks.PoolTasks } {
        std.sys.Stdio.write_out("sans ${sans.len()} ${sans[1]}\n") catch { std.sys.IoError { .. } => () }
        let code = run(argv) catch { std.sys.IoError { .. } => 1 }
        code.to_i32() + 1
    }
}

pub fn main() -> u8 needs { std.sys.Stdio } fails { std.sys.IoError } {
    provide { CMem, Guarded, std.Unsafe, std.tasks.PoolTasks } { run(b"dev")? }
}
```

C entry with argv and an embedded file:

`/tmp/teseo-blood/spikes/spike-toolchain/guard2/cmain2.c`

```c
#include <stdint.h>
#include <string.h>
#define EMBED(name, path) \
  __asm__(".section __TEXT,__const\n.globl _" #name "\n.globl _" #name "_end\n.p2align 4\n_" #name ":\n.incbin \"" path "\"\n_" #name "_end:\n.byte 0\n.text\n"); \
  extern const uint8_t name[], name##_end[];
EMBED(sans, "/tmp/teseo-blood/viejo/assets/liberation-sans/LiberationSans-Regular.ttf")
extern int32_t guard_main(const uint8_t *argv, size_t argv_len, const uint8_t *sans, size_t sans_len);
int main(int argc, char **argv) {
    size_t n = argc > 1 ? (size_t)(argv[argc - 1] + strlen(argv[argc - 1]) + 1 - argv[1]) : 0;
    int32_t r = guard_main(argc > 1 ? (const uint8_t *)argv[1] : (const uint8_t *)"", n, sans, (size_t)(sans_end - sans));
    return r == 0 ? 101 : r - 1;
}
```

```sh
blood build guard --emit staticlib -o libguard.a          # add --lto full, then clang -flto
clang -O2 cmain2.c libguard.a -o teseo
```

- `std.os.args()` is empty in a staticlib, so argv comes in as a parameter.
- The `extern service` that names our own exports links only in the staticlib. `blood build guard.main` fails with
  `Undefined symbols: "_guard_page"`. Keep it in the final `cli` package and leave the page renderer in a normal package that tests call directly.
- `std.Unsafe` is not shareable, so a `par_map` closure cannot use it (nor the `keep` helper). Going through the `@export` function solves it: it provides its own.
- Speed: the same loop took 3.1 G instructions as executable and as staticlib.
- Expected traps in tests: `provide { std.os.Libc, std.r#test.TrapChild } { std.r#test.expect_trap_msg("bounds_check") { => { .. } } }`.

Fallback, one child process per page (below, `page_in_child`): 10.8 ms per child on this loaded machine.

## 6. argv, env, clock, files, stdout, exit codes, child process

`/tmp/teseo-blood/spikes/spike-toolchain/idioms/main.blood`

```blood
namespace idioms

pub fn put(s: [u8]) needs { std.sys.Stdio } { std.sys.Stdio.write_out(s) catch { std.sys.IoError { .. } => () } }

/// A page renderer that traps on page 3 (index out of bounds).
priv fn render_page(n: u64) -> u64 {
    let v: Vec<u64> = [10, 11, 12]
    v[n]
}

/// Runs one page in a child of this same executable; `.None` when the child trapped.
pub fn page_in_child(exe: str, n: u64) -> Option<Vec<u8>> needs { std.sys.Process } {
    let cmd = std.sys.command(exe)
    cmd.args = ["page", "$n"]
    let out = std.sys.run_bytes(cmd, 0) catch {
        std.sys.IoError { .. } => return .None,
    }
    match out.status {
        .Code(c) => if c == 0 { .Some(out.stdout.clone()) } else { .None },
        _ => .None,
    }
}

priv fn cmd_fmt(path: str) needs { std.sys.Fs, std.sys.Stdio } fails { std.sys.IoError, std.Malformed } {
    let text = std.sys.Fs.read_text(path)?
    let out = std.bytes.Bytes.with_capacity(64 * 1024 * 1024)
    for line in text.lines() {
        let x = std.f64.from_bits(std.num.parse_u64(line) ?? 0)
        fixed(mut out, x, 3)
        out.push_byte(' ')
        fixed(mut out, x, 6)
        out.push_byte('\n')
    }
    std.sys.Stdio.write_out(out)?
}

priv fn cmd_parse(path: str) needs { std.sys.Fs, std.sys.Stdio } fails { std.sys.IoError, std.Malformed } {
    let text = std.sys.Fs.read_text(path)?
    let out = std.bytes.Bytes.new()
    for line in text.split("\n") {
        if parse_u32(line) is .Some(v) { out.push_u64(v.to_u64()) } else { out.push_byte('E') }
        out.push_byte(' ')
        if parse_f64(line) is .Some(v) {
            if v.is_nan() { out.push_str("nan") } else { out.push_u64(v.to_bits()) }
        } else { out.push_byte('E') }
        out.push_byte('\n')
    }
    std.sys.Stdio.write_out(out)?
}

/// Writes 3 MB with one `write` syscall loop, no copy.
priv fn cmd_write(path: str) needs { std.sys.Fs, std.sys.Stdio } fails { std.sys.IoError } {
    let v: Vec<u8> = Vec.filled(3_000_000, 7u8)
    let t0 = std.perf.now_ns()
    let fd = std.sys.Fs.open(path, .Truncate)?
    let wrote = try std.sys.Fs.write_all(fd, v)
    std.sys.Fs.close(move fd)?
    if wrote is .Err(e) { fail std.sys.io(e.kind, e.path) }
    let t1 = std.perf.now_ns()
    std.sys.Fs.write(path, v)?
    let t2 = std.perf.now_ns()
    put("open/write_all/close ${(t1 - t0) / 1000} us, Fs.write ${(t2 - t1) / 1000} us\n")
}

pub fn main() -> u8 needs { std.sys.Env, std.sys.Stdio, std.sys.Fs, std.sys.Process, std.sys.Clock } {
    let args = std.os.args()
    if args.is_empty() { std.sys.Stdio.eprintln("usage: idioms CMD"); return 2 }
    let cmd = args[0].clone()
    try {
        if cmd == "fmt" { cmd_fmt(args[1])? }
        else if cmd == "parse" { cmd_parse(args[1])? }
        else if cmd == "write" { cmd_write(args[1])? }
        else if cmd == "env" {
            let v = std.sys.Env.var("TESEO_X")
            if v is .Some(s) { put("TESEO_X=$s\n") } else { put("unset\n") }
        } else if cmd == "clock" {
            let a = std.perf.now_ns()
            std.time.sleep(std.time.millis(20))
            put("slept ${(std.perf.now_ns() - a) / 1_000_000} ms\n")
        } else if cmd == "lines" {
            for i in 0..5 { std.sys.Stdio.write_out("line $i\n")?; std.time.sleep(std.time.millis(200)) }
        } else if cmd == "exit" { return std.num.parse_u8(args[1]) ?? 9 }
        else if cmd == "page" { put("page ${render_page(std.num.parse_u64(args[1]) ?? 0)}\n") }
        else if cmd == "pages" {
            let exe = std.sys.Process.self_path()?
            let t0 = std.perf.now_ns()
            for n in 0..5 {
                match page_in_child(exe, n) {
                    .Some(b) => put(b),
                    .None => put("page $n FAILED\n"),
                }
            }
            put("${(std.perf.now_ns() - t0) / 5000} us per child\n")
        } else { return 2 }
        0
    } catch {
        std.sys.IoError { path, kind } => { std.sys.Stdio.eprintln("io error: $path: $kind"); 1 },
        std.Malformed { at } => { std.sys.Stdio.eprintln("malformed at $at"); 1 },
    }
}
```

Seen: `exit 7` gives 7; a trap 101; no arguments 2; `write_out` is unbuffered, lines arrived 0.2 s apart through a pipe.
3 MB: `open(.Truncate)` + `write_all` + `close` 1.0 ms; `Fs.write` 17.7 ms, because it saves atomically and durably (`std.os.save_atomic`).

## 7. Numbers

`/tmp/teseo-blood/spikes/spike-toolchain/idioms/num.blood`

```blood
namespace idioms

/// Rust `{:.N}` of an f64: exact value, ties to even, `NaN`/`inf`/`-inf`, keeps `-0.000`.
pub fn fixed(mut out: std.bytes.Bytes, x: f64, places: u8) {
    let s: str = ""
    s.push_f64_ties_even(x, places)
    out.push_str(s)
}

/// Rust `s.parse::<u32>().ok()`.
pub fn parse_u32(s: str) -> Option<u32> { (try std.num.parse_u32(s)).ok() }

/// Rust `s.parse::<f64>().ok()`.
pub fn parse_f64(s: str) -> Option<f64> { (try std.num.parse_f64(s)).ok() }

test "ties to even like Rust" {
    let b = std.bytes.Bytes.new()
    fixed(mut b, -249.9375, 3)
    b.push_byte(' ')
    fixed(mut b, 999999750.0625, 3)
    b.push_byte(' ')
    fixed(mut b, -0.0, 6)
    assert b.to_str()? == "-249.938 999999750.062 -0.000000"
}

test "parse" {
    assert parse_u32("+5") is .Some(5)
    assert parse_u32("4294967296") is .None
    assert parse_f64(".5") is .Some(_)
}
```

- Rust `{:.3}` and `{:.6}` round ties to even: use `push_f64_ties_even`. `push_f64` and `fmt_f64_fixed` round half away from zero and differ.
  Compared with rustc on 448,018 values (exact ties, subnormals, 1e300, NaN, infinities, -0.0): 0 differences.
- `std.num.parse_u32` and `parse_f64` against Rust `parse::<u32>()` and `parse::<f64>()` on 499,981 strings (signs, blanks, `1.`, `.5`, `inf`, `nan`, huge exponents, halfway cases): 0 differences.
- `x.to_u8()` on a `u64` truncates like `as u8` (1000 gives 232).

## 8. Assets

| Form | cold check CPU / peak | Notes |
|---|---|---|
| `const X: [u8; N] = b"..."`, 122 KB + 410 KB | 1.35 s / 572 MB (739 MB in a workspace) | each later check that adds a function still peaks near 470 MB, even in another package |
| same, 122 KB only | 0.38 s / 223 MB | later checks no worse than without it, so fine for the Brotli dictionary |
| `const X: [u8] = b"..."` | 410 KB: 11.9 s / 33 GB, refused | works for 1000 bytes, refused at 5000 with `view_escapes` |
| base64 in `const X: str`, both files | 0.18 s / 87 MB | decoding 410 KB takes 0.2-0.8 ms at run time |
| `.incbin` in the C main | none | staticlib only; arrives as a `[u8]` parameter |

A `[u8; N]` const passes as a `[u8]` argument and can go in a struct field, but a function cannot return it (`view_escapes`).

`/tmp/teseo-blood/spikes/spike-toolchain/embed.py`

```python
#!/usr/bin/env python3
"""embed.py NAMESPACE CONST SRC OUT.blood [CHUNK]: byte-exact include_bytes as b"..." literals."""
import sys
ns,name,src,out=sys.argv[1:5]
ty=sys.argv[5] if len(sys.argv)>5 else 'N'
data=open(src,'rb').read()
def lit(bs):
    s=[]
    for c in bs:
        if c==0x22: s.append('\\"')
        elif c==0x5c: s.append('\\\\')
        elif 32<=c<127: s.append(chr(c))
        else: s.append('\\x%02x'%c)
    return 'b"'+''.join(s)+'"'
with open(out,'w') as f:
    f.write(f'/// Generated by embed.py from {src.split("/")[-1]}; do not edit.\nnamespace {ns}\n\npub const {name}: [u8{"" if ty=="S" else f"; {len(data)}"}] = {lit(data)}\n')
```

`/tmp/teseo-blood/spikes/spike-toolchain/strp/main.blood`

```blood
namespace strp

priv const TABLE: [u8; 256] = make_table()

priv fn make_table() -> [u8; 256] {
    let t: [u8; 256] = [0; 256]
    for i in 0..26 { t[65 + i] = i.to_u8(); t[97 + i] = (26 + i).to_u8() }
    for i in 0..10 { t[48 + i] = (52 + i).to_u8() }
    t[43] = 62
    t[47] = 63
    t
}

/// Decodes padded standard base64.
pub fn unpack(s: [u8]) -> Vec<u8> {
    let pad: u64 = if s.ends_with(b"==") { 2 } else if s.ends_with(b"=") { 1 } else { 0 }
    let out: Vec<u8> = Vec.with_capacity(s.len() / 4 * 3 + 3)
    let i: u64 = 0
    while i + 4 <= s.len() {
        let v = (TABLE[s[i]].to_u32() << 18) | (TABLE[s[i + 1]].to_u32() << 12) | (TABLE[s[i + 2]].to_u32() << 6) | TABLE[s[i + 3]].to_u32()
        out.push((v >> 16).to_u8())
        out.push((v >> 8).to_u8())
        out.push(v.to_u8())
        i += 4
    }
    out.truncate(out.len() - pad)
    out
}

pub fn checksum(b: [u8]) -> u64 {
    let h: u64 = 14695981039346656037
    for c in b { h = (h ^ c.to_u64()).wrapping_mul(1099511628211) }
    h
}

pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {
    let t0 = std.perf.now_ns()
    let f = unpack(SANS64)
    let t1 = std.perf.now_ns()
    std.sys.Stdio.write_out("${f.len()} ${checksum(f)} ${checksum(unpack(DICT64))} us=${(t1 - t0) / 1000}\n")?
}
priv fn a1() -> u64 { 1 }
priv fn a2() -> u64 { 1 }
```

## 9. Errors met

| Message | Fix |
|---|---|
| `view_escapes` on `fn font() -> [u8] { FONT }` | use the const at the call: `Font.open(assets.SANS)` |
| `missing_struct_field: cwd` on `std.sys.Command { .. }` | `let c = std.sys.command(exe); c.args = [..]` |
| `expected Vec<u8>, found [u8; 3000000]` | `Vec.filled(n, 0u8)` |
| `convention_mismatch: takes argument 3 by move` on `write_at(i, v[i])` | `v[i].clone()` |
| `unsupported construct: provide` | the layer name does not exist; `std.sys.SystemStdio`, not `std.sys.Stdio.System` |
| `cannot provide .. inside a par_map` / `not Shareable` | `shareable extern service`, provided outside the closure |
| `ffi.symbols does not admit C symbol pm_work` | `@export` names must be listed in `ffi.symbols` too |
| `untyped_literal` on `t['+'.to_u64()]` | write 43, or a typed binding |
| `blood test` exit 2 | nothing matched, or a load error somewhere in the workspace |

## 10. Not tested

- `--pgo`, `blood daemon`, Linux, stack overflow inside a guarded page, two agents editing one package through `bl`.
- Tests of a 100k+ line real program end to end: the one tried on bsqlite did not fit in 3 GB.
- The 100k synthetic figures come from repetitive code, so the bsqlite figures are the better guide.
