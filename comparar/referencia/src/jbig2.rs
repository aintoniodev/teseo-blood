//! La misma salida que `comparar jbig2*`, sacada del decodificador en Rust.
use std::io::Write;
use teseo::error::Error;

// `huffman.rs` nombra `super::bad`; sus tablas no son públicas en Teseo.
fn bad(what: &str) -> Error {
    Error::Invalid(format!("JBIG2Decode: {what}"))
}

#[path = "/tmp/teseo-blood/rust-nuevo/src/jbig2/huffman.rs"]
#[allow(dead_code)]
mod huffman;

/// Cada palabra entra con una biyección: un byte distinto cambia el resumen.
fn hash(xs: &[u8]) -> u64 {
    let mut h = 14695981039346656037u64;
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

fn word(file: &[u8], at: usize) -> usize {
    u32::from_le_bytes(file[at..at + 4].try_into().unwrap()) as usize
}

fn run(n: usize, f: impl FnOnce(&mut Vec<u8>)) {
    let mut out = std::io::stdout().lock();
    writeln!(out, "caso {n}").unwrap();
    out.flush().unwrap();
    let mut o = Vec::new();
    if std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| f(&mut o))).is_err() {
        o.extend(b"PANIC\n");
    }
    out.write_all(&o).unwrap();
    out.flush().unwrap();
}

pub fn cases(path: &str) {
    std::panic::set_hook(Box::new(|_| {}));
    let file = std::fs::read(path).unwrap();
    let (mut at, mut n) = (0, 0);
    while at + 16 <= file.len() {
        let (len, shared) = (word(&file, at), word(&file, at + 4));
        let limit = u64::from_le_bytes(file[at + 8..at + 16].try_into().unwrap()) as usize;
        let from = at + 16;
        let (data, globals) = (&file[from..from + len], &file[from + len..from + len + shared]);
        run(n, |o| match teseo::jbig2::decode(data, globals, limit) {
            Ok(out) => writeln!(o, "ok {} {}", out.len(), hash(&out)).unwrap(),
            Err(e) => writeln!(o, "E {e}").unwrap(),
        });
        at = from + len + shared;
        n += 1;
    }
}

fn values(o: &mut Vec<u8>, custom: bool, number: usize, table: &[u8], stream: &[u8]) -> Result<(), Error> {
    let t = if custom {
        huffman::Table::parse(table)?
    } else {
        huffman::Table::standard(number as u8)?
    };
    writeln!(o, "peso {}", t.weight()).unwrap();
    let mut bits = huffman::Bits::new(stream);
    for _ in 0..300 {
        match t.decode(&mut bits)? {
            Some(v) => write!(o, "{v} ").unwrap(),
            None => o.extend(b"- "),
        }
    }
    o.push(b'\n');
    Ok(())
}

pub fn tables(path: &str) {
    std::panic::set_hook(Box::new(|_| {}));
    let file = std::fs::read(path).unwrap();
    let (mut at, mut n) = (0, 0);
    while at + 9 <= file.len() {
        let custom = file[at] != 0;
        let (first, second) = (word(&file, at + 1), word(&file, at + 5));
        let len = if custom { first } else { 0 };
        let from = at + 9;
        let (table, stream) = (&file[from..from + len], &file[from + len..from + len + second]);
        run(n, |o| {
            if let Err(e) = values(o, custom, first, table, stream) {
                writeln!(o, "E {e}").unwrap();
            }
        });
        at = from + len + second;
        n += 1;
    }
}
