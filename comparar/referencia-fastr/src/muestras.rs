//! `referencia-fastr muestras DESDE CUANTOS`: el muestreo de una imagen, píxel a píxel, con matrices, tamaños y máscaras
//! que salen de la semilla. Por caso, la huella de los bits de color y cobertura. En la salida de error, cuántas veces
//! se ha tomado cada camino: los apunta `build.rs` en la copia de `image.rs` e `image_masked.rs`.

use crate::geom::Matrix;
use crate::scene::ImageAlpha;
use std::io::Write;
use std::sync::atomic::{AtomicU64, Ordering};

const NAMES: [&str; 6] = [
    "derecha", "derecha recortada", "máscara derecha", "máscara derecha recortada", "niveles", "puntos",
];
static TAKEN: [AtomicU64; 6] = [const { AtomicU64::new(0) }; 6];

pub(crate) fn tally(which: usize) {
    TAKEN[which].fetch_add(1, Ordering::Relaxed);
}

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        (self.next() >> 20) % n
    }
    fn unit(&mut self) -> f64 {
        (self.next() >> 11) as f64 / 9007199254740992.0
    }
}

fn plane(r: &mut Rng, len: u64) -> Vec<u8> {
    let (style, tone) = (r.below(4), r.below(256) as u8);
    (0..len)
        .map(|i| match style {
            0 => (r.next() >> 40) as u8,
            1 => ((r.next() >> 40) & 1) as u8 * 255,
            2 => tone,
            _ => (i / 7 % 2) as u8 * 255,
        })
        .collect()
}

/// Lo que mide un píxel en el lado de `n` celdas y dónde empieza la imagen: a veces justo en los bordes.
fn axis(r: &mut Rng, n: u64) -> (f64, f64) {
    let step = if r.below(3) == 0 {
        (1 + r.below(4)) as f64 / n as f64
    } else {
        1.0 / (0.3 + r.unit() * 8.0)
    };
    let from = r.below(3) as f64 + if r.below(3) == 0 { 0.0 } else { r.unit() };
    if r.below(2) == 0 { (step, -step * from) } else { (-step, 1.0 + step * from) }
}

fn case(seed: u64) -> (u64, u64) {
    let mut rng = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ 0xD1B5_4A32_D192_ED03 | 1);
    let r = &mut rng;
    for _ in 0..4 {
        r.next();
    }
    let single = r.below(3) == 0;
    let wide = if r.below(8) == 0 { 600 } else { 48 };
    let (w, h) = if single { (1, 1) } else { (1 + r.below(wide), 1 + r.below(48)) };
    let rgb = plane(r, w * h * 3);
    let mask = if single || r.below(2) == 0 {
        let large = single && r.below(4) != 0;
        let (mw, mh) = if large { (100 + r.below(900), 60 + r.below(600)) } else { (1 + r.below(60), 1 + r.below(60)) };
        Some(ImageAlpha {
            width: mw as u32,
            height: mh as u32,
            interpolate: false,
            replaces_soft_mask: false,
            data: plane(r, mw * mh).into(),
            levels: Default::default(),
        })
    } else {
        None
    };
    let kind = r.below(10);
    let ((du, e), (dv, f)) = (axis(r, w), axis(r, h));
    let mut inv = Matrix { a: du, b: 0.0, c: 0.0, d: dv, e, f };
    if kind == 6 {
        inv = Matrix { a: 0.0, b: dv, c: du, d: 0.0, e, f };
    } else if kind > 6 {
        inv.b = (r.unit() - 0.5) * dv;
        inv.c = (r.unit() - 0.5) * du;
    }
    let count = |step: f64| ((1.0 / step.abs()) as u64).min(7) as i32 + 4;
    let (across, down) = if kind == 6 { (count(dv), count(du)) } else { (count(du), count(dv)) };
    let (mut hash, mut seen) = (0xcbf2_9ce4_8422_2325u64, 0);
    let mut put = |v: u32| hash = (hash ^ u64::from(v)).wrapping_mul(0x100_0000_01b3);
    for row in 0..down {
        for col in 0..across {
            let found = match &mask {
                Some(mask) => super::super::image_masked::sample_masked(&inv, &rgb, (w as usize, h as usize), mask, col, row),
                None => super::super::image::sample_pixel(&inv, &rgb, w as usize, h as usize, col, row),
            };
            match found {
                Some(p) => {
                    seen += 1;
                    p.color.iter().for_each(|v| put(v.to_bits()));
                    put(p.coverage.to_bits());
                }
                None => put(7),
            }
        }
    }
    (hash, seen)
}

pub(crate) fn run(from: u64, count: u64) {
    let mut out = std::io::BufWriter::new(std::io::stdout());
    for seed in from..from + count {
        let (hash, seen) = case(seed);
        writeln!(out, "{seed} {seen} {hash}").unwrap();
    }
    let taken: Vec<String> = NAMES.iter().zip(&TAKEN).map(|(n, t)| format!("{n}: {}", t.load(Ordering::Relaxed))).collect();
    eprintln!("{}", taken.join(", "));
}
