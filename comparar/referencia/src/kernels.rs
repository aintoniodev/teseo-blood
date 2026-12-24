//! La misma salida que `comparar kernels`, sacada de `teseo::sys`. La GPU es la de `sys::metal`, que es privada:
//! se llega incluyendo `sys.rs`.
use std::io::Write;
use teseo::sys::{
    F4, ROUND_LANES, cos_block, edge_hits16, fold4_u32, general_rounds, grid_cells2, mask_rounds, modular_rounds,
    sin_block, squares_only,
};

#[allow(dead_code, unused_imports)]
#[path = "/tmp/teseo-blood/rust-nuevo/src/sys.rs"]
mod whole_sys;
use whole_sys::metal::{Gpu, GpuKernel, GpuStage, OpenError};

struct Gen(u64);

impl Gen {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
    fn range(&mut self, low: i64, high: i64) -> i64 {
        low + (self.next() % (high - low) as u64) as i64
    }

    fn real(&mut self) -> f64 {
        let k = self.next();
        let small = ((k >> 8) % 2_000_001) as f64 / 1000.0 - 1000.0;
        match k % 24 {
            0 => 0.0,
            1 => -0.0,
            2 => f64::INFINITY,
            3 => -f64::INFINITY,
            4 => f64::from_bits(0x7ff0_0000_0000_0000 | (self.next() & 0x800f_ffff_ffff_ffff) | 1),
            5 => f64::from_bits(self.next() & 0x800f_ffff_ffff_ffff),
            6 => f64::from_bits(self.next()),
            7 => 1e300 * small,
            8 => 1e6 + (self.range(-3, 4)) as f64 * 1.1641532182693481e-10,
            9 => -1e6 + (self.range(-3, 4)) as f64 * 1.1641532182693481e-10,
            10 => 90.0 * self.range(-12000, 12000) as f64,
            11 => 45.0 * self.range(-24000, 24000) as f64,
            12 => small * 1000.0,
            13 => small * 1e-9,
            14 => f64::from_bits(0x7ff0_0000_0000_0000),
            15 => small * 1e5,
            _ => small,
        }
    }

    fn single(&mut self) -> f32 {
        let k = self.next();
        let small = ((k >> 8) % 20001) as i64 as f32 / 16.0 - 625.0;
        match k % 16 {
            0 => 0.0,
            1 => -0.0,
            2 => f32::INFINITY,
            3 => -f32::INFINITY,
            4 => f32::from_bits(0x7fc0_0000 | (self.next() as u32 & 0x803f_ffff)),
            5 => f32::from_bits(0x7f80_0000 | (self.next() as u32 & 0x803f_ffff) | 1),
            6 => f32::from_bits(self.next() as u32 & 0x807f_ffff),
            7 => f32::from_bits(self.next() as u32),
            8 => 1.0,
            9 => ((k >> 40) % 9) as i64 as f32 - 4.0,
            _ => small,
        }
    }
}

struct Sum {
    h: u64,
    n: u64,
}

impl Sum {
    fn new() -> Self {
        Sum { h: 0xcbf2_9ce4_8422_2325, n: 0 }
    }
    fn add(&mut self, x: u64) {
        let v = (self.h ^ x).wrapping_mul(0x0000_0100_0000_01b3);
        self.h = v ^ (v >> 31);
        self.n += 1;
    }
    fn put(&self, o: &mut Vec<u8>) {
        write!(o, " {}:{}", self.n, self.h).unwrap();
    }
    fn singles(&mut self, v: F4) {
        for x in v.to_array() {
            self.add(u64::from(x.to_bits()));
        }
    }
}

fn trig_random(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let (mut sines, mut cosines) = (Sum::new(), Sum::new());
    let mut done = 0;
    while done < count {
        let n = g.below(97) as usize;
        let x: Vec<f64> = (0..n).map(|_| g.real()).collect();
        let mut s = vec![7.0; n];
        let mut c = vec![7.0; n];
        sin_block(&x, &mut s);
        cos_block(&x, &mut c);
        for i in 0..n {
            sines.add(s[i].to_bits());
            cosines.add(c[i].to_bits());
        }
        done += n as u64 + 1;
    }
    sines.put(o);
    cosines.put(o);
    o.push(b'\n');
}

fn trig_lengths(o: &mut Vec<u8>, g: &mut Gen) {
    let odd = [f64::INFINITY, f64::NAN, 2.0e6, -1.0000001e6, f64::from_bits(0xfff0_0000_0000_0001), -f64::INFINITY];
    for n in 0..41usize {
        for bad in 0..n + 1 {
            let x: Vec<f64> = (0..n)
                .map(|i| {
                    if i == bad { odd[(n + i) % 6] } else { (g.next() % 100_000_000) as f64 / 997.0 - 50_000.0 }
                })
                .collect();
            let mut s = vec![7.0; n];
            let mut c = vec![7.0; n];
            sin_block(&x, &mut s);
            cos_block(&x, &mut c);
            for i in 0..n {
                write!(o, " {} {}", s[i].to_bits(), c[i].to_bits()).unwrap();
            }
            o.push(b'\n');
        }
    }
}

fn four(g: &mut Gen) -> [f32; 4] {
    [g.single(), g.single(), g.single(), g.single()]
}

fn lane(v: F4, n: u64) -> f32 {
    match n {
        0 => v.lane::<0>(),
        1 => v.lane::<1>(),
        2 => v.lane::<2>(),
        _ => v.lane::<3>(),
    }
}

fn with_lane(v: F4, n: u64, x: f32) -> F4 {
    match n {
        0 => v.with_lane::<0>(x),
        1 => v.with_lane::<1>(x),
        2 => v.with_lane::<2>(x),
        _ => v.with_lane::<3>(x),
    }
}

fn f4_case(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let (mut moved, mut order, mut math) = (Sum::new(), Sum::new(), Sum::new());
    for _ in 0..count {
        let a = F4::new(four(g));
        let b = F4::new(four(g));
        let c = F4::new(four(g));
        let k = g.single();
        order.singles(a.min(b));
        order.singles(a.max(b));
        math.singles(a + b);
        math.singles(a - b);
        math.singles(a * b);
        math.singles(a.mul_add(b, c));
        math.singles(a.scale(k));
        math.singles(a.abs_diff(b));
        math.singles(a.sqrt());
        let mut data = [0.0f32; 9];
        a.store(&mut data, 0);
        b.store(&mut data, 4);
        data[8] = k;
        let at = g.below(6) as usize;
        moved.singles(F4::load(&data, at));
        let to = g.below(4);
        let from = g.below(4);
        moved.singles(with_lane(F4::splat(k), to, lane(a, from)));
        let mut out = data;
        let into = g.below(6) as usize;
        c.store(&mut out, into);
        for x in out {
            moved.add(u64::from(x.to_bits()));
        }
    }
    moved.put(o);
    order.put(o);
    math.put(o);
    o.push(b'\n');
}

fn edge_case(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let mut sum = Sum::new();
    let mut marked = 0u64;
    for i in 0..count {
        let mut c = [0.0f32; 9];
        let mut x = [0.0f32; 16];
        let mut y = [0.0f32; 16];
        let mut vis = [0u32; 16];
        let tidy = i % 2 == 0;
        for v in &mut c {
            *v = if tidy { g.range(-6, 7) as f32 / 2.0 } else { g.single() };
        }
        for j in 0..16 {
            x[j] = if tidy { g.range(-6, 7) as f32 / 2.0 } else { g.single() };
            y[j] = if tidy { g.range(-6, 7) as f32 / 2.0 } else { g.single() };
            vis[j] = if g.below(5) == 0 { g.next() as u32 } else { 0 };
        }
        let key = g.next() as u32;
        let hits = edge_hits16(&c, key, &x, &y, &mut vis);
        sum.add(u64::from(hits));
        for v in vis {
            sum.add(u64::from(v));
        }
        marked += u64::from(hits);
    }
    sum.put(o);
    writeln!(o, " {marked}").unwrap();
}

fn coordinate(g: &mut Gen) -> f64 {
    if g.below(4) == 0 { g.real() } else { g.range(-20, 221) as f64 / 2.0 }
}

fn grid_case(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let mut sum = Sum::new();
    for _ in 0..count {
        let x0 = if g.below(4) == 0 { g.real() } else { g.range(-3, 3) as f64 };
        let x1 = if g.below(4) == 0 { g.real() } else { g.range(50, 101) as f64 };
        let y0 = if g.below(4) == 0 { g.real() } else { g.range(-3, 3) as f64 };
        let y1 = if g.below(4) == 0 { g.real() } else { g.range(50, 101) as f64 };
        let inv_dx = if g.below(4) == 0 { g.real() } else { g.range(0, 500) as f64 / 97.0 };
        let inv_dy = if g.below(4) == 0 { g.real() } else { g.range(0, 500) as f64 / 89.0 };
        let nx = if g.below(8) == 0 { g.next() } else { g.below(300) } as usize;
        let ny = if g.below(8) == 0 { g.next() } else { g.below(300) } as usize;
        let p = [(coordinate(g), coordinate(g)), (coordinate(g), coordinate(g))];
        let strict = g.below(2) == 0;
        let got = grid_cells2(p, x0, x1, y0, y1, inv_dx, inv_dy, nx, ny, strict);
        sum.add(got[0]);
        sum.add(got[1]);
    }
    sum.put(o);
    o.push(b'\n');
}

fn corners(g: &mut Gen) -> [u32; 4] {
    std::array::from_fn(|_| match g.below(8) {
        0 => u32::MAX,
        1 => g.next() as u32,
        2 => (65535 - g.below(3)) as u32,
        _ => (g.below(5) * 65536 + g.below(5)) as u32,
    })
}

fn fold_case(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let mut sum = Sum::new();
    for _ in 0..count {
        let (a, b, c, d) = (corners(g), corners(g), corners(g), corners(g));
        let jump = if g.below(8) == 0 { g.next() as u32 } else { g.below(6) as u32 };
        sum.add(u64::from(fold4_u32(a, b, c, d, jump)));
    }
    sum.put(o);
    o.push(b'\n');
}

fn inverse_of(m: i64) -> i32 {
    (((1i64 << 31) + m / 2) / m) as i32
}

fn lanes(g: &mut Gen, n: usize, low: i64, high: i64, wild: bool) -> Vec<i32> {
    (0..n).map(|_| if wild && g.below(3) == 0 { extreme(g) } else { g.range(low, high) as i32 }).collect()
}

fn extreme(g: &mut Gen) -> i32 {
    match g.below(6) {
        0 => i32::MIN,
        1 => i32::MAX,
        2 => -1,
        3 => 0,
        _ => g.next() as i32,
    }
}

fn both(sum: &mut Sum, x: &[i32], y: &[i32]) {
    for &v in x.iter().chain(y) {
        sum.add(u64::from(v as u32));
    }
}

fn modular_case(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let mut sum = Sum::new();
    for i in 0..count {
        let wild = i % 2 == 1;
        let rounds = g.below(12);
        let squares = g.below(3) == 0;
        let constant = g.below(3) != 0;
        let canonical = g.below(2) == 0;
        let mut table = Vec::new();
        let mut inverses = Vec::new();
        for _ in 0..rounds {
            let m = g.range(2, 4096);
            let mut entry = [
                (if constant { g.range(-(m / 2), m / 2 + 1) } else { 0 }) as i32,
                (if squares { 0 } else { g.range(0, m / 2 + 1) }) as i32,
                (if squares { 1 } else { g.range(0, 2) }) as i32,
                m as i32,
            ];
            let mut inverse = inverse_of(m);
            if wild && g.below(2) == 0 {
                let at = g.below(4) as usize;
                entry[at] = extreme(g);
                if g.below(2) == 0 {
                    inverse = if g.below(2) == 0 { i32::MIN } else { extreme(g) };
                }
            }
            table.push(entry);
            inverses.push(inverse);
        }
        let n = g.below(4) as usize * ROUND_LANES;
        let mut x = lanes(g, n, -1500, 1500, wild);
        let mut y = lanes(g, n, -1500, 1500, wild);
        modular_rounds(&table, &inverses, canonical, &mut x, &mut y);
        both(&mut sum, &x, &y);
        sum.add(u64::from(squares_only(&table)));
    }
    sum.put(o);
    o.push(b'\n');
}

fn word16(g: &mut Gen) -> u16 {
    if g.below(6) == 0 { 0xffff } else { g.next() as u16 }
}

fn mask_case(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let mut sum = Sum::new();
    for i in 0..count {
        let rounds = g.below(12);
        let mask = word16(g);
        let mut table = Vec::new();
        for _ in 0..rounds {
            let flag = if i % 4 == 3 { g.next() as u16 } else if g.below(2) == 0 { 0xffff } else { 0 };
            table.push([word16(g), word16(g), word16(g), flag, mask, g.next() as u16, 0, 0]);
        }
        let n = g.below(6) as usize * ROUND_LANES;
        let mut x = lanes(g, n, -70000, 70000, true);
        let mut y = lanes(g, n, -70000, 70000, true);
        mask_rounds(&table, &mut x, &mut y);
        both(&mut sum, &x, &y);
    }
    sum.put(o);
    o.push(b'\n');
}

fn general_case(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let mut sum = Sum::new();
    for i in 0..count {
        let wild = i % 2 == 1;
        let rounds = g.below(12);
        let mut table = Vec::new();
        for _ in 0..rounds {
            let m = g.range(2, 2048);
            let mut entry = [
                g.range(0, m) as i32,
                g.range(0, m) as i32,
                g.range(0, 2) as i32,
                g.range(0, 4) as i32,
                m as i32,
                inverse_of(m),
                if g.below(2) == 0 { 0x7ff } else { 0x00ff_ffff },
                0,
            ];
            if wild && g.below(2) == 0 {
                let at = g.below(7) as usize;
                entry[at] = extreme(g);
                if g.below(3) == 0 {
                    entry[5] = i32::MIN;
                }
            }
            table.push(entry);
        }
        let n = g.below(4) as usize * ROUND_LANES;
        let mut x = lanes(g, n, 0, 2048, wild);
        let mut y = lanes(g, n, 0, 2048, wild);
        general_rounds(&table, &mut x, &mut y);
        both(&mut sum, &x, &y);
    }
    sum.put(o);
    o.push(b'\n');
}

fn libm_case(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let mut sums: Vec<Sum> = (0..40).map(|_| Sum::new()).collect();
    for i in 0..count {
        let x = if i % 2 == 0 { g.real() } else { g.range(-4000000, 4000000) as f64 / 1048576.0 };
        let y = if i % 3 == 0 { g.real() } else { g.range(-4000000, 4000000) as f64 / 524288.0 };
        let (x, y) = (std::hint::black_box(x), std::hint::black_box(y));
        let u = x as f32;
        let v = if i % 5 == 0 { g.single() } else { y as f32 };
        // `sin` y `cos` sueltos (por puntero) y juntos, que Rust funde en `__sincos_stret`: Blood llama a los sueltos.
        let sine: fn(f64) -> f64 = std::hint::black_box(f64::sin);
        let cosine: fn(f64) -> f64 = std::hint::black_box(f64::cos);
        let (joint_s, joint_c) = x.sin_cos();
        sums[36].add(joint_s.to_bits());
        sums[37].add(joint_c.to_bits());
        let (joint_s, joint_c) = u.sin_cos();
        sums[38].add(u64::from(joint_s.to_bits()));
        sums[39].add(u64::from(joint_c.to_bits()));
        let sine_f: fn(f32) -> f32 = std::hint::black_box(f32::sin);
        let cosine_f: fn(f32) -> f32 = std::hint::black_box(f32::cos);
        let d = [
            sine(x), cosine(x), x.tan(), x.asin(), x.acos(), x.atan(), y.atan2(x), x.sinh(), x.cosh(), x.tanh(), x.exp(),
            x.exp2(), x.ln(), x.log2(), x.log10(), x.powf(y), x.cbrt(), x.hypot(y), x % y,
        ];
        let s = [
            sine_f(u), cosine_f(u), u.tan(), u.asin(), u.acos(), u.atan(), v.atan2(u), u.exp(), u.exp2(), u.ln(), u.log2(),
            u.log10(), u.powf(v), u.cbrt(), u.hypot(v), u % v,
        ];
        for k in 0..19 {
            sums[k].add(d[k].to_bits());
        }
        for k in 0..16 {
            sums[19 + k].add(u64::from(s[k].to_bits()));
        }
        let n = if i % 7 == 0 { g.next() as i32 } else { g.range(-70, 71) as i32 };
        let n = std::hint::black_box(n);
        sums[35].add(x.powi(n).to_bits());
        sums[35].add(u64::from(u.powi(n).to_bits()));
    }
    for s in &sums {
        s.put(o);
    }
    o.push(b'\n');
}

fn modular_words(table: &[[i32; 4]]) -> Vec<[u32; 4]> {
    table.iter().map(|r| r.map(|v| (v as f32).to_bits())).collect()
}

fn mask_words(table: &[[u16; 8]]) -> Vec<[u32; 4]> {
    table.iter().map(|r| std::array::from_fn(|i| u32::from(r[2 * i]) | u32::from(r[2 * i + 1]) << 16)).collect()
}

fn general_words(table: &[[i32; 8]]) -> Vec<[u32; 4]> {
    table.iter().flat_map(|r| r.as_chunks::<4>().0).map(|w| w.map(|v| v as u32)).collect()
}

fn on_gpu(stages: &[GpuStage], x: &mut [i32], y: &mut [i32]) -> &'static str {
    if std::env::var_os("TESEO_GPU").is_some_and(|v| v == "0") {
        return "sin GPU";
    }
    match Gpu::open(stages, x.len()) {
        Ok(mut device) => {
            if device.run(x, y) { "" } else { "la GPU no terminó" }
        }
        Err(OpenError::NoDevice) => "sin GPU",
        Err(OpenError::Build) => "la biblioteca Metal no compila",
    }
}

fn verdict(o: &mut Vec<u8>, why: &str, x: &[i32], y: &[i32], a: &[i32], b: &[i32]) {
    let mut cpu = Sum::new();
    both(&mut cpu, a, b);
    o.extend(b" cpu");
    cpu.put(o);
    o.extend(b" gpu");
    if why.is_empty() {
        let mut got = Sum::new();
        both(&mut got, x, y);
        got.put(o);
    } else {
        write!(o, " {why}").unwrap();
    }
    o.push(b'\n');
}

fn gpu_case(o: &mut Vec<u8>, g: &mut Gen, count: u64) {
    let n = 8 * ROUND_LANES;
    let count = count as usize;
    for shape in 0..3 {
        let squares = shape == 1;
        let mixed = shape == 2;
        let first = g.range(1100, 4096);
        let second = if mixed { g.range(64, 1100) } else { first };
        let mut table = Vec::new();
        let mut inverses = Vec::new();
        for r in 0..count {
            let m = if r % 2 == 0 { first } else { second };
            let k = g.range(-(m / 2), m / 2 + 1);
            let linear = !squares && g.below(2) == 0;
            let c = if linear { g.range(0, m / 2) } else { 0 };
            table.push([k as i32, c as i32, if linear { 0 } else { 1 }, m as i32]);
            inverses.push(inverse_of(m));
        }
        let mut x = lanes(g, n, 0, 64, false);
        let mut y = lanes(g, n, 0, 64, false);
        let (mut a, mut b) = (x.clone(), y.clone());
        modular_rounds(&table, &inverses, mixed, &mut a, &mut b);
        let stage = GpuStage {
            kernel: GpuKernel::Modular { fixed: !mixed, squares: squares_only(&table) },
            table: modular_words(&table),
            rounds: count,
        };
        let why = on_gpu(&[stage], &mut x, &mut y);
        if !mixed && count > 0 {
            let m = table[count - 1][3];
            for v in x.iter_mut().chain(&mut y).chain(&mut a).chain(&mut b) {
                *v = v.rem_euclid(m);
            }
        }
        verdict(o, why, &x, &y, &a, &b);
    }
    let mask = if g.below(2) == 0 { 0xffff } else { 0x0fff };
    let mut masked = Vec::new();
    for _ in 0..count {
        let flag = if g.below(2) == 0 { 0xffff } else { 0 };
        masked.push([g.next() as u16, g.next() as u16, g.next() as u16, flag, mask, 0, 0, 0]);
    }
    let mut x = lanes(g, n, 0, 4096, false);
    let mut y = lanes(g, n, 0, 4096, false);
    let (mut a, mut b) = (x.clone(), y.clone());
    mask_rounds(&masked, &mut a, &mut b);
    let stage = GpuStage { kernel: GpuKernel::Mask, table: mask_words(&masked), rounds: count };
    let why = on_gpu(&[stage], &mut x, &mut y);
    verdict(o, why, &x, &y, &a, &b);
    let mut general = Vec::new();
    for _ in 0..count {
        let m = g.range(64, 1500);
        general.push([
            g.range(0, m) as i32,
            g.range(0, m) as i32,
            g.range(0, 2) as i32,
            g.range(0, 3) as i32,
            m as i32,
            inverse_of(m),
            0x3ff,
            0,
        ]);
    }
    let mut x = lanes(g, n, 0, 1024, false);
    let mut y = lanes(g, n, 0, 1024, false);
    let (mut a, mut b) = (x.clone(), y.clone());
    general_rounds(&general, &mut a, &mut b);
    let settle = [g.below(900) as u32, g.below(900) as u32, g.range(64, 900) as u32, g.range(64, 900) as u32];
    for i in 0..n {
        a[i] = (a[i] - settle[0] as i32).rem_euclid(settle[2] as i32);
        b[i] = (b[i] - settle[1] as i32).rem_euclid(settle[3] as i32);
    }
    let chain = [
        GpuStage { kernel: GpuKernel::General, table: general_words(&general), rounds: count },
        GpuStage { kernel: GpuKernel::Settle, table: vec![settle], rounds: 1 },
    ];
    let why = on_gpu(&chain, &mut x, &mut y);
    verdict(o, why, &x, &y, &a, &b);
}

pub fn cases(path: &str) {
    let text = std::fs::read_to_string(path).unwrap();
    let mut out = std::io::stdout();
    for line in text.split('\n') {
        let words: Vec<&str> = line.split(' ').collect();
        if words.len() != 3 {
            continue;
        }
        let seed: u64 = words[1].parse().unwrap();
        let count: u64 = words[2].parse().unwrap();
        let mut g = Gen((seed + 1).wrapping_mul(0x9E37_79B9_7F4A_7C15));
        let mut o = Vec::new();
        writeln!(o, "caso {line}").unwrap();
        out.write_all(&o).unwrap();
        out.flush().unwrap();
        o.clear();
        match words[0] {
            "trig" => trig_random(&mut o, &mut g, count),
            "trig-len" => trig_lengths(&mut o, &mut g),
            "f4" => f4_case(&mut o, &mut g, count),
            "edge" => edge_case(&mut o, &mut g, count),
            "grid" => grid_case(&mut o, &mut g, count),
            "fold" => fold_case(&mut o, &mut g, count),
            "modular" => modular_case(&mut o, &mut g, count),
            "mask" => mask_case(&mut o, &mut g, count),
            "general" => general_case(&mut o, &mut g, count),
            "libm" => libm_case(&mut o, &mut g, count),
            "gpu" => gpu_case(&mut o, &mut g, count),
            other => panic!("clase desconocida: {other}"),
        }
        out.write_all(&o).unwrap();
    }
}
