//! La misma salida que `comparar inflate`, sacada de `teseo::flate`. Los hilos se eligen con `TESEO_THREADS`.
//!
//! Cuando un flujo falla, lo que Rust dice puede depender de los tiempos: se repite y se escriben todos los resultados
//! distintos, separados por tabuladores.
use std::fmt::Write as _;
use std::io::{Read, Write};
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};
use teseo::flate::{
    OrderedReader, inflate, inflate_chunks, inflate_chunks_bounded, inflate_chunks_windowed, inflate_ordered,
    inflate_ordered_with_ahead, inflate_parallel, inflate_parallel_limited,
};

fn digest(data: &[u8]) -> u64 {
    let mut h = 0xcbf2_9ce4_8422_2325u64;
    let (words, rest) = data.as_chunks::<8>();
    for w in words {
        h = (h ^ u64::from_le_bytes(*w)).wrapping_mul(0x0000_0100_0000_01b3);
        h ^= h >> 29;
    }
    for &b in rest {
        h = (h ^ u64::from(b)).wrapping_mul(0x0000_0100_0000_01b3);
    }
    h
}
fn whole(data: &[u8]) -> String {
    format!("{} {}", data.len(), digest(data))
}

struct Dice(u64);
impl Dice {
    fn below(&mut self, n: u64) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0 % n
    }
}

fn pick_hint(g: &mut Dice, size: u64) -> Option<usize> {
    let v = match g.below(9) {
        0 => 0,
        1 => 1,
        2 => size,
        3 => size + 1,
        4 => size.saturating_sub(1),
        5 => g.below(3_000_000),
        6 => 1 << 40,
        _ => return None,
    };
    Some(v as usize)
}
fn pick_limit(g: &mut Dice, size: u64) -> u64 {
    match g.below(9) {
        0 => 0,
        1 => 1,
        2 => g.below(size + 1),
        3 => size.saturating_sub(1),
        4 => size,
        5 => size + 1,
        6 => 65536,
        7 => g.below(2_000_000),
        _ => size / 2,
    }
}

#[derive(Clone, Copy)]
struct Ask {
    hint: Option<usize>,
    limit: u64,
    ahead: u64,
    step: u64,
    stop: u64,
}

fn threads(n: usize) {
    // Nadie más corre: los hilos de cada llamada acaban con ella.
    unsafe { std::env::set_var("TESEO_THREADS", n.to_string()) };
}

fn ordered(r: &mut OrderedReader<'_, '_>, q: &Ask, texts: bool) -> String {
    let mut all = Vec::new();
    loop {
        match r.next_slice(q.step as usize) {
            Ok([]) => return whole(&all),
            Ok(p) => {
                all.extend_from_slice(p);
                if all.len() as u64 >= q.stop {
                    return format!("{} dejado", whole(&all[..q.stop as usize]));
                }
            }
            Err(e) if texts => return format!("E {e}"),
            Err(e) => return format!("{} E {e}", whole(&all)),
        }
    }
}

fn paged(size: u64, run: impl FnOnce(&(dyn Fn(u64, &[u8]) + Sync)) -> Result<u64, teseo::error::Error>) -> String {
    let page = Mutex::new(vec![0u8; size as usize + 1]);
    let got = AtomicU64::new(0);
    let result = run(&|at, bytes| {
        let mut page = page.lock().unwrap();
        let at = at as usize;
        if at + bytes.len() <= size as usize {
            page[at..at + bytes.len()].copy_from_slice(bytes);
        }
        got.fetch_add(bytes.len() as u64, Ordering::Relaxed);
    });
    match result {
        Ok(n) => format!("{n} {} {}", got.load(Ordering::Relaxed), whole(&page.lock().unwrap())),
        Err(e) => format!("E {e}"),
    }
}

fn told(r: Result<Vec<u8>, teseo::error::Error>) -> String {
    match r {
        Ok(v) => whole(&v),
        Err(e) => format!("E {e}"),
    }
}

fn attempt(op: u8, input: &[u8], q: &Ask, size: u64) -> String {
    let limit = q.limit as usize * if op == b'L' { 1 } else { 7 };
    match op {
        b'W' | b'T' => told(inflate_parallel(input, q.hint)),
        b'L' => told(inflate_parallel_limited(input, q.hint, limit)),
        b'O' | b'P' => inflate_ordered(input, |r| ordered(r, q, false)),
        b'H' => inflate_ordered_with_ahead(input, q.ahead as usize, |r| ordered(r, q, false)),
        b'U' => inflate_ordered(input, |r| ordered(r, q, true)),
        b'C' => paged(size, |f| inflate_chunks(input, f)),
        b'B' => paged(size, |f| inflate_chunks_bounded(input, q.hint, limit, f)),
        b'A' => paged(size, |f| inflate_chunks_windowed(input, q.hint, limit, q.ahead, f)),
        _ => paged(size, |f| inflate_chunks(input, f)),
    }
}

pub fn cases(path: &str) {
    let file = std::fs::read(path).unwrap();
    let repeat: usize = std::env::var("REPETIR").ok().and_then(|t| t.parse().ok()).unwrap_or(3);
    let mut o = String::new();
    let (mut at, mut n) = (0, 0);
    while at + 8 <= file.len() {
        let word = |i: usize| u32::from_le_bytes(file[i..i + 4].try_into().unwrap());
        let (len, seed) = (word(at) as usize, u64::from(word(at + 4)));
        writeln!(o, "caso {n}").unwrap();
        one_case(&mut o, &file[at + 8..at + 8 + len], seed, repeat);
        at += 8 + len;
        n += 1;
    }
    std::io::stdout().write_all(o.as_bytes()).unwrap();
}

fn one_case(o: &mut String, input: &[u8], seed: u64, repeat: usize) {
    let mut g = Dice((seed << 1) | 1);
    let size = inflate(input, None).map_or(0, |v| v.len() as u64);
    let hint = pick_hint(&mut g, size);
    let limit = pick_limit(&mut g, size);
    let ahead = g.below(400_000);
    let step = 1 + g.below(200_000);
    let stop = if g.below(3) == 0 { 1 + g.below(size + 1) } else { u64::MAX };
    let q = Ask { hint, limit, ahead, step, stop };
    for (i, t) in [1, 2, 3, 8].into_iter().enumerate() {
        for &op in b"WLCBAOHPTUX" {
            if input.len() > 30000 && (seed + u64::from(op) * 7 + i as u64 * 3) % 4 != 0 {
                continue;
            }
            // Los trozos con su propia configuración solo existen dentro de Teseo: se comparan con la de siempre.
            threads(if op == b'X' && t == 1 { 2 } else { t });
            // Dejarlo a medias en un flujo que falla depende de cuánto mida un trozo, y los de `U` son otros.
            let stop = if op == b'U' && size == 0 { u64::MAX } else { q.stop };
            let q = Ask { stop, ..q };
            let mut seen: Vec<String> = Vec::new();
            for _ in 0..repeat {
                let text = attempt(op, input, &q, size);
                let failed = text.contains('E');
                if !seen.contains(&text) {
                    seen.push(text);
                }
                if !failed {
                    break;
                }
            }
            writeln!(o, "{} {t}\t{}", op as char, seen.join("\t")).unwrap();
        }
    }
}

/// `inflate-image ARCHIVO`: lo mismo que el de `comparar`, con `inflate_predicted` de Rust.
pub fn images(path: &str) {
    let file = std::fs::read(path).unwrap();
    let repeat: usize = std::env::var("REPETIR").ok().and_then(|t| t.parse().ok()).unwrap_or(3);
    let mut o = String::new();
    let (mut at, mut n) = (0, 0);
    while at + 24 <= file.len() {
        let word = |i: usize| u32::from_le_bytes(file[at + i * 4..at + i * 4 + 4].try_into().unwrap()) as usize;
        writeln!(o, "caso {n}").unwrap();
        let mut parms = teseo::syntax::Dict::new();
        for (i, key) in [&b"Predictor"[..], b"Colors", b"BitsPerComponent", b"Columns"].into_iter().enumerate() {
            parms.insert(key, teseo::syntax::Obj::Int(word(i + 1) as i64));
        }
        let input = &file[at + 24..at + 24 + word(0)];
        let expected = word(5) as u64;
        if let Ok(Some(p)) = crate::filters::predictor::Predictor::parse(&parms) {
            for t in [1, 2, 3, 8] {
                threads(t);
                let mut seen: Vec<String> = Vec::new();
                for _ in 0..repeat {
                    let page = Mutex::new(vec![0u8; expected as usize + 1]);
                    let got = AtomicU64::new(0);
                    let done = crate::filters::predictor::parallel::inflate_predicted(input, p, expected, &|at, bytes| {
                        page.lock().unwrap()[at as usize..at as usize + bytes.len()].copy_from_slice(bytes);
                        got.fetch_add(bytes.len() as u64, Ordering::Relaxed);
                    });
                    let text = match done {
                        Ok(enough) => format!("{enough} {} {}", got.load(Ordering::Relaxed), whole(&page.lock().unwrap())),
                        Err(e) => format!("E {e}"),
                    };
                    let failed = text.contains('E');
                    if !seen.contains(&text) {
                        seen.push(text);
                    }
                    if !failed {
                        break;
                    }
                }
                writeln!(o, "I {t}\t{}", seen.join("\t")).unwrap();
            }
        } else {
            o.push_str("sin predictor\n");
        }
        at += 24 + input.len();
        n += 1;
    }
    std::io::stdout().write_all(o.as_bytes()).unwrap();
}

/// `inflate-bench MODO HILOS VECES ARCHIVO [DESDE BYTES]`: infla el tramo del archivo y escribe la longitud y el tiempo.
pub fn bench(a: &[String]) {
    threads(a[1].parse().unwrap());
    let times: usize = a[2].parse().unwrap();
    let source = teseo::source::Source::open(std::path::Path::new(&a[3])).unwrap();
    let input: &[u8] = match a.get(4) {
        Some(from) => {
            let from: usize = from.parse().unwrap();
            &source[from..from + a[5].parse::<usize>().unwrap()]
        }
        None => &source,
    };
    let mut best = f64::MAX;
    let mut total = 0;
    for _ in 0..times {
        let t = std::time::Instant::now();
        total = match a[0].as_str() {
            "whole" => inflate_parallel(input, None).unwrap().len() as u64,
            "chunks" => inflate_chunks(input, |_, _| {}).unwrap(),
            "windowed" => inflate_chunks_windowed(input, None, 64 << 20, 32 << 20, |_, _| {}).unwrap(),
            "ordered" => inflate_ordered(input, |r| {
                let mut buf = vec![0u8; 1 << 20];
                let mut n = 0u64;
                loop {
                    let k = r.read(&mut buf).unwrap();
                    if k == 0 {
                        return n;
                    }
                    n += k as u64;
                }
            }),
            "casos" => {
                let (mut at, mut n) = (0, 0u64);
                while at + 8 <= input.len() {
                    let len = u32::from_le_bytes(input[at..at + 4].try_into().unwrap()) as usize;
                    n += inflate(&input[at + 8..at + 8 + len], None).map_or(0, |v| v.len() as u64);
                    at += 8 + len;
                }
                n
            }
            "serial" => inflate(input, None).unwrap().len() as u64,
            other => panic!("{other}"),
        };
        best = best.min(t.elapsed().as_secs_f64());
    }
    println!("{total} {:.2} ms", best * 1e3);
}
