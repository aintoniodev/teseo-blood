//! La misma salida que `comparar jpeg*`, sacada del decodificador en Rust.
use super::Rng;
use std::io::Write;
use teseo::error::Error;
use teseo::jpeg::Decoder;

#[path = "/tmp/teseo-blood/rust-nuevo/src/jpeg/idct.rs"]
#[allow(dead_code)]
mod idct;

/// Cada palabra entra con una biyección: un byte distinto cambia el resumen.
fn hash(mut h: u64, xs: &[u8]) -> u64 {
    let (words, rest) = xs.as_chunks::<8>();
    for w in words {
        h = (h ^ u64::from_le_bytes(*w)).wrapping_mul(1099511628211);
        h ^= h >> 29;
    }
    for &b in rest {
        h = (h ^ u64::from(b)).wrapping_mul(1099511628211);
        h ^= h >> 29;
    }
    h
}

fn case(o: &mut Vec<u8>, data: &[u8], transform: Option<bool>) -> Result<(), Error> {
    let d = Decoder::new(data)?;
    writeln!(o, "{} {} {}", d.width(), d.height(), d.components()).unwrap();
    d.decode(transform, &mut |y, row| {
        writeln!(o, "{y} {} {}", row.len(), hash(14695981039346656037, row)).unwrap();
    })?;
    o.extend(b"ok\n");
    Ok(())
}

pub fn cases(path: &str) {
    std::panic::set_hook(Box::new(|_| {}));
    let file = std::fs::read(path).unwrap();
    let mut out = std::io::stdout().lock();
    let (mut at, mut n) = (0, 0);
    while at + 5 <= file.len() {
        let len = u32::from_le_bytes(file[at..at + 4].try_into().unwrap()) as usize;
        let transform = (file[at + 4] != 0).then_some(file[at + 4] == 2);
        let data = &file[at + 5..at + 5 + len];
        let mut o = Vec::new();
        writeln!(o, "caso {n}").unwrap();
        let run = std::panic::AssertUnwindSafe(|| {
            if let Err(e) = case(&mut o, data, transform) {
                writeln!(o, "E {e}").unwrap();
            }
        });
        if std::panic::catch_unwind(run).is_err() {
            o.extend(b"PANIC\n");
        }
        out.write_all(&o).unwrap();
        out.flush().unwrap();
        at += 5 + len;
        n += 1;
    }
}

/// Bloques al azar por la IDCT: lisos, casi vacíos, densos y con valores enormes.
pub fn idct_blocks(o: &mut Vec<u8>, n: u64) {
    let mut g = Rng(88172645463325252);
    let mut h = 0;
    for i in 0..n {
        let mut block = [0i32; 64];
        let kind = g.next() % 6;
        let many: u64 = match kind {
            0 => 0,
            1 => 1,
            2 => 3,
            3 => 10,
            _ => 64,
        };
        for j in 0..many {
            let r = g.next();
            let at = if many == 64 { j } else { r % 64 };
            let size = (r >> 8) % if kind == 5 { 31 } else { 12 };
            let value = ((r >> 16) & ((1 << size) - 1)) as u32 as i32;
            block[at as usize] = if (r >> 60) & 1 != 0 { -value } else { value };
        }
        block[0] = ((g.next() >> 8) % 4096) as u32 as i32 - 2048;
        h = hash(h, &idct::transform(&block));
        if i % 1000 == 999 || i + 1 == n {
            writeln!(o, "{h}").unwrap();
        }
    }
}

/// Las 2^24 ternas de YCbCr y los bits de la tabla de la IDCT. Las dos cosas son
/// privadas en `jpeg.rs` y `idct.rs`: aquí van copiadas.
pub fn color(o: &mut Vec<u8>) {
    for y in 0..256 {
        let mut h = 0;
        let mut line = [0u8; 768];
        for cb in 0..256 {
            for cr in 0..256 {
                let y = f32::from(y as u8);
                let cb = f32::from(cb as u8) - 128.0;
                let cr = f32::from(cr as u8) - 128.0;
                line[cr_index(cr)..][..3].copy_from_slice(&[
                    (y + 1.402 * cr + 0.5) as u8,
                    (y - 0.344_136 * cb - 0.714_136 * cr + 0.5) as u8,
                    (y + 1.772 * cb + 0.5) as u8,
                ]);
            }
            h = hash(h, &line);
        }
        writeln!(o, "{h}").unwrap();
    }
    for x in 0..8 {
        for u in 0..8 {
            let scale = if u == 0 { 0.5 / std::f64::consts::SQRT_2 } else { 0.5 };
            let angle = ((2 * x + 1) * u) as f64 * std::f64::consts::PI / 16.0;
            let value = (scale * std::hint::black_box(angle).cos()) as f32;
            writeln!(o, "{}", value.to_bits()).unwrap();
        }
    }
}

fn cr_index(cr: f32) -> usize {
    (cr + 128.0) as usize * 3
}
