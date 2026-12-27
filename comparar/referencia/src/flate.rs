//! La misma salida que `comparar flate`, sacada de `teseo::flate`.
use std::io::{Read, Write};
use teseo::error::Error;
use teseo::flate::{Decoder, WindowDecoder, inflate, inflate_limited, inflate_reusing};
#[cfg(target_arch = "aarch64")]
use teseo::sys::adler32;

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

fn mix(h: u64, x: u64) -> u64 {
    let v = (h ^ x).wrapping_mul(0x0000_0100_0000_01b3);
    v ^ (v >> 31)
}

struct Dice(u64);
impl Dice {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
}

fn word(o: &mut Vec<u8>, x: u64) {
    write!(o, " {x}").unwrap();
}

fn limited(o: &mut Vec<u8>, input: &[u8], hint: Option<usize>, limit: usize) -> u64 {
    o.push(b'L');
    match hint {
        Some(v) => word(o, v as u64),
        None => o.extend(b" -"),
    }
    word(o, limit as u64);
    let result = if limit == usize::MAX {
        inflate(input, hint)
    } else {
        inflate_limited(input, hint, limit)
    };
    let mut size = 0;
    match result {
        Ok(out) => {
            size = out.len() as u64;
            word(o, size);
            word(o, digest(&out));
        }
        Err(e) => write!(o, " E {e}").unwrap(),
    }
    o.push(b'\n');
    size
}

fn pick_hint(g: &mut Dice, size: u64) -> Option<usize> {
    let v = match g.below(14) {
        0 => return None,
        1 => 0,
        2 => 1,
        3 => 7,
        4 => size,
        5 => size + 1,
        6 => size.saturating_sub(1),
        7 => size + 532,
        8 => g.below(300_000),
        9 => 8_388_608 - 532,
        10 => 8_388_608 - 531,
        11 => 1 << 40,
        12 => u64::MAX,
        _ => return None,
    };
    Some(v as usize)
}

fn pick_limit(g: &mut Dice, size: u64) -> usize {
    (match g.below(16) {
        0 => 0,
        1 => 1,
        2 => 100,
        3 => 4095,
        4 => 4096,
        5 => 4097,
        6 => g.below(size + 1),
        7 => size.saturating_sub(1),
        8 => size,
        9 => 16_384,
        10 => 65_536,
        11 => 131_072,
        12 => 131_073,
        13 => g.below(600_000),
        _ => u64::MAX,
    }) as usize
}

fn step_size(g: &mut Dice, fixed: u64, most: u64) -> u64 {
    if fixed != 0 {
        return fixed;
    }
    let k = g.below(8);
    if k == 0 {
        0
    } else if k < 3 {
        g.below(16)
    } else if k < 6 {
        g.below(5000)
    } else {
        g.below(most)
    }
}

fn pick_size(g: &mut Dice, size: u64) -> u64 {
    match g.below(8) {
        0 => {
            if size < 3000 {
                1
            } else {
                997
            }
        }
        1 => {
            if size < 30_000 {
                7
            } else {
                4096
            }
        }
        2 => 4096,
        3 => 65_536,
        4 => 262_144,
        _ => 0,
    }
}

fn drain(o: &mut Vec<u8>, g: &mut Dice, fixed: u64, reader: &mut impl Read) {
    let mut space = vec![0u8; 262_144];
    let (mut total, mut hash, mut reads, mut ends) = (0u64, 0u64, 0u64, 0u64);
    while ends < 3 && reads < 100_000 {
        let want = step_size(g, fixed, 262_144) as usize;
        reads += 1;
        match reader.read(&mut space[..want]) {
            Ok(n) => {
                total += n as u64;
                hash = mix(hash, n as u64);
                hash = mix(hash, digest(&space[..n]));
                if want == 0 {
                    hash = mix(hash, 77);
                } else if n == 0 {
                    ends += 1;
                }
            }
            Err(e) => {
                if ends == 0 {
                    word(o, total);
                    word(o, hash);
                    word(o, reads);
                }
                write!(o, " E {e}").unwrap();
                ends += 1;
            }
        }
    }
    o.extend(b" |");
    word(o, total);
    word(o, hash);
    word(o, reads);
}

fn streamed(o: &mut Vec<u8>, g: &mut Dice, input: &[u8], fixed: u64) {
    o.push(b'D');
    word(o, fixed);
    match Decoder::new(input) {
        Ok(mut decoder) => drain(o, g, fixed, &mut decoder),
        Err(e) => write!(o, " E {e}").unwrap(),
    }
    o.push(b'\n');
}

fn exact(o: &mut Vec<u8>, g: &mut Dice, input: &[u8], size: u64) {
    o.push(b'X');
    let mut space = vec![0u8; 70_000];
    let (mut hash, mut done) = (0u64, 0u64);
    match Decoder::new(input) {
        Ok(mut decoder) => {
            for _ in 0..2000 {
                let want = 1 + g.below(if size < 4000 { 300 } else { 69_000 }) as usize;
                if let Err(e) = decoder.read_exact(&mut space[..want]) {
                    write!(o, " E {e}").unwrap();
                    break;
                }
                done += 1;
                hash = mix(hash, digest(&space[..want]));
            }
        }
        Err(e) => write!(o, " E {e}").unwrap(),
    }
    word(o, done);
    word(o, hash);
    o.push(b'\n');
}

fn windowed(o: &mut Vec<u8>, g: &mut Dice, input: &[u8], large: bool) {
    let mut total = input.len() as u64;
    let shape = g.below(12);
    if shape == 0 {
        total += 1 + g.below(100);
    }
    if shape == 1 {
        total = if total > 8 { total - 1 - g.below(8) } else { 0 };
    }
    let most = match g.below(4) {
        0 => {
            if input.len() < 3000 {
                1
            } else {
                4096
            }
        }
        1 => {
            if large {
                65_536
            } else {
                13
            }
        }
        2 => {
            if large {
                3_000_000
            } else {
                1000
            }
        }
        _ => u64::MAX - 1,
    };
    let fail_at = if g.below(10) == 0 {
        1 + g.below(if large { 6 } else { 3 })
    } else {
        0
    };
    let mut dice = Dice(g.next() | 1);
    let kind = g.below(2);
    let fixed = if large {
        if g.below(2) == 0 { 65_536 } else { 0 }
    } else {
        pick_size(g, input.len() as u64)
    };
    o.push(b'W');
    word(o, total);
    word(o, most);
    word(o, fail_at);
    word(o, fixed);
    let mut calls = 0u64;
    {
        let fetch = |at: usize, out: &mut [u8]| -> Result<usize, Error> {
            calls += 1;
            if calls == fail_at {
                if kind == 0 {
                    return Err(Error::Io(std::io::Error::other("disco roto")));
                }
                return Err(Error::Invalid("lectura fuera del archivo".into()));
            }
            if at >= input.len() {
                return Ok(0);
            }
            let n = out.len().min(input.len() - at);
            let n = n.min((1 + dice.below(most)) as usize);
            out[..n].copy_from_slice(&input[at..at + n]);
            Ok(n)
        };
        match WindowDecoder::new(total as usize, fetch) {
            Ok(mut decoder) => drain(o, g, fixed, &mut decoder),
            Err(e) => write!(o, " E {e}").unwrap(),
        }
    }
    word(o, calls);
    o.push(b'\n');
}

fn one_case(o: &mut Vec<u8>, input: &[u8], seed: u64, reused: &mut Vec<u8>) {
    let mut g = Dice((seed + 1).wrapping_mul(0x9E37_79B9_7F4A_7C15));
    let large = input.len() > 1_000_000;
    let size = limited(o, input, None, usize::MAX);
    for _ in 0..(if large { 2 } else { 4 }) {
        let hint = pick_hint(&mut g, size);
        let limit = pick_limit(&mut g, size);
        limited(o, input, hint, limit);
    }
    o.push(b'R');
    match inflate_reusing(input, reused) {
        Ok(n) => {
            word(o, n as u64);
            word(o, digest(&reused[..n]));
        }
        Err(e) => write!(o, " E {e}").unwrap(),
    }
    word(o, reused.len() as u64);
    o.push(b'\n');
    let fixed = if large { 65_536 } else { pick_size(&mut g, size) };
    streamed(o, &mut g, input, fixed);
    streamed(o, &mut g, input, 0);
    exact(o, &mut g, input, size);
    windowed(o, &mut g, input, large);
    windowed(o, &mut g, input, large);
    let start = g.next() as u32;
    let from = g.below(input.len() as u64 + 1) as usize;
    let to = from + g.below((input.len() - from) as u64 + 1) as usize;
    o.push(b'A');
    word(o, u64::from(adler32(start, &input[from..to])));
    word(o, u64::from(adler32(1, input)));
    word(o, u64::from(adler32(start, &input[from..to])));
    o.push(b'\n');
}

pub fn run(o: &mut Vec<u8>, file: &[u8]) {
    let mut reused = Vec::new();
    let mut at = 0;
    let mut i = 0;
    while at + 8 <= file.len() {
        let len = u32::from_le_bytes(file[at..at + 4].try_into().unwrap()) as usize;
        let seed = u32::from_le_bytes(file[at + 4..at + 8].try_into().unwrap());
        writeln!(o, "caso {i}").unwrap();
        let mut out = std::io::stdout().lock();
        out.write_all(o).unwrap();
        out.flush().unwrap();
        o.clear();
        one_case(o, &file[at + 8..at + 8 + len], u64::from(seed), &mut reused);
        at += 8 + len;
        i += 1;
    }
}

/// `sys::adler32` solo existe con NEON. Es una función exacta: aquí, por su definición.
#[cfg(not(target_arch = "aarch64"))]
fn adler32(adler: u32, data: &[u8]) -> u32 {
    let (mut a, mut b) = ((adler & 0xffff) % 65521, (adler >> 16) % 65521);
    for &x in data {
        a = (a + u32::from(x)) % 65521;
        b = (b + a) % 65521;
    }
    (b << 16) | a
}
