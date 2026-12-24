//! `referencia platform CASOS`: lo mismo que `comparar platform`, con `source`, `pool` y `diag` de Teseo.
use std::io::Write;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};
use teseo::diag::Probe;
use teseo::error::Error;
use teseo::pool::{parallel_chunks, parallel_map};
use teseo::source::Source;
use teseo::sys::Advice;

const SEED: u64 = 14695981039346656037;

fn mix(h: u64, x: u64) -> u64 {
    (h ^ x).wrapping_mul(1099511628211)
}

fn hash(data: &[u8]) -> u64 {
    data.iter().fold(SEED, |h, &b| mix(h, u64::from(b)))
}

fn value(i: usize) -> u64 {
    let i = i as u64;
    (i.wrapping_mul(i) % 97).wrapping_add(i.wrapping_mul(2654435761))
}

fn number(s: &[u8]) -> u64 {
    s.iter().fold(0u64, |n, b| n.wrapping_mul(10).wrapping_add(u64::from(b - b'0')))
}

fn advice(k: u64) -> Advice {
    match k {
        0 => Advice::Sequential,
        1 => Advice::Random,
        2 => Advice::WillNeed,
        _ => Advice::DontNeed,
    }
}

fn read_at(o: &mut Vec<u8>, s: &Source, offset: u64, len: u64) -> Result<(), Error> {
    let mut out = vec![0u8; len as usize];
    let n = s.read_at(offset as usize, &mut out)?;
    write!(o, "{n} {}", hash(&out[..n])).unwrap();
    Ok(())
}

fn open_case(o: &mut Vec<u8>, f: &[&[u8]]) -> Result<(), Error> {
    let s = Source::open(Path::new(std::ffi::OsStr::from_bytes(f[1])))?;
    match f[0] {
        b"open" => write!(o, "len {} {}", s.len(), hash(&s)).unwrap(),
        b"read" => read_at(o, &s, number(f[2]), number(f[3]))?,
        b"advise" => {
            s.advise(advice(number(f[2])), number(f[3]) as usize..number(f[4]) as usize)?;
            o.extend(b"ok");
        }
        _ => {
            s.release(number(f[2]) as usize..number(f[3]) as usize);
            write!(o, "{} {}", hash(&s), s.offset_of(&s).unwrap_or(0)).unwrap();
        }
    }
    Ok(())
}

fn owned_case(o: &mut Vec<u8>, f: &[&[u8]], data: Vec<u8>) {
    let s = Source::from(data);
    if let Err(e) = read_at(o, &s, number(f[2]), number(f[3])) {
        write!(o, "E {e}").unwrap();
    }
    o.extend(b"; ");
    match s.advise(advice(number(f[2]) % 4), number(f[4]) as usize..number(f[5]) as usize) {
        Ok(()) => o.extend(b"ok"),
        Err(e) => write!(o, "E {e}").unwrap(),
    }
    s.release(number(f[4]) as usize..number(f[5]) as usize);
    write!(o, " {}", hash(&s)).unwrap();
}

fn parallel_case(o: &mut Vec<u8>, f: &[&[u8]]) {
    match f[0] {
        b"map" => {
            let values = parallel_map(number(f[1]) as usize, value);
            let h = values.into_iter().fold(SEED, mix);
            write!(o, "{h} {h}").unwrap();
        }
        b"chunks" => {
            let (len, size) = (number(f[1]) as usize, number(f[2]) as usize);
            let parts = Mutex::new(Vec::new());
            parallel_chunks(len, size, |_, range| {
                let mut h = mix(mix(SEED, range.start as u64), range.end as u64);
                for k in range.clone() {
                    h = mix(h, value(k));
                }
                parts.lock().unwrap().push((range.start, h));
            });
            let mut parts = parts.into_inner().unwrap();
            parts.sort_unstable();
            let h = match parts.len() {
                1 => parts[0].1,
                _ => parts.iter().fold(SEED, |h, p| mix(h, p.1)),
            };
            let pure = parts.iter().fold(SEED, |h, p| mix(h, p.1));
            write!(o, "{} {pure} {h}", parts.len()).unwrap();
        }
        _ => {
            let total = AtomicU64::new(0);
            let inner = number(f[2]) as usize;
            parallel_chunks(number(f[1]) as usize, 1, |_, _| {
                parallel_chunks(inner, 1, |_, range| {
                    total.fetch_add(range.start as u64 + 1, Ordering::Relaxed);
                });
            });
            write!(o, "{}", total.into_inner()).unwrap();
        }
    }
}

#[path = "platform_std.rs"]
mod std_copy;
#[allow(dead_code, unused_imports)]
mod threads_probe {
    include!(concat!(env!("OUT_DIR"), "/threads_probe.rs"));
}
mod pauses_probe {
    include!(concat!(env!("OUT_DIR"), "/pauses_probe.rs"));
}
use threads_probe::probe;

fn unhex(s: &[u8]) -> Vec<u8> {
    let digit = |b: u8| if b >= b'a' { b - b'a' + 10 } else { b - b'0' };
    s.chunks_exact(2).map(|c| digit(c[0]) * 16 + digit(c[1])).collect()
}

fn cpus_case(o: &mut Vec<u8>, f: &[&[u8]]) {
    let files = f[3..]
        .chunks_exact(3)
        .map(|c| (std_copy::normalize(&unhex(c[0])), number(c[1]), unhex(c[2])))
        .collect();
    std_copy::FILES.with(|cell| *cell.borrow_mut() = files);
    let quota = std_copy::cgroups::quota();
    let affinity = (f[1] != b"x").then(|| number(f[1]) as usize);
    let online = if f[2] == b"-1" { -1 } else { number(f[2]) as i64 };
    write!(o, "{} {}", quota as u64, std_copy::parallelism(quota, affinity, online) as u64).unwrap();
}

fn tune_case(o: &mut Vec<u8>, f: &[&[u8]]) {
    probe::reset();
    for op in &f[1..] {
        let n: Vec<u64> = op[2..].split(|&b| b == b',').map(number).collect();
        match op[0] {
            b'l' => write!(o, "{};", probe::learn(n[0])).unwrap(),
            b'c' => {
                let (cost, measured) = probe::calibrate(n[0]);
                write!(o, "{cost},{measured};").unwrap();
            }
            b'p' => write!(o, "{};", u8::from(probe::preempt(n[0]))).unwrap(),
            b'b' => {
                let (budget, congested) = probe::budget_at(n[0]);
                write!(o, "{budget},{};", u8::from(congested)).unwrap();
            }
            b'r' => {
                probe::rouse_at(n[0]);
                o.extend(b"r;");
            }
            _ => write!(o, "{};", u8::from(probe::over(n[0], n[1], n[2], n[3] != 0))).unwrap(),
        }
    }
}

fn median_case(o: &mut Vec<u8>, f: &[&[u8]]) {
    match probe::median(f[1..].iter().map(|s| number(s)).collect()) {
        Some(n) => write!(o, "{n} {}", probe::budget_ns(n)).unwrap(),
        None => o.push(b'-'),
    }
}

fn pause_case(o: &mut Vec<u8>, f: &[&[u8]]) {
    let seed = number(f[1]);
    let mut state = pauses_probe::thread_state(seed, number(f[2]));
    for i in 0..number(f[3]) {
        let (next, random) = pauses_probe::step(state);
        state = next;
        let (kind, n) = pauses_probe::action(random);
        write!(o, "{kind}:{n} ").unwrap();
        if pauses_probe::panics(seed, i) {
            write!(o, "!{i} ").unwrap();
        }
    }
}

/// Lo que tiene que dar el estrés de Blood: las mismas regiones, con el pool de Teseo.
fn stress_case(o: &mut Vec<u8>, f: &[&[u8]]) {
    let (rounds, seed) = (number(f[2]), number(f[3]));
    let total = AtomicU64::new(0);
    let nested = AtomicU64::new(0);
    let add = |into: &AtomicU64, n: usize| {
        parallel_chunks(n, 1, |_, range| {
            into.fetch_add(range.start as u64 + 1, Ordering::Relaxed);
        });
    };
    for r in 0..rounds {
        add(&total, (1 + (r * 7 + seed) % 23) as usize);
        if r % 17 == 0 {
            parallel_chunks(8, 1, |_, _| add(&nested, 16));
        }
    }
    let pipe: u64 = (1..=rounds * 4).sum();
    write!(o, "{} {} {pipe} 0", total.into_inner(), nested.into_inner()).unwrap();
}

/// El mismo `spin` que Blood, con el pool de `sys::threads` (la copia de la puerta) y su coste fijado y congelado.
fn spin_case(o: &mut Vec<u8>, f: &[&[u8]]) {
    use threads_probe::{Latecomers, calibrate_wake, reserve, rouse_and_wait, scoped};
    let (cost, gap, rouse) = (number(f[1]), number(f[2]), number(f[3]) != 0);
    calibrate_wake();
    reserve(4);
    probe::force(cost);
    let region = || scoped(4, Latecomers::Run, &|_| {}, || {});
    let mut samples = Vec::with_capacity(60);
    let cpu = teseo::sys::process_cpu_time();
    for _ in 0..60 {
        region();
        if gap != 0 {
            std::thread::sleep(std::time::Duration::from_micros(gap));
        }
        if rouse {
            rouse_and_wait(std::time::Duration::from_millis(20));
        }
        let start = std::time::Instant::now();
        region();
        samples.push(start.elapsed().as_nanos() as u64);
    }
    let used = (teseo::sys::process_cpu_time() - cpu).as_micros() / 60;
    samples.sort_unstable();
    write!(o, "p50 {} p90 {} cpu {used}", samples[30] / 1000, samples[54] / 1000).unwrap();
}

fn bench_case(o: &mut Vec<u8>, f: &[&[u8]]) {
    let width = number(f[2]) as usize;
    let gap = std::time::Duration::from_micros(number(f[3]));
    let reps = number(f[4]) as usize;
    teseo::pool::warm_up();
    let mut samples = Vec::with_capacity(reps);
    for _ in 0..reps {
        if !gap.is_zero() {
            std::thread::sleep(gap);
        }
        let start = std::time::Instant::now();
        if f[1] == b"todos" {
            std::hint::black_box(parallel_map(width, |i| i as u8));
        } else {
            parallel_chunks(width, 1, |_, range| {
                std::hint::black_box(range);
            });
        }
        samples.push(start.elapsed().as_nanos() as u64);
    }
    samples.sort_unstable();
    let text = Probe::start().finish();
    let key = "\"despertar_medido_us\":[";
    let from = text.find(key).unwrap() + key.len();
    let measured = &text[from..from + text[from..].find(',').unwrap()];
    write!(o, "{} {} {measured}", samples[reps / 2], samples[reps * 9 / 10]).unwrap();
}

/// Los hilos y los nombres de los campos, en orden; los valores cambian de una vez a otra.
fn probe_case(o: &mut Vec<u8>) {
    let text = Probe::start().finish();
    let mut rest = text.as_str();
    while let Some(at) = rest.find('"') {
        rest = &rest[at + 1..];
        let end = rest.find('"').unwrap();
        let key = &rest[..end];
        rest = &rest[end + 1..];
        write!(o, " {key}").unwrap();
        if key == "hilos" {
            let value = &rest[1..rest.find(',').unwrap()];
            write!(o, "={value}").unwrap();
        }
    }
}

pub fn cases(path: &str) {
    let file = std::fs::read(path).unwrap();
    let mut from = 0;
    let mut case = 0;
    for i in 0..file.len() {
        if file[i] != b'\n' {
            continue;
        }
        let fields: Vec<&[u8]> = file[from..i].split(|&b| b == b'\t').collect();
        from = i + 1;
        let mut o = Vec::new();
        write!(o, "caso {case} ").unwrap();
        case += 1;
        match fields[0] {
            b"errno" => {
                let io = std::io::Error::from_raw_os_error(number(fields[1]) as i32);
                write!(o, "E {}", Error::Io(io)).unwrap();
            }
            b"open" | b"read" | b"advise" | b"release" => {
                if let Err(e) = open_case(&mut o, &fields) {
                    write!(o, "E {e}").unwrap();
                }
            }
            b"vec" => {
                let path = String::from_utf8_lossy(fields[1]).into_owned();
                let data = std::fs::read(path).unwrap_or_default();
                owned_case(&mut o, &fields, data);
            }
            b"cpus" => cpus_case(&mut o, &fields),
            b"tune" => tune_case(&mut o, &fields),
            b"median" => median_case(&mut o, &fields),
            b"pause" => pause_case(&mut o, &fields),
            b"stress" => stress_case(&mut o, &fields),
            b"bench" => bench_case(&mut o, &fields),
            b"spin" => spin_case(&mut o, &fields),
            b"probe" => probe_case(&mut o),
            _ => parallel_case(&mut o, &fields),
        }
        o.push(b'\n');
        std::io::stdout().write_all(&o).unwrap();
    }
}
