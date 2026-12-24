# spike-speed: how fast is Blood 0.0.19 on Teseo kernels

Apple silicon Mac, rustc 1.100.1 (opt-level 3, fat LTO, 1 codegen unit = Teseo's release profile), machine loaded (load average 34-60).
Instructions and cycles come from `/usr/bin/time -l`. Cycles are the minimum of 3 runs; instructions are the last run. Whole process, setup included.
Noise seen: instructions about 1%, cycles about 5-10%. Differences inside that are parity, not wins.
Same checksum of the full output in every row, so the outputs are bit identical.

## Results (millions; Rust / first Blood draft / tuned Blood)

| kernel | instr | cycles |
|---|---|---|
| inflate_reusing, text 4 MB x40 | 1508 / 1716 / 1462 | 434 / 598 / 409 |
| inflate_reusing, image-like x40 | 904 / 1043 / 911 | 406 / 402 / 374 |
| inflate_reusing, noise residual 2 MB x40 | 1655 / 1923 / 1685 | 872 / 971 / 880 |
| adler32 1 MB x500 (Rust NEON padal, Blood UDOT) | 181 / 376 / 218 | 47 / 104 / 45 |
| edge_hits16 x5M (f32x4) | 727 / 840 / 671 | 174 / 200 / 165 |
| grid_cells2 4096 pts x1000 (scalar in Rust too) | 96 / 108 / 108 | 27 / 26 / 25 |
| accum deposit + sweep, 200 lines 640x480, x200 | 2188 / 2642 / 2001 | 1010 / 985 / 1013 |

The first draft already had `@overflow(wrap)`, fixed arrays with masks and entry guards. Its accum row is the struct-method version (`accum.blood`), the tuned one is `accum2.blood`.
The accum port leaves out the conflict entries, `horizontal` and the exact rasterizer: Rust and Blood both run the same cut-down version. `conflict` is inline in Blood and out of line in Rust.
grid was measured as one-point calls inside a loop.

Fidelity: 120000 corrupted or truncated streams (`fuzz1.z`: dynamic + stored blocks, `fuzz2.z`: fixed block) gave the same output or the same error text as Rust, with no trap.

### Blood's own inflate is faster than Teseo's serial one
`std.compress.deflate.inflate_zlib_into(data, Options { max_out: N }, mut out)`, same three files, instr / cycles:
text 994 / 328, image 830 / 269, residual 1757 / 489. That is 24%, 34% and 44% fewer cycles than Rust.
It fails with an enum (`Malformed, Truncated, OutputTooLarge, ChecksumMismatch, BlockLimit, UnsupportedDictionary`), not Teseo's texts.
Option: use it when it succeeds and rerun the ported decoder on failure to get Teseo's text and partial output. NOT tested: its accept/reject set against Teseo's on bad streams (`max_blocks` has a default too), chunked use, memory.

## What closed the gap, one at a time

1. **`@overflow(wrap)` on every kernel.** Same tuned code with default checks: inflate text 1588 (+9%), image 1086 (+19%), residual 2058 (+22%) instr; adler 352 vs 220 (+60%), 72 vs 46 Mcycles. edge, grid and accum did not get slower. A checked integer add also stops vectorization: `d[i] = a[i] + b[i]` went from 80 to 677 Minstr (35 to 123 Mcycles).
2. **Turn an unpredictable `if` into arithmetic.** `let first = if dist == 0 { literals } else { word }` became a branch even with the load hoisted; Rust gets a `csel`. With a mask, inflate text went from 594 to 440 Mcycles, instructions 1564 to 1498. This was the largest gap. Look for it when instructions match and cycles do not.
3. **Never lend a hot local as `mut`.** `f(mut at)` in a cold path forced `at` into the stack on every loop turn. Copy to a temp, lend the temp, copy back. (Seen in the assembly; not timed alone.)
4. **Cut the slice once, then use constant offsets.** `let w = data[at..at + 64]` then `load(w, 0)`, `load(w, 16)`: adler 376 to 187 Minstr. For `mut`, pass `mut buf[a..b]` to an `@inline(always)` helper that starts with `if span.len() < need { return }`.
5. **Inline head, out-of-line tail** for copies (`copy_match` / `copy_match_slow`): image 1002 to 923, residual 1882 to 1746 Minstr.
6. **u32 for shift counts and bit counts, u64 for positions.** AArch64 folds the byte extension when the count is u32: residual 1741 to 1685 Minstr. A `[u32]` can be indexed with a u32 directly (checks fine).
7. **Structs of `Vec`s: cut each `Vec` once at the top** and pass row slices down, instead of `a.cells[i]` through `mut a`: accum 2642 to 1986 Minstr. Cycles did not move.
8. **One-comparison min/max.** `std.f32.min/max` handle NaN and signed zero with several branches. `if a < b { a } else { b }` with the never-NaN value in `b` is one instruction pair. Same result as Rust `min` unless both are zeros of different sign or `b` is NaN.
9. **Split UDOT over several accumulators.** Chained on one: 187 Minstr but 97 Mcycles. Split: 219 Minstr, 44 Mcycles.
10. **Fixed arrays in a struct** (`[u32; 2048]` + `& 2047`) need no check. `Vec` tables cost +3% / +6% / +10% instr; `let t = tables.litlen[0..2048]` once before the loop gets it all back.

Did not matter: `--opt 3` (the default build gives the same numbers), `--lto thin`, `--lto full`. `--opt 1` cost +21% on text and +9% on residual. `requires` vs an `if .. return` guard vs slicing vs nothing: all equal on a simple counted loop under `wrap`, because LLVM versions the loop. `requires` traps when broken, the guard does not.
Not tried: `--pgo`.

Remaining traps (`blood profile ENTRY --static`): deposit2 17, inflate_reusing 21 (it inlines the table builders). `--prove` only covered `main`. `--static` took 97 s of wall time on the loaded machine. For assembly, `blood build --symbols` + `xcrun llvm-objdump -d`.

## Floats

20000 random inputs per row (`gen.py` writes both programs):
- `a*b+c`, `a-b*c`, `a*b+c*d` in f32 and f64: 0 differences from Rust. No `fmadd`/`fmla` in the whole kernel binary. A sum over `[f32]` stays scalar, so no reordering seen.
- Explicit fused: `x.fma(y, p)` = Rust `x.mul_add(y, p)`, 0 differences in f32 and f64. (Plain differs from fused in 5462 of 20000, so the test does tell them apart.)
- Casts f32/f64 to u8 i8 u16 i16 u32 i32 u64 i64, on random bit patterns (NaN, infinities, huge) and on small values: 0 differences from `as`. Integer to float and f64 <-> f32: 0 differences.
- sqrt floor ceil round trunc round_ties_even abs fract signum: 0 differences. `x * (std.f64.PI / 180.0)` = `to_radians`.
- min/max: 0 differences on random bits and on pairs of 0, -0, inf, 1 with NaN; only NaN with NaN returns the other NaN's sign.
- `powi` with n in -40..=40: square-and-multiply (below) matches. Blood has no `powi`.
- **std's sin cos tan exp ln pow atan2 hypot ... do NOT match Rust.** Different last bits out of 20000: sin 4479, cos 4692, tan 8190, exp 2009, ln 787, log2 58, log10 50, asin 1794, acos 3413, cbrt 2255, pow 52, atan2 5214, hypot 3257; f32 sin 3243, cos 3409, exp 3812, pow 114, atan2 935 (f32 ln and hypot: 0).
- **The system libm through `extern service` matches Rust in all of them: 0 differences**, f64 and f32, sin_cos included. Same cost as Rust (5M sin: 329 vs 325 Minstr).

Every function that reaches libm must declare `needs { Libm }`; `main` or the test provides it. Write it `shareable extern service`, or `par_map` refuses it.

### Working libm module (package.blood, mat.blood, main.blood)
```blood
Package {
    name: "lm"
    version: "0.1.0"
    entry: "lm.main"
    ffi: Ffi { symbols: ["sin"] }
}
namespace mat

/// Funciones de la libm del sistema: dan los mismos bits que `f64::sin`, etc. en Rust.
/// `shareable`: sin ello, un trabajador de `par_map` no puede llamarla.
pub shareable extern service Libm { fn sin(x: f64) -> f64 = "sin" }

pub fn sin_deg(d: f64) -> f64 needs { Libm } { Libm.sin(d * (std.f64.PI / 180.0)) }
namespace lm

pub fn main() -> u8 needs { std.sys.Stdio } fails { std.sys.IoError } {
    let ids: Vec<u64> = [i for i in 0..64]
    let total: f64 = 0.0
    provide { std.tasks.PoolTasks, mat.Libm } {
        let out = std.tasks.par_map(ids, { i => mat.sin_deg(i.to_f64()) })
        for x in out { total += x }
    }
    let line = std.bytes.Bytes.new()
    line.push_hex(total.to_bits(), 16, .Lower)
    line.push_str("\n")
    std.sys.Stdio.write_out(line)?
    0
}
test "seno" { provide { mat.Libm } { assert mat.sin_deg(90.0) == 1.0 } }
```
`powi`, same bits as Rust:
```blood
pub fn powi(x: f64, n: i32) -> f64 {
    let a = x
    let b = n
    let r: f64 = 1.0
    loop {
        if b & 1 != 0 { r = r * a }
        b = b / 2
        if b == 0 { break }
        a = a * a
    }
    if n < 0 { 1.0 / r } else { r }
}
```

## Errors met and their fixes
| Message | Fix |
|---|---|
| `duplicate_definition: @inline(never) is redundant beside @cold` | write only `@cold` |
| `` syntax_error: `region` is a keyword; use `r#region` `` | rename the variable |
| `invalid_inout_argument: a mut argument must be a place` on `a.owner.view_of_mut().fill(..)` | `let s = a.owner.slice_mut(0, a.owner.len())`, then `s.fill(..)` |
| ``dot_call: no method `.to_u64` on `bool` `` | `if b { 1 } else { 0 }`, or arithmetic: `(dist - 1) >> 63` is 1 only for 0 when dist < 2^63 |
| ``dot_call: no method `.to_i64` on `i64` `` | no identity conversions |
| `convention_mismatch: takes argument 2 by view, but this argument is move` | drop `move` |
| ``syntax_error: this `///` doc is not attached to anything`` | no blank line between the doc and its item |
| `extra_struct_field: max_output` | the `Options` field is `max_out` |
| `service_wiring: this call needs lm.Libm` when a helper does its own `provide { Libm }` | only roots provide; add `needs { Libm }` up the chain |
| ``service_wiring: an `@export` function is a native library root`` | an `@export` wrapper with `provide` inside is callable from `main` but not from helpers: not a way to avoid `needs` |
| `cannot resolve native inputs for lm.main` | an `@export` symbol was missing from `ffi.symbols` |
| `` `mat.Libm` cannot be captured by a `par_map` closure because it is not `Shareable` `` | `pub shareable extern service Libm` (this order; `extern shareable` does not parse) |
| `blood trap: integer_overflow in spike:spike.grid_run at simd.blood:106`, exit 101 | hash arithmetic without `wrap`: use `wrapping_mul/add` or `@overflow(wrap)` |

`blood map --sig std/simd.blood` did not finish in 120 s outside a project on this loaded machine; grep the std source instead.

## Not tested
Linux or x86, `--pgo`, memory use, peak RSS, multi-threaded kernels, wall time on a quiet machine, SIMD min/max against `vminnm`/`vmaxnm` (std's are `select(a < b, a, b)`, so NaN and signed zero can differ), `f32x4.fma`, constant folding of libm calls, `tanf`, `log2f`, `log10f`, `sinh` family.

## Files
`/tmp/teseo-blood/spikes/spike-speed/`: `bl/` (final Blood), `bl_v1/` (first draft), `bl_trap/` (default overflow), `bl_vec/`, `bl_vec2/` (Vec tables), `rs/` (Rust), `fl/` + `frs/` + `gen.py` (floats), `lm/`, `lm2/` (libm), `mi/` (loop checks), `bench.sh`, `dis.sh`, `samp.sh`.

## bl/flate.blood
```blood
namespace spike

priv const HUFFMAN_SLACK: u64 = 532
priv const BUF_SIZE: u64 = 131_072
priv const LITLEN_BITS: u64 = 11
priv const LITLEN_SIZE: u64 = 2048
priv const LITLEN_SUB_SIZE: u64 = 8192
priv const COMBINED_BITS: u64 = 12
priv const COMBINED_SIZE: u64 = 4096
priv const DIST_BITS: u64 = 8
priv const DIST_SIZE: u64 = 256
priv const DIST_SUB_SIZE: u64 = 4096
priv const CODE_LEN_BITS: u64 = 7
priv const CODE_LEN_SIZE: u64 = 128
priv const INVALID: u32 = 0x8000_0000
priv const SUBTABLE: u32 = 0x4000_0000
priv const EOB: u32 = 0x2000_0000
priv const LENGTH: u32 = 0x1000_0000
priv const SPECIAL: u32 = 0xF000_0000
priv const FALLBACK_ENTRY: u64 = 0x8000_0000_0000_0000
priv const LENGTH_ONLY_ENTRY: u64 = 0xC000_0000_0000_0000
priv const COMBINED_LEN_SHIFT: u64 = 38
priv const COMBINED_LIT_SHIFT: u64 = 47
/// Mayor longitud de búfer que se acepta: por debajo, `pos + n` no desborda.
priv const HUGE: u64 = 0x1000_0000_0000_0000

priv const LEN_BASE: [u16; 29] = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258]
priv const LEN_EXTRA: [u8; 29] = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0]
priv const DIST_BASE: [u16; 30] = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577]
priv const DIST_EXTRA: [u8; 30] = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13]
priv const CODE_LEN_ORDER: [u8; 19] = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]

/// Error::Invalid(texto) de la versión en Rust.
pub struct Invalid { pub what: str }

/// Lector de bits: `bitcount` y `pos` en u64 para no convertir en el bucle.
@derive(Copy)
pub struct Bits { pub pos: u64, pub bitbuf: u64, pub bitcount: u64 }

@derive(Copy, Eq)
priv enum Kind { LitLen, Dist, CodeLen }

pub struct Tables {
    pub cl: [u32; 128]
    pub litlen: [u32; 2048]
    pub litlen_sub: [u32; 8192]
    pub dist: [u32; 256]
    pub dist_sub: [u32; 4096]
    pub combined: [u64; 4096]
    pub use_combined: bool
}

pub fn Tables.new() -> Tables {
    Tables {
        cl: [0u32; 128], litlen: [INVALID; 2048], litlen_sub: [INVALID; 8192],
        dist: [INVALID; 256], dist_sub: [INVALID; 4096], combined: [FALLBACK_ENTRY; 4096], use_combined: false,
    }
}

@cold
priv fn truncated() fails { Invalid } { fail Invalid { what: "flate: entrada truncada" } }
@cold
priv fn too_far() fails { Invalid } { fail Invalid { what: "flate: distancia mayor que lo escrito" } }

@overflow(wrap)
priv fn ensure_bits(input: [u8], mut b: Bits, n: u64) fails { Invalid } {
    while b.bitcount < n {
        if b.pos >= input.len() { truncated()? }
        b.bitbuf |= input[b.pos].to_u64() << b.bitcount
        b.pos += 1
        b.bitcount += 8
    }
}

@inline @overflow(wrap)
priv fn read_bits(input: [u8], mut b: Bits, n: u64) -> u64 fails { Invalid } {
    if n == 0 { return 0 }
    ensure_bits(input, mut b, n)?
    let v = b.bitbuf & ((1u64 << n) - 1)
    b.bitbuf >>= n
    b.bitcount -= n
    v
}

@inline @overflow(wrap)
priv fn consume(mut b: Bits, n: u64) { b.bitbuf >>= n; b.bitcount -= n }

@inline @overflow(wrap)
priv fn reverse_code(code: u32, len: u32) -> u32 {
    if len == 0 { 0 } else { code.reverse_bits() >> (32 - len) }
}

@overflow(wrap)
priv fn make_entry(kind: Kind, sym: u64, len: u32) -> u32 {
    match kind {
        .LitLen => {
            if sym < 256 { return (sym.to_u32() << 8) | len }
            if sym == 256 { return EOB | len }
            if sym > 285 { return INVALID }
            let i = sym - 257
            let extra = LEN_EXTRA[i].to_u32()
            LENGTH | (LEN_BASE[i].to_u32() << 8) | (extra << 17) | (len + extra)
        }
        .Dist => {
            if sym >= 30 { return INVALID }
            let extra = DIST_EXTRA[sym].to_u32()
            (DIST_BASE[sym].to_u32() << 8) | (extra << 23) | (len + extra)
        }
        .CodeLen => if sym < 19 { (sym.to_u32() << 4) | len } else { 0 }
    }
}

@overflow(wrap)
priv fn canonical_reversed(lengths: [u8], mut out: [u32]) {
    let count = [0u32; 16]
    let max_len: u64 = 0
    for len in lengths {
        if len > 0 && len <= 15 {
            count[len.to_u64()] += 1
            if len.to_u64() > max_len { max_len = len.to_u64() }
        }
    }
    let next_code = [0u32; 16]
    let code: u32 = 0
    for bits in 1..max_len + 1 {
        code = (code + count[bits - 1]) << 1
        next_code[bits] = code
    }
    for sym in 0..std.num.min<u64>(lengths.len(), out.len()) {
        let len = lengths[sym]
        if len > 0 && len <= 15 {
            let c = next_code[len.to_u64()]
            next_code[len.to_u64()] += 1
            out[sym] = reverse_code(c, len.to_u32())
        }
    }
}

@overflow(wrap)
priv fn build_table(mut table: [u32], mut sub: [u32], kind: Kind, lengths: [u8], max_bits: u64, primary_bits: u64) fails { Invalid } {
    let sub_bits = max_bits - primary_bits
    let sub_entries = 1u64 << sub_bits
    let empty: u32 = if kind is .CodeLen { 0 } else { INVALID }
    let count = [0u32; 16]
    for len in lengths {
        if len.to_u64() > max_bits { fail Invalid { what: "flate: longitud de código fuera de rango" } }
        if len > 0 { count[len.to_u64()] += 1 }
    }
    let max_len = max_bits
    while max_len > 0 && count[max_len] == 0 { max_len -= 1 }
    if max_len == 0 {
        table.fill(empty)
        if kind is .Dist { return }
        fail Invalid { what: "flate: tabla Huffman vacía" }
    }
    let left: i32 = 1
    for bits in 1..max_len + 1 {
        left = (left << 1) - count[bits].to_i32()
        if left < 0 { fail Invalid { what: "flate: códigos Huffman sobrescritos" } }
    }
    if left > 0 && !(!(kind is .CodeLen) && max_len == 1) { fail Invalid { what: "flate: códigos Huffman incompletos" } }
    let next_code = [0u32; 16]
    let code: u32 = 0
    for bits in 1..max_len + 1 {
        code = (code + count[bits - 1]) << 1
        next_code[bits] = code
    }
    if left > 0 { table.fill(empty) }
    let has_sub = [0u64; 32]
    let sub_next: u64 = 0
    let tlen = table.len()
    for sym in 0..lengths.len() {
        let len = lengths[sym].to_u64()
        if len == 0 { continue }
        let c = next_code[len]
        next_code[len] += 1
        let rev = reverse_code(c, len.to_u32()).to_u64()
        let entry = make_entry(kind, sym, len.to_u32())
        if len <= primary_bits {
            let step = 1u64 << len
            let idx = rev
            while idx < tlen { table[idx] = entry; idx += step }
            continue
        }
        if sub.len() == 0 { fail Invalid { what: "flate: tabla Huffman demasiado larga" } }
        let prefix = rev & ((1u64 << primary_bits) - 1)
        let bit = 1u64 << (prefix & 63)
        let offset: u64 = 0
        if has_sub[prefix >> 6] & bit != 0 {
            offset = (table[prefix] >> 8).to_u64() & (sub.len() - 1)
        } else {
            if sub_next + sub_entries > sub.len() { fail Invalid { what: "flate: demasiadas subtablas Huffman" } }
            offset = sub_next
            for i in offset..offset + sub_entries { sub[i] = empty }
            table[prefix] = SUBTABLE | (offset.to_u32() << 8)
            has_sub[prefix >> 6] |= bit
            sub_next += sub_entries
        }
        let r = len - primary_bits
        let suffix = (rev >> primary_bits) & ((1u64 << r) - 1)
        for j in 0..1u64 << (sub_bits - r) { sub[offset + (suffix | (j << r))] = entry }
    }
}

pub fn Tables.build_fixed(mut t: Tables) {
    let litlens = [8u8; 288]
    for i in 144..256u64 { litlens[i] = 9 }
    for i in 256..280u64 { litlens[i] = 7 }
    build_table(mut t.litlen, mut t.litlen_sub, .LitLen, litlens, 15, LITLEN_BITS) ?? ()
    build_table(mut t.dist, mut t.dist_sub, .Dist, [5u8; 32], 15, DIST_BITS) ?? ()
    t.use_combined = false
}

@derive(Copy)
priv struct ShortDist { sym: u8, len: u8, rev: u32 }

@overflow(wrap)
priv fn build_combined(mut combined: [u64], litlens: [u8], dist_lens: [u8]) requires combined.len() == 4096 {
    combined.fill(FALLBACK_ENTRY)
    let ll_rev = [0u32; 288]
    let dl_rev = [0u32; 32]
    canonical_reversed(litlens, mut ll_rev)
    canonical_reversed(dist_lens, mut dl_rev)
    let items = [ShortDist { sym: 0, len: 0, rev: 0 }; 30]
    let ends = [0u64; 12]
    let n: u64 = 0
    for len in 1..COMBINED_BITS {
        for d in 0..std.num.min<u64>(dist_lens.len(), 30) {
            if dist_lens[d].to_u64() == len {
                items[n] = ShortDist { sym: d.to_u8(), len: len.to_u8(), rev: dl_rev[d] }
                n += 1
            }
        }
        ends[len] = n
    }
    for sym in 0..std.num.min<u64>(litlens.len(), 288) {
        let clen = litlens[sym].to_u64()
        if clen == 0 || clen > COMBINED_BITS || sym == 256 || sym > 285 { continue }
        let rev = ll_rev[sym].to_u64()
        if sym < 256 {
            let entry = clen | (1u64 << COMBINED_LEN_SHIFT) | (sym << COMBINED_LIT_SHIFT)
            let idx = rev
            while idx < 4096 { combined[idx] = entry; idx += 1u64 << clen }
            continue
        }
        let extra_l = LEN_EXTRA[sym - 257].to_u64()
        let total_l = clen + extra_l
        if total_l > COMBINED_BITS { continue }
        let base_l = LEN_BASE[sym - 257].to_u64()
        let fitting = ends[COMBINED_BITS - total_l]
        for v in 0..1u64 << extra_l {
            let length = base_l + v
            let lit_bits = rev | (v << clen)
            let only = LENGTH_ONLY_ENTRY | total_l | (length << COMBINED_LEN_SHIFT)
            let idx = lit_bits
            while idx < 4096 { combined[idx] = only; idx += 1u64 << total_l }
            let limit: u64 = if length <= 32 { length - 1 } else { 0x8000 }
            for k in 0..fitting {
                let d = items[k]
                let extra_d = DIST_EXTRA[d.sym.to_u64()].to_u64()
                let prefix = total_l + d.len.to_u64()
                let entry = (prefix + extra_d) | (prefix << 6) | (((1u64 << extra_d) - 1) << 10)
                    | (DIST_BASE[d.sym.to_u64()].to_u64() << 23) | (length << COMBINED_LEN_SHIFT) | (limit << COMBINED_LIT_SHIFT)
                let idx2 = lit_bits | (d.rev.to_u64() << total_l)
                while idx2 < 4096 { combined[idx2] = entry; idx2 += 1u64 << prefix }
            }
        }
    }
}

@overflow(wrap)
priv fn weight(lens: [u8]) -> u64 {
    let w: u64 = 0
    for len in lens { if len > 0 { w += 1u64 << (15 - len.to_u64()) } }
    w
}

@overflow(wrap)
pub fn Tables.build_dynamic(mut t: Tables, input: [u8], mut b: Bits) fails { Invalid } {
    let hlit = read_bits(input, mut b, 5)? + 257
    let hdist = read_bits(input, mut b, 5)? + 1
    let hclen = read_bits(input, mut b, 4)? + 4
    let cl_lens = [0u8; 19]
    for i in 0..hclen { cl_lens[CODE_LEN_ORDER[i].to_u64()] = read_bits(input, mut b, 3)?.to_u8() }
    let no_sub: Vec<u32> = []
    build_table(mut t.cl, mut no_sub.slice_mut(0, 0), .CodeLen, cl_lens, CODE_LEN_BITS, CODE_LEN_BITS)?
    let total = hlit + hdist
    let lens = [0u8; 320]
    let i: u64 = 0
    while i < total {
        ensure_bits(input, mut b, CODE_LEN_BITS)?
        let entry = t.cl[b.bitbuf & 127].to_u64()
        if entry & 15 == 0 { fail Invalid { what: "flate: código de longitud no válido" } }
        consume(mut b, entry & 15)
        let sym = entry >> 4
        if sym < 16 { lens[i] = sym.to_u8(); i += 1; continue }
        let fill: u8 = 0
        let repeat: u64 = 0
        if sym == 16 {
            if i == 0 { fail Invalid { what: "flate: repetición sin longitud previa" } }
            repeat = read_bits(input, mut b, 2)? + 3
            fill = lens[i - 1]
        } else if sym == 17 {
            repeat = read_bits(input, mut b, 3)? + 3
        } else if sym == 18 {
            repeat = read_bits(input, mut b, 7)? + 11
        } else { fail Invalid { what: "flate: símbolo de longitud no válido" } }
        if i + repeat > total { fail Invalid { what: "flate: longitudes de código sobrantes" } }
        for k in i..i + repeat { lens[k] = fill }
        i += repeat
    }
    build_table(mut t.litlen, mut t.litlen_sub, .LitLen, lens[..hlit], 15, LITLEN_BITS)?
    build_table(mut t.dist, mut t.dist_sub, .Dist, lens[hlit..total], 15, DIST_BITS)?
    let literal_weight = weight(lens[..std.num.min<u64>(hlit, 256)])
    let copy_end = std.num.min<u64>(hlit, 286)
    let short_end = std.num.min<u64>(hlit, 268)
    let short_weight = weight(lens[std.num.min<u64>(257, short_end)..short_end])
    let long_weight = weight(lens[std.num.min<u64>(short_end, copy_end)..copy_end])
    t.use_combined = short_weight + long_weight > literal_weight && short_weight > long_weight
    if t.use_combined { build_combined(mut t.combined, lens[..hlit], lens[hlit..total]) }
}

/// `PATTERN[d]`: índices `i mod d` para repetir un patrón de `d` bytes con una consulta.
priv const PATTERN: [[u8; 16]; 16] = [
    [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1],
    [0, 1, 2, 0, 1, 2, 0, 1, 2, 0, 1, 2, 0, 1, 2, 0],
    [0, 1, 2, 3, 0, 1, 2, 3, 0, 1, 2, 3, 0, 1, 2, 3],
    [0, 1, 2, 3, 4, 0, 1, 2, 3, 4, 0, 1, 2, 3, 4, 0],
    [0, 1, 2, 3, 4, 5, 0, 1, 2, 3, 4, 5, 0, 1, 2, 3],
    [0, 1, 2, 3, 4, 5, 6, 0, 1, 2, 3, 4, 5, 6, 0, 1],
    [0, 1, 2, 3, 4, 5, 6, 7, 0, 1, 2, 3, 4, 5, 6, 7],
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 0, 1, 2, 3, 4, 5, 6],
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0, 1, 2, 3, 4, 5],
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 0, 1, 2, 3, 4],
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 0, 1, 2, 3],
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 0, 1, 2],
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 0, 1],
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 0],
]

/// Cabeza en línea: casi todas las copias caben en 16 bytes sin solape.
@inline(always) @overflow(wrap)
priv fn copy_match(mut buf: [u8], pos: u64, dist: u64, length: u64) {
    if length <= 16 && dist >= length {
        std.simd.u8x16.store(std.simd.u8x16.load(buf, pos - dist), mut buf, pos)
        return
    }
    copy_match_slow(mut buf, pos, dist, length)
}

/// Copia de 16 en 16; quien llama deja `HUFFMAN_SLACK` bytes tras `pos`.
@inline(never) @overflow(wrap)
priv fn copy_match_slow(mut buf: [u8], pos: u64, dist: u64, length: u64) {
    let dlen = buf.len()
    if dlen < HUFFMAN_SLACK || dlen > HUGE || pos > dlen - HUFFMAN_SLACK || dist == 0 || dist > pos || length > 258 {
        copy_match_generic(mut buf, pos, dist, length)
        return
    }
    let end = pos + length
    let at = pos
    if dist >= 16 {
        while at < end {
            std.simd.u8x16.store(std.simd.u8x16.load(buf, at - dist), mut buf, at)
            at += 16
        }
    } else if dist == 1 {
        let lane = std.simd.u8x16.splat(buf[pos - 1])
        while at < end { std.simd.u8x16.store(lane, mut buf, at); at += 16 }
    } else {
        let idx = std.simd.u8x16.from_array(PATTERN[dist])
        while at < end {
            std.simd.u8x16.store(std.simd.u8x16.swizzle(std.simd.u8x16.load(buf, at - dist), idx), mut buf, at)
            at += 16
        }
    }
}

@overflow(wrap)
priv fn copy_match_generic(mut buf: [u8], pos: u64, dist: u64, length: u64) {
    for i in pos..pos + length { buf[i] = buf[i - dist] }
}

/// `span` va del origen a 32 bytes tras el destino: mide `dist + 32`, así que
/// una sola comprobación (la del corte) cubre las tres lecturas y escrituras.
@inline(always) @overflow(wrap)
priv fn copy_short(mut span: [u8], dist: u64, literals: u64) {
    if span.len() < dist + 32 { return }
    // La lectura va fuera del `if`: dentro sale un salto que falla en cada cambio
    // de literal a copia; así sale un `csel`.
    let word = std.bytes.load_u64_le(span, 0)
    let zero = 0 - ((dist - 1) >> 63)
    let first = (literals & zero) | (word & ~zero)
    let middle = std.simd.u8x16.load(span, 8)
    let last = std.bytes.load_u64_le(span, 24)
    std.bytes.store_u64_le_slice(mut span, dist, first)
    std.simd.u8x16.store(middle, mut span, dist + 8)
    std.bytes.store_u64_le_slice(mut span, dist + 24, last)
}

/// Copia de 16 en 16 con `dist >= 16`; `span` mide `dist + length + 16`.
@inline(always) @overflow(wrap)
priv fn copy_far(mut span: [u8], dist: u64, length: u64) {
    let i: u64 = 0
    while i < length {
        std.simd.u8x16.store(std.simd.u8x16.load(span, i), mut span, dist + i)
        i += 16
    }
}

/// Bucle rápido con tabla combinada. Devuelve `true` si llegó al fin de bloque.
@inline(never) @overflow(wrap)
priv fn decode_fast(input: [u8], t: Tables, mut buf: [u8], mut out: u64, mut bits: Bits) -> bool fails { Invalid } {
    if !t.use_combined { return decode_fast_legacy(input, t, mut buf, mut out, mut bits)? }
    let dlen = buf.len()
    let in_len = input.len()
    if dlen < HUFFMAN_SLACK || dlen > HUGE || in_len < 8 || in_len > HUGE { return false }
    let out_limit = dlen - HUFFMAN_SLACK
    let in_limit = in_len - 8
    let pos = bits.pos
    let bitbuf = bits.bitbuf
    let bitcount = bits.bitcount
    let at = out
    if pos > in_limit { return false }
    bitbuf |= std.bytes.load_u64_le(input, pos) << (bitcount & 63)
    pos += (63 - bitcount) >> 3
    bitcount |= 56
    let entry = t.combined[bitbuf & 4095]
    while pos <= in_limit && at <= out_limit {
        bitbuf |= std.bytes.load_u64_le(input, pos) << (bitcount & 63)
        pos += (63 - bitcount) >> 3
        bitcount |= 56
        if entry >= FALLBACK_ENTRY {
            if entry >= LENGTH_ONLY_ENTRY {
                let total_l = entry & 63
                let rest = bitbuf >> total_l
                let d = t.dist[rest & 255]
                if d & (SUBTABLE | INVALID) == 0 {
                    let length = (entry >> COMBINED_LEN_SHIFT) & 0x1FF
                    let total_d = (d & 255).to_u64()
                    let extra_d = ((d >> 23) & 15).to_u64()
                    let dist = ((d >> 8) & 0x7FFF).to_u64() + ((rest >> ((total_d - extra_d) & 63)) & ((1u64 << extra_d) - 1))
                    let used = total_l + total_d
                    bitbuf >>= used & 63
                    bitcount -= used
                    entry = t.combined[bitbuf & 4095]
                    if dist > at { too_far()? }
                    if dist >= 16 {
                        copy_far(mut buf[at - dist..at + length + 16], dist, length)
                    } else { copy_match(mut buf, at, dist, length) }
                    at += length
                    continue
                }
            }
            // Copia: si se presta `at`, vive en la pila durante todo el bucle.
            let moved = at
            bits = Bits { pos, bitbuf, bitcount }
            let eob = decode_fallback(t, mut buf, mut moved, mut bits)?
            at = moved
            bitbuf = bits.bitbuf
            bitcount = bits.bitcount
            if eob {
                bits.bitbuf = bitbuf & ((1u64 << (bitcount & 63)) - 1)
                out = at
                return true
            }
            if pos > in_limit { break }
            bitbuf |= std.bytes.load_u64_le(input, pos) << (bitcount & 63)
            pos += (63 - bitcount) >> 3
            bitcount |= 56
            entry = t.combined[bitbuf & 4095]
            continue
        }
        let total = entry & 63
        let mask = (entry >> 10) & 0x1FFF
        let length = (entry >> COMBINED_LEN_SHIFT) & 0x1FF
        let dist = ((entry >> 23) & 0x7FFF) + ((bitbuf >> ((entry >> 6) & 15)) & mask)
        let literals = entry >> COMBINED_LIT_SHIFT
        bitbuf >>= total
        bitcount -= total
        entry = t.combined[bitbuf & 4095]
        if dist > at { too_far()? }
        if dist - 1 >= literals {
            copy_short(mut buf[at - dist..at + 32], dist, literals)
        } else if dist >= 16 {
            copy_far(mut buf[at - dist..at + length + 16], dist, length)
        } else {
            copy_match(mut buf, at, dist, length)
        }
        at += length
    }
    bits = Bits { pos, bitbuf: bitbuf & ((1u64 << (bitcount & 63)) - 1), bitcount }
    out = at
    false
}

@cold @overflow(wrap)
priv fn decode_fallback(t: Tables, mut buf: [u8], mut out: u64, mut bits: Bits) -> bool fails { Invalid } {
    let w = bits.bitbuf
    let e = t.litlen[w & 2047]
    if e & SUBTABLE != 0 { e = t.litlen_sub[((e >> 8).to_u64() + ((w >> 11) & 15)) & 8191] }
    if e & INVALID != 0 { fail Invalid { what: "flate: código literal/longitud no válido" } }
    let total = (e & 255).to_u64()
    if e & LENGTH == 0 {
        consume(mut bits, total)
        if e & EOB != 0 { return true }
        buf[out] = (e >> 8).to_u8()
        out += 1
        return false
    }
    let extra = ((e >> 17) & 15).to_u64()
    let length = ((e >> 8) & 0x1FF).to_u64() + ((w >> (total - extra)) & ((1u64 << extra) - 1))
    w >>= total
    let d = t.dist[w & 255]
    if d & SUBTABLE != 0 { d = t.dist_sub[((d >> 8).to_u64() + ((w >> 8) & 127)) & 4095] }
    if d & INVALID != 0 { fail Invalid { what: "flate: código de distancia no válido" } }
    let dtotal = (d & 255).to_u64()
    let dextra = ((d >> 23) & 15).to_u64()
    let dist = ((d >> 8) & 0x7FFF).to_u64() + ((w >> (dtotal - dextra)) & ((1u64 << dextra) - 1))
    bits.bitbuf = w >> dtotal
    bits.bitcount -= total + dtotal
    if dist > out { too_far()? }
    copy_match(mut buf, out, dist, length)
    out += length
    false
}

@inline(never) @overflow(wrap)
priv fn decode_fast_legacy(input: [u8], t: Tables, mut buf: [u8], mut out: u64, mut bits: Bits) -> bool fails { Invalid } {
    let dlen = buf.len()
    let in_len = input.len()
    if dlen < HUFFMAN_SLACK || dlen > HUGE || in_len < 8 || in_len > HUGE { return false }
    let out_limit = dlen - HUFFMAN_SLACK
    let in_limit = in_len - 8
    let pos = bits.pos
    let bitbuf = bits.bitbuf
    let bitcount: u32 = bits.bitcount.to_u32()
    let at = out
    while pos <= in_limit && at <= out_limit {
        if bitcount < 15 {
            let advance = (63 - bitcount) >> 3
            bitbuf |= (std.bytes.load_u64_le(input, pos) & ((1u64 << (advance * 8)) - 1)) << bitcount
            pos += advance.to_u64()
            bitcount += advance * 8
        }
        let e = t.litlen[bitbuf & 2047]
        if e & SPECIAL == 0 {
            loop {
                let nb = e & 255
                bitbuf >>= nb
                bitcount -= nb
                let next = if bitcount >= 15 { t.litlen[bitbuf & 2047] } else { INVALID }
                buf[at] = (e >> 8).to_u8()
                at += 1
                e = next
                if e & SPECIAL != 0 { break }
            }
            if bitcount < 15 { continue }
        }
        if e & SUBTABLE != 0 { e = t.litlen_sub[((e >> 8).to_u64() + ((bitbuf >> 11) & 15)) & 8191] }
        if e & (INVALID | EOB) != 0 {
            if e & INVALID != 0 { fail Invalid { what: "flate: código literal/longitud no válido" } }
            let nb = e & 255
            bits = Bits { pos, bitbuf: bitbuf >> nb, bitcount: (bitcount - nb).to_u64() }
            out = at
            return true
        }
        let total = e & 255
        if e & LENGTH == 0 {
            bitbuf >>= total
            bitcount -= total
            buf[at] = (e >> 8).to_u8()
            at += 1
            continue
        }
        if bitcount < 48 {
            if pos > in_limit { break }
            let advance = (63 - bitcount) >> 3
            bitbuf |= (std.bytes.load_u64_le(input, pos) & ((1u64 << (advance * 8)) - 1)) << bitcount
            pos += advance.to_u64()
            bitcount += advance * 8
        }
        let extra = (e >> 17) & 15
        let length = ((e >> 8) & 0x1FF).to_u64() + ((bitbuf >> (total - extra)) & ((1u64 << extra) - 1))
        bitbuf >>= total
        bitcount -= total
        let d = t.dist[bitbuf & 255]
        if d & SUBTABLE != 0 { d = t.dist_sub[((d >> 8).to_u64() + ((bitbuf >> 8) & 127)) & 4095] }
        if d & INVALID != 0 { fail Invalid { what: "flate: código de distancia no válido" } }
        let dtotal = d & 255
        let dextra = (d >> 23) & 15
        let dist = ((d >> 8) & 0x7FFF).to_u64() + ((bitbuf >> (dtotal - dextra)) & ((1u64 << dextra) - 1))
        bitbuf >>= dtotal
        bitcount -= dtotal
        if dist > at { too_far()? }
        copy_match(mut buf, at, dist, length)
        at += length
    }
    bits = Bits { pos, bitbuf, bitcount: bitcount.to_u64() }
    out = at
    false
}

@overflow(wrap)
priv fn decode_block(input: [u8], t: Tables, mut buf: [u8], mut out: u64, mut b: Bits) -> bool fails { Invalid } {
    if buf.len() < HUFFMAN_SLACK { fail Invalid { what: "flate: búfer de salida demasiado pequeño" } }
    if input.len() >= 8 {
        if decode_fast(input, t, mut buf, mut out, mut b)? { return true }
    }
    let out_limit = buf.len() - HUFFMAN_SLACK
    while out <= out_limit {
        ensure_bits(input, mut b, 15)?
        let e = t.litlen[b.bitbuf & 2047]
        if e & SUBTABLE != 0 { e = t.litlen_sub[((e >> 8).to_u64() + ((b.bitbuf >> 11) & 15)) & 8191] }
        if e & INVALID != 0 { fail Invalid { what: "flate: código literal/longitud no válido" } }
        let total = (e & 255).to_u64()
        if e & EOB != 0 { consume(mut b, total); return true }
        if e & LENGTH == 0 {
            consume(mut b, total)
            buf[out] = (e >> 8).to_u8()
            out += 1
            continue
        }
        let extra = ((e >> 17) & 15).to_u64()
        consume(mut b, total - extra)
        let length = ((e >> 8) & 0x1FF).to_u64() + read_bits(input, mut b, extra)?
        ensure_bits(input, mut b, 15)?
        let d = t.dist[b.bitbuf & 255]
        if d & SUBTABLE != 0 { d = t.dist_sub[((d >> 8).to_u64() + ((b.bitbuf >> 8) & 127)) & 4095] }
        if d & INVALID != 0 { fail Invalid { what: "flate: código de distancia no válido" } }
        let dextra = ((d >> 23) & 15).to_u64()
        consume(mut b, (d & 255).to_u64() - dextra)
        let dist = ((d >> 8) & 0x7FFF).to_u64() + read_bits(input, mut b, dextra)?
        if dist > out { too_far()? }
        copy_match_generic(mut buf, out, dist, length)
        out += length
    }
    false
}

@derive(Copy)
priv enum State { Header, Stored(u64), Huffman, Done }

/// Descomprime sobre `buf`, que se reutiliza; devuelve la longitud.
@overflow(wrap)
pub fn inflate_reusing(input: [u8], mut buf: Vec<u8>, mut t: Tables) -> u64 fails { Invalid } {
    if input.len() < 2 { truncated()? }
    let cmf = input[0].to_u64()
    let flg = input[1].to_u64()
    if cmf & 15 != 8 { fail Invalid { what: "flate: método de compresión no válido" } }
    if cmf >> 4 > 7 { fail Invalid { what: "flate: ventana mayor de 32 KiB" } }
    if ((cmf << 8) | flg) % 31 != 0 { fail Invalid { what: "flate: cabecera zlib incorrecta" } }
    if flg & 32 != 0 { fail Invalid { what: "flate: diccionario predefinido no admitido" } }
    let data = input[2..]
    let b = Bits { pos: 0, bitbuf: 0, bitcount: 0 }
    let state: State = .Header
    let last = false
    let adler: u32 = 1
    let start: u64 = 0
    loop {
        if buf.len() < start + BUF_SIZE { buf.resize_u8(std.num.max<u64>(start + BUF_SIZE, buf.len() * 2), 0) }
        let out = start
        let finished = false
        loop {
            match state {
                .Done => { finished = true; break }
                .Header => {
                    last = read_bits(data, mut b, 1)? != 0
                    let btype = read_bits(data, mut b, 2)?
                    if btype == 0 {
                        consume(mut b, b.bitcount & 7)
                        let len = read_bits(data, mut b, 16)?
                        let nlen = read_bits(data, mut b, 16)?
                        if len ^ nlen != 0xFFFF { fail Invalid { what: "flate: LEN y NLEN no coinciden" } }
                        state = .Stored(len)
                    } else if btype == 1 { t.build_fixed(); state = .Huffman }
                    else if btype == 2 { t.build_dynamic(data, mut b)?; state = .Huffman }
                    else { fail Invalid { what: "flate: tipo de bloque 3" } }
                }
                .Stored(remaining) => {
                    if remaining == 0 { state = if last { .Done } else { .Header }; continue }
                    let space = buf.len() - out
                    if space == 0 { break }
                    let want = std.num.min<u64>(remaining, space)
                    let end = out + want
                    while b.bitcount >= 8 && out < end { buf[out] = b.bitbuf.to_u8(); consume(mut b, 8); out += 1 }
                    let need = end - out
                    if data.len() - b.pos < need { truncated()? }
                    buf.copy_from_slice(out, data, b.pos, need)
                    b.pos += need
                    out = end
                    state = .Stored(remaining - want)
                }
                .Huffman => {
                    if !decode_block(data, t, mut buf.slice_mut(0, buf.len()), mut out, mut b)? { break }
                    state = if last { .Done } else { .Header }
                }
            }
        }
        if out > start { adler = adler32(adler, buf[start..out]) }
        if finished {
            let p = b.pos - (b.bitcount >> 3)
            if p + 4 > data.len() { truncated()? }
            if std.bytes.load_u32_le(data, p).swap_bytes() != adler { fail Invalid { what: "flate: Adler-32 incorrecto" } }
            return out
        }
        start = out
    }
}
```

## bl/simd.blood
```blood
namespace spike

priv const ONES: [u8; 16] = [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]
priv const W0: [u8; 16] = [64, 63, 62, 61, 60, 59, 58, 57, 56, 55, 54, 53, 52, 51, 50, 49]
priv const W1: [u8; 16] = [48, 47, 46, 45, 44, 43, 42, 41, 40, 39, 38, 37, 36, 35, 34, 33]
priv const W2: [u8; 16] = [32, 31, 30, 29, 28, 27, 26, 25, 24, 23, 22, 21, 20, 19, 18, 17]
priv const W3: [u8; 16] = [16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1]

/// Adler-32 con UDOT: suma de bytes y suma pesada por posición en u32.
@inline(never) @overflow(wrap)
pub fn adler32(adler: u32, data: [u8]) -> u32 {
    let s1 = (adler & 0xFFFF).to_u64()
    let s2 = (adler >> 16).to_u64()
    let len = data.len()
    if len > 0x1000_0000_0000_0000 { return 0 }
    let at: u64 = 0
    let ones = std.simd.u8x16.from_array(ONES)
    let w0 = std.simd.u8x16.from_array(W0)
    let w1 = std.simd.u8x16.from_array(W1)
    let w2 = std.simd.u8x16.from_array(W2)
    let w3 = std.simd.u8x16.from_array(W3)
    while len - at >= 64 {
        // 80 bloques de 64 bytes por tanda: ningún carril de u32 desborda.
        let blocks = std.num.min<u64>((len - at) >> 6, 80)
        let end = at + (blocks << 6)
        let none = std.simd.u32x4.splat(0)
        let sum = none
        let prefix = none
        let q0 = none
        let q1 = none
        let q2 = none
        let q3 = none
        while at < end {
            let w = data[at..at + 64]
            let b0 = std.simd.u8x16.load(w, 0)
            let b1 = std.simd.u8x16.load(w, 16)
            let b2 = std.simd.u8x16.load(w, 32)
            let b3 = std.simd.u8x16.load(w, 48)
            prefix = prefix + sum
            // Cuatro acumuladores: encadenar UDOT sobre uno solo espera su latencia.
            let low = std.simd.u8x16.udot(std.simd.u8x16.udot(none, b0, ones), b1, ones)
            let high = std.simd.u8x16.udot(std.simd.u8x16.udot(none, b2, ones), b3, ones)
            sum = sum + (low + high)
            q0 = std.simd.u8x16.udot(q0, b0, w0)
            q1 = std.simd.u8x16.udot(q1, b1, w1)
            q2 = std.simd.u8x16.udot(q2, b2, w2)
            q3 = std.simd.u8x16.udot(q3, b3, w3)
            at += 64
        }
        s2 += (blocks << 6) * s1 + 64 * std.simd.u32x4.reduce_add(prefix).to_u64() + std.simd.u32x4.reduce_add(q0 + q1 + (q2 + q3)).to_u64()
        s1 += std.simd.u32x4.reduce_add(sum).to_u64()
        s1 %= 65521
        s2 %= 65521
    }
    while at < len { s1 += data[at].to_u64(); s2 += s1; at += 1 }
    (((s2 % 65521) << 16) | (s1 % 65521)).to_u32()
}

/// Prueba tres aristas contra 16 muestras; mul y add separados, como en Rust.
@inline(never) @overflow(wrap)
pub fn edge_hits16(c: [f32; 9], key: u32, sx: [f32; 16], sy: [f32; 16], mut vis: [u32; 16]) -> u32 {
    let zero = std.simd.f32x4.splat(0.0)
    let keyv = std.simd.u32x4.splat(key)
    let none = std.simd.u32x4.splat(0)
    let one = std.simd.u32x4.splat(1)
    let c0 = std.simd.f32x4.splat(c[0])
    let c1 = std.simd.f32x4.splat(c[1])
    let c2 = std.simd.f32x4.splat(c[2])
    let c3 = std.simd.f32x4.splat(c[3])
    let c4 = std.simd.f32x4.splat(c[4])
    let c5 = std.simd.f32x4.splat(c[5])
    let c6 = std.simd.f32x4.splat(c[6])
    let c7 = std.simd.f32x4.splat(c[7])
    let c8 = std.simd.f32x4.splat(c[8])
    let hits = none
    for group in 0..4u64 {
        let base = group * 4
        let x = std.simd.f32x4.load_slice(sx, base)
        let y = std.simd.f32x4.load_slice(sy, base)
        let inside = (c0 * x + c1 * y + c2 >= zero) & (c3 * x + c4 * y + c5 >= zero) & (c6 * x + c7 * y + c8 >= zero)
        let old = std.simd.u32x4.load_slice(vis, base)
        let hit = inside & (old == none)
        std.simd.u32x4.store_slice(std.simd.u32x4.select(hit, keyv, old), mut vis, base)
        hits = hits + std.simd.u32x4.select(hit, one, none)
    }
    std.simd.u32x4.reduce_add(hits)
}

@derive(Copy)
pub struct Pt { pub x: f64, pub y: f64 }

/// Celda de un punto, o `u64.MAX` fuera de la caja. La firma de Rust con dos
/// puntos se queda en dos llamadas: allí también es escalar.
@inline(always) @overflow(wrap)
pub fn grid_cell(p: Pt, x0: f64, x1: f64, y0: f64, y1: f64, inv_dx: f64, inv_dy: f64, nx: u64, ny: u64, strict: bool) -> u64 {
    let ok = p.x >= x0 && p.x <= x1 && p.y <= y1 && (if strict { p.y > y0 } else { p.y >= y0 })
    if !ok { return std.u64.MAX }
    let ix = std.num.min<u64>(((p.x - x0) * inv_dx).to_u64(), nx - 1)
    let iy = std.num.min<u64>(((p.y - y0) * inv_dy).to_u64(), ny - 1)
    iy * nx + ix
}

@inline(never) @overflow(wrap)
pub fn grid_run(pts: [Pt]) -> u64 {
    let h: u64 = 0
    for p in pts { h = h * 31 + grid_cell(p, 0.0, 100.0, 0.0, 100.0, 2.57, 2.51, 257, 251, true) }
    h
}
```

## bl/accum2.blood
```blood
namespace spike

/// `min`/`max` de una comparación: la constante (o el valor que nunca es NaN) va en `b`.
@inline(always)
pub fn fmin(a: f32, b: f32) -> f32 { if a < b { a } else { b } }
@inline(always)
pub fn fmax(a: f32, b: f32) -> f32 { if a > b { a } else { b } }

@inline(always) @overflow(wrap)
priv fn mark_row(mut words: [u64], lo: u64, hi: u64) {
    let w0 = lo >> 6
    let w1 = hi >> 6
    let first = std.u64.MAX << (lo & 63)
    let last = std.u64.MAX >> (63 - (hi & 63))
    if w0 == w1 { words[w0] |= first & last; return }
    words[w0] |= first
    for w in w0 + 1..w1 { words[w] = std.u64.MAX }
    words[w1] |= last
}

/// Lo que cambia de tramo a tramo; `Copy`, va en registros.
@derive(Copy)
pub struct Current { pub k: u32, pub linked: bool }

@inline(always) @overflow(wrap)
priv fn own_row(mut owner: [Owner], cur: Current, mut conflicts: u64) {
    for o in mut owner {
        if o.last == cur.k { continue }
        if o.last == NONE { o = Owner { first: cur.k, last: cur.k } }
        else if o.last + 1 == cur.k && cur.linked { o.last = cur.k }
        else { conflicts += 1; o = Owner { first: cur.k, last: cur.k } }
    }
}

/// Una fila: recibe ya cortadas sus celdas, sus dueños y sus palabras.
@inline(always) @overflow(wrap)
priv fn span_row(mut cells: [f32], mut owner: [Owner], mut words: [u64], cur: Current, mut conflicts: u64, x: f32, xn: f32, d: f32) {
    let max_col = (cells.len() - 2).to_f32()
    let a = fmin(fmax(if x < xn { x } else { xn }, 0.0), max_col)
    let b = fmin(fmax(if x < xn { xn } else { x }, 0.0), max_col)
    let a_floor = a.floor()
    let ai = a_floor.to_u64()
    let bi = b.ceil().to_u64()
    if bi > ai { own_row(mut owner[ai..bi], cur, mut conflicts) }
    if bi <= ai + 1 {
        let mid = 0.5 * (a + b) - a_floor
        cells[ai] += d - d * mid
        cells[ai + 1] += d * mid
        mark_row(mut words, ai, ai + 1)
        return
    }
    let s = 1.0 / (b - a)
    let af = a - a_floor
    let a0 = 0.5 * s * (1.0 - af) * (1.0 - af)
    let bf = b - bi.to_f32() + 1.0
    let am = 0.5 * s * bf * bf
    cells[ai] += d * a0
    if bi == ai + 2 {
        cells[ai + 1] += d * (1.0 - a0 - am)
    } else {
        let a1 = s * (1.5 - af)
        cells[ai + 1] += d * (a1 - a0)
        let step = d * s
        for i in ai + 2..bi - 1 { cells[i] += step }
        let a2 = a1 + (bi - ai - 3).to_f32() * s
        cells[bi - 1] += d * (1.0 - a2 - am)
    }
    cells[bi] += d * am
    mark_row(mut words, ai, bi)
}

@inline(never) @overflow(wrap)
pub fn deposit2(mut a: Accum, lines: [Line]) {
    // Cada `Vec` se corta una vez: dentro del bucle no se relee puntero ni largo.
    let stride = a.stride
    let words = a.words
    let height = a.height
    let conflicts = a.conflicts
    let cells = a.cells.slice_mut(0, stride * height)
    let owner = a.owner.slice_mut(0, stride * height)
    let touched = a.touched.slice_mut(0, words * height)
    for k in 0..lines.len() {
        let l = lines[k]
        if l.y0 == l.y1 { continue }
        let cur = Current { k: k.to_u32(), linked: k > 0 }
        let down = l.y0 < l.y1
        let dir: f32 = if down { 1.0 } else { -1.0 }
        let p = if down { l } else { Line { x0: l.x1, y0: l.y1, x1: l.x0, y1: l.y0 } }
        let x0 = p.x0.to_f64()
        let y0 = p.y0.to_f64()
        let dxdy = (p.x1.to_f64() - x0) / (p.y1.to_f64() - y0)
        let first = fmax(p.y0, 0.0).to_u64()
        let last = std.num.min<u64>(p.y1.ceil().to_u64(), height)
        for row in first..last {
            let top = row.to_f32()
            let y_in = fmax(p.y0, top)
            let y_out = fmin(top + 1.0, p.y1)
            if y_out - y_in <= 0.0 { continue }
            let base = row * stride
            span_row(mut cells[base..base + stride], mut owner[base..base + stride], mut touched[row * words..row * words + words],
                cur, mut conflicts, row_x(x0, y0, dxdy, y_in), row_x(x0, y0, dxdy, y_out), (y_out - y_in) * dir)
        }
    }
    a.conflicts = conflicts
}

@inline(never) @overflow(wrap)
pub fn sweep2(mut a: Accum, mut out: [u16]) {
    let stride = a.stride
    let cells = a.cells.slice_mut(0, stride * a.height)
    for y in 0..a.height {
        let base = y * stride
        sweep_row(mut cells[base..base + stride], mut out[base..base + stride])
    }
    let owners = a.owner.slice_mut(0, a.owner.len())
    owners.fill(Owner { first: NONE, last: NONE })
    let touched = a.touched.slice_mut(0, a.touched.len())
    touched.fill(0)
}

@inline(always)
priv fn sweep_row(mut cells: [f32], mut out: [u16]) {
    if out.len() < cells.len() { return }
    let sum: f32 = 0.0
    for i in 0..cells.len() {
        sum += cells[i]
        cells[i] = 0.0
        out[i] = snap(fmin(sum.abs(), 1.0))
    }
}
```

## bl/accum.blood
```blood
namespace spike

@derive(Copy)
pub struct Line { pub x0: f32, pub y0: f32, pub x1: f32, pub y1: f32 }

/// Primer y último tramo de una celda.
@derive(Copy)
pub struct Owner { pub first: u32, pub last: u32 }

pub struct Accum {
    pub cells: Vec<f32>
    pub touched: Vec<u64>
    pub owner: Vec<Owner>
    pub stride: u64
    pub words: u64
    pub height: u64
    pub current: u32
    pub current_linked: bool
    pub conflicts: u64
}

priv const NONE: u32 = 0xFFFF_FFFF
priv const SNAP: f32 = 1.0e-4

pub fn Accum.new(w: u64, h: u64) -> Accum {
    let stride = w + 2
    let words = (stride + 63) / 64
    Accum {
        cells: Vec.filled<f32>(stride * h, 0.0), touched: Vec.filled<u64>(words * h, 0),
        owner: Vec.filled<Owner>(stride * h, Owner { first: NONE, last: NONE }),
        stride, words, height: h, current: 0, current_linked: false, conflicts: 0,
    }
}

@inline @overflow(wrap)
priv fn Accum.mark(mut a: Accum, row: u64, lo: u64, hi: u64) {
    let base = row * a.words
    let w0 = lo >> 6
    let w1 = hi >> 6
    let first = std.u64.MAX << (lo & 63)
    let last = std.u64.MAX >> (63 - (hi & 63))
    if w0 == w1 {
        a.touched[base + w0] |= first & last
        return
    }
    a.touched[base + w0] |= first
    for w in w0 + 1..w1 { a.touched[base + w] = std.u64.MAX }
    a.touched[base + w1] |= last
}

@inline @overflow(wrap)
priv fn row_x(x0: f64, y0: f64, dxdy: f64, y: f32) -> f32 { (x0 + dxdy * (y.to_f64() - y0)).to_f32() }

@overflow(wrap)
priv fn Accum.line(mut a: Accum, l: Line) {
    if l.y0 == l.y1 { return }
    let down = l.y0 < l.y1
    let dir: f32 = if down { 1.0 } else { -1.0 }
    let x0 = if down { l.x0 } else { l.x1 }
    let y0 = if down { l.y0 } else { l.y1 }
    let x1 = if down { l.x1 } else { l.x0 }
    let y1 = if down { l.y1 } else { l.y0 }
    let dxdy = (x1.to_f64() - x0.to_f64()) / (y1.to_f64() - y0.to_f64())
    let first = y0.max(0.0).to_u64()
    let last = std.num.min<u64>(y1.ceil().to_u64(), a.height)
    for row in first..last {
        let top = row.to_f32()
        let y_in = y0.max(top)
        let y_out = (top + 1.0).min(y1)
        if y_out - y_in <= 0.0 { continue }
        a.row_span(row, row_x(x0.to_f64(), y0.to_f64(), dxdy, y_in), row_x(x0.to_f64(), y0.to_f64(), dxdy, y_out), (y_out - y_in) * dir)
    }
}

@inline @overflow(wrap)
priv fn Accum.row_span(mut acc: Accum, row: u64, x: f32, xn: f32, d: f32) {
    let max_col = (acc.stride - 2).to_f32()
    let a = (if x < xn { x } else { xn }).clamp(0.0, max_col)
    let b = (if x < xn { xn } else { x }).clamp(0.0, max_col)
    let a_floor = a.floor()
    let ai = a_floor.to_u64()
    let bi = b.ceil().to_u64()
    if bi > ai { acc.own(row, ai, bi - 1) }
    let base = row * acc.stride
    let cells = acc.cells.slice_mut(base, base + acc.stride)
    if bi <= ai + 1 {
        let mid = 0.5 * (a + b) - a_floor
        cells[ai] += d - d * mid
        cells[ai + 1] += d * mid
        acc.mark(row, ai, ai + 1)
        return
    }
    let s = 1.0 / (b - a)
    let af = a - a_floor
    let a0 = 0.5 * s * (1.0 - af) * (1.0 - af)
    let bf = b - bi.to_f32() + 1.0
    let am = 0.5 * s * bf * bf
    cells[ai] += d * a0
    if bi == ai + 2 {
        cells[ai + 1] += d * (1.0 - a0 - am)
    } else {
        let a1 = s * (1.5 - af)
        cells[ai + 1] += d * (a1 - a0)
        let step = d * s
        for i in ai + 2..bi - 1 { cells[i] += step }
        let a2 = a1 + (bi - ai - 3).to_f32() * s
        cells[bi - 1] += d * (1.0 - a2 - am)
    }
    cells[bi] += d * am
    acc.mark(row, ai, bi)
}

@inline @overflow(wrap)
priv fn Accum.own(mut a: Accum, row: u64, lo: u64, hi: u64) {
    let k = a.current
    let linked = a.current_linked
    let base = row * a.stride
    for i in base + lo..base + hi + 1 {
        let l = a.owner[i].last
        if l == k { continue }
        if l == NONE { a.owner[i] = Owner { first: k, last: k } }
        else if l + 1 == k && linked { a.owner[i].last = k }
        else { a.conflict(i, k) }
    }
}

@inline(never) @overflow(wrap)
priv fn Accum.conflict(mut a: Accum, i: u64, k: u32) {
    a.conflicts += 1
    a.owner[i] = Owner { first: k, last: k }
}

@inline(never)
pub fn Accum.deposit(mut a: Accum, lines: [Line]) {
    for k in 0..lines.len() {
        a.current = k.to_u32()
        a.current_linked = k > 0
        a.line(lines[k])
    }
}

@inline
priv fn snap(c: f32) -> u16 {
    if c >= 1.0 - SNAP { 65535 } else if c <= SNAP { 0 } else { (c * 65535.0 + 0.5).to_u16() }
}

/// Suma acumulada por fila y cobertura de 16 bits.
@inline(never) @overflow(wrap)
pub fn Accum.sweep(mut a: Accum, mut out: [u16]) {
    for y in 0..a.height {
        let base = y * a.stride
        let cells = a.cells.slice_mut(base, base + a.stride)
        let row = out[base..base + a.stride]
        let sum: f32 = 0.0
        for i in 0..cells.len() {
            sum += cells[i]
            cells[i] = 0.0
            out[base + i] = snap(sum.abs().min(1.0))
        }
    }
    let owners = a.owner.slice_mut(0, a.owner.len())
    owners.fill(Owner { first: NONE, last: NONE })
    let touched = a.touched.slice_mut(0, a.touched.len())
    touched.fill(0)
}
```

## bl/main.blood
```blood
namespace spike

@overflow(wrap)
priv fn fnv(h0: u64, b: [u8]) -> u64 {
    let h = h0
    for x in b { h = (h ^ x.to_u64()) * 0x100000001b3 }
    h
}
@overflow(wrap)
priv fn fnv_le(h0: u64, x: u64, n: u64) -> u64 {
    let h = h0
    for i in 0..n { h = (h ^ ((x >> (i * 8)) & 255)) * 0x100000001b3 }
    h
}

pub struct Rng { pub s: u64 }
pub fn Rng.next(mut r: Rng) -> u64 { r.s ^= r.s << 13; r.s ^= r.s >> 7; r.s ^= r.s << 17; r.s }
pub fn Rng.unit(mut r: Rng) -> f64 { (r.next() >> 11).to_f64() / 9007199254740992.0 }

@overflow(wrap)
priv fn edge_bench(n: u64) -> u64 {
    let h: u64 = 0xcbf29ce484222325
    let r = Rng { s: 0x9e3779b97f4a7c15 }
    let sx = [0.0f32; 16]
    let sy = [0.0f32; 16]
    for i in 0..16u64 { sx[i] = (r.unit() * 8.0).to_f32(); sy[i] = (r.unit() * 8.0).to_f32() }
    let cs: Vec<[f32; 9]> = []
    for _ in 0..256u64 {
        let c = [0.0f32; 9]
        for j in 0..9u64 { c[j] = (r.unit() * 4.0 - 1.0).to_f32() }
        cs.push(c)
    }
    let vis = [0u32; 16]
    let hits: u64 = 0
    for k in 0..n {
        if k % 8 == 0 { vis = [0u32; 16] }
        hits += edge_hits16(cs[k & 255], k.to_u32() + 1, sx, sy, mut vis).to_u64()
        h = h * 31 + vis[k & 15].to_u64()
    }
    h + hits
}

@overflow(wrap)
priv fn grid_bench(n: u64) -> u64 {
    let h: u64 = 0xcbf29ce484222325
    let r = Rng { s: 0x9e3779b97f4a7c15 }
    let pts: Vec<Pt> = []
    for _ in 0..4096u64 { let x = r.unit() * 120.0 - 10.0; pts.push(Pt { x, y: r.unit() * 120.0 - 10.0 }) }
    for i in 0..n { pts[0].x = pts[0].x.black_box(); h += grid_run(pts) }
    h
}

@overflow(wrap)
priv fn accum_bench(n: u64, v2: bool) -> u64 {
    let h: u64 = 0xcbf29ce484222325
    let r = Rng { s: 0x9e3779b97f4a7c15 }
    let px: Vec<f32> = []
    let py: Vec<f32> = []
    for _ in 0..200u64 { px.push((r.unit() * 700.0 - 30.0).to_f32()); py.push((r.unit() * 520.0 - 20.0).to_f32()) }
    let lines: Vec<Line> = []
    for i in 0..200u64 { let j = (i + 1) % 200; lines.push(Line { x0: px[i], y0: py[i], x1: px[j], y1: py[j] }) }
    let acc = Accum.new(640, 480)
    let out: Vec<u16> = Vec.filled<u16>(acc.stride * 480, 0)
    for k in 0..n {
        if v2 { deposit2(mut acc, lines) } else { acc.deposit(lines) }
        if k == 0 {
            for c in acc.cells { h = fnv_le(h, c.to_bits().to_u64(), 4) }
            for t in acc.touched { h = fnv_le(h, t, 8) }
        }
        if v2 { sweep2(mut acc, mut out.slice_mut(0, out.len())) } else { acc.sweep(mut out.slice_mut(0, out.len())) }
    }
    for o in out { h = fnv_le(h, o.to_u64(), 2) }
    h + acc.conflicts
}

priv fn inflate_bench(n: u64, data: [u8]) -> u64 fails { Invalid } {
    let buf: Vec<u8> = []
    let t = Tables.new()
    let len: u64 = 0
    for _ in 0..n { len = inflate_reusing(data, mut buf, mut t)? }
    fnv(0xcbf29ce484222325, buf[0..len])
}

priv fn fuzz(n: u64, data: [u8]) -> u64 {
    let r = Rng { s: 0x9e3779b97f4a7c15 }
    let buf: Vec<u8> = []
    let t = Tables.new()
    let h: u64 = 0xcbf29ce484222325
    let d: Vec<u8> = []
    for _ in 0..n {
        d.clear()
        for x in data { d.push(x) }
        let m = r.next() % 4
        for _ in 0..m { let i = r.next() % d.len(); d[i] = r.next().to_u8() }
        if r.next() % 4 == 0 { d.truncate(r.next() % data.len()) }
        try {
            let len = inflate_reusing(d, mut buf, mut t)?
            h = fnv(h, buf[0..len])
        } catch { Invalid { what } => { h = fnv(h, what) } }
    }
    h
}

priv fn std_inflate(n: u64, data: [u8]) -> u64 fails { std.compress.deflate.Error } {
    let out: Vec<u8> = []
    for _ in 0..n { out.clear(); std.compress.deflate.inflate_zlib_into(data, std.compress.deflate.Options { max_out: 1 << 30 }, mut out)? }
    fnv(0xcbf29ce484222325, out)
}

pub fn main() -> u8 needs { std.sys.Stdio, std.sys.Env, std.sys.Fs } fails { std.sys.IoError, Invalid, std.compress.deflate.Error, std.Malformed, std.Overflow } {
    let a = std.os.args()
    let n = std.num.parse_u64(a[1])?
    let data: Vec<u8> = if a.len() > 2 { std.sys.Fs.read(a[2])? } else { [] }
    let mode = a[0]
    let h: u64 = 0
    if mode == "inflate" { h = inflate_bench(n, data)? }
    else if mode == "fuzz" { h = fuzz(n, data) }
    else if mode == "stdinflate" { h = std_inflate(n, data)? }
    else if mode == "edge" { h = edge_bench(n) }
    else if mode == "grid" { h = grid_bench(n) }
    else if mode == "accum" { h = accum_bench(n, false) }
    else if mode == "accum2" { h = accum_bench(n, true) }
    else if mode == "adler" {
        let x: u32 = 1
        for _ in 0..n { x = adler32(x, data) }
        h = x.to_u64()
    }
    let line = std.bytes.Bytes.new()
    line.push_hex(h, 16, .Lower)
    line.push_str("\n")
    std.sys.Stdio.write_out(line)?
    0
}
```

## mi/main.blood
```blood
namespace mi

/// Sin ayuda: una comprobación por acceso y vuelta.
@inline(never) @overflow(wrap)
fn naive(mut dst: [u32], a: [u32], b: [u32], n: u64) {
    for i in 0..n { dst[i] = a[i] + b[i] }
}
/// Con contrato: una comprobación al entrar.
@inline(never) @overflow(wrap)
fn contract(mut dst: [u32], a: [u32], b: [u32], n: u64) requires n <= dst.len() && n <= a.len() && n <= b.len() {
    for i in 0..n { dst[i] = a[i] + b[i] }
}
/// Con guarda: el mismo código sin trampa.
@inline(never) @overflow(wrap)
fn guarded(mut dst: [u32], a: [u32], b: [u32], n: u64) {
    if n > dst.len() || n > a.len() || n > b.len() { return }
    for i in 0..n { dst[i] = a[i] + b[i] }
}
/// Cortando al largo común.
@inline(never) @overflow(wrap)
fn sliced(mut dst: [u32], a: [u32], b: [u32], n: u64) { sliced_row(mut dst[0..n], a[0..n], b[0..n]) }
@inline(always) @overflow(wrap)
fn sliced_row(mut dst: [u32], a: [u32], b: [u32]) { for i in 0..dst.len() { dst[i] = a[i] + b[i] } }
/// Sin `wrap`: la suma comprobada impide vectorizar.
@inline(never)
fn checked(mut dst: [u32], a: [u32], b: [u32], n: u64) requires n <= dst.len() && n <= a.len() && n <= b.len() {
    for i in 0..n { dst[i] = a[i] + b[i] }
}
/// Suma de f32: no se puede reordenar.
@inline(never)
fn fsum(a: [f32]) -> f32 { let t: f32 = 0.0; for x in a { t += x }; t }

pub fn main() -> u8 needs { std.sys.Stdio, std.sys.Env } fails { std.sys.IoError } {
    let m = std.os.args()[0]
    let a: Vec<u32> = [i.to_u32() for i in 0..4096]
    let b: Vec<u32> = [i.to_u32() * 3 for i in 0..4096]
    let d: Vec<u32> = Vec.filled<u32>(4096, 0)
    let f: Vec<f32> = [i.to_f32() * 0.1 for i in 0..4096]
    let t: f32 = 0.0
    for k in 0..20000u64 {
        a[0] = k.to_u32()
        if m == "naive" { naive(mut d.slice_mut(0, 4096), a, b, 4096) }
        if m == "contract" { contract(mut d.slice_mut(0, 4096), a, b, 4096) }
        if m == "guarded" { guarded(mut d.slice_mut(0, 4096), a, b, 4096) }
        if m == "sliced" { sliced(mut d.slice_mut(0, 4096), a, b, 4096) }
        if m == "checked" { checked(mut d.slice_mut(0, 4096), a, b, 4096) }
        if m == "fsum" { f[0] = k.to_f32(); t = fsum(f) }
    }
    std.sys.Stdio.write_out("${d[17] + d[4095]} ${t.to_bits()}\n")?
    0
}
```
