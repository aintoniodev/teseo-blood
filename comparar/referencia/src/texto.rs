//! El modo `texto`: lo mismo que `comparar/texto.blood`, con `teseo::text`.
use std::fmt::Write as _;
use std::io::Write as _;
use teseo::document::Document;
use teseo::geom::Rect;
use teseo::pages::{PageInfo, PageTree};
use teseo::text::unicode::{expand, fold, glyph_name_text, ligature};
use teseo::text::{PageText, TextChar, page_text, search};

const SEED: u64 = 0xcbf29ce484222325;

fn mix(h: &mut u64, v: u64) {
    *h = (*h ^ v).wrapping_mul(0x100000001b3);
}

fn rect(h: &mut u64, r: &Rect) {
    for x in [r.x0(), r.y0(), r.x1(), r.y1()] {
        mix(h, x.to_bits());
    }
}

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
}

fn unhex(text: &str) -> Vec<u8> {
    (0..text.len() / 2)
        .map(|i| u8::from_str_radix(&text[2 * i..2 * i + 2], 16).unwrap())
        .collect()
}

fn query_list(path: &str) -> Vec<String> {
    std::fs::read_to_string(path)
        .unwrap()
        .lines()
        .map(|l| String::from_utf8(unhex(l)).unwrap())
        .collect()
}

fn run_query(o: &mut String, text: &PageText, query: &str) {
    let found = search(text, query);
    let mut h = SEED;
    for m in &found {
        mix(&mut h, m.start as u64);
        mix(&mut h, m.end as u64);
        mix(&mut h, m.rects.len() as u64);
        for r in &m.rects {
            rect(&mut h, r);
        }
    }
    writeln!(o, " Q {} {h}", found.len()).unwrap();
}

const PLAIN: [char; 7] = ['a', 'e', 'i', 'o', 'u', 'n', 'c'];
const MARKED: [char; 7] = ['á', 'é', 'í', 'ó', 'ú', 'ñ', 'ç'];

/// Una consulta sacada del texto, deformada según `kind`.
fn derived(chars: &[TextChar], start: usize, len: usize, kind: u64) -> String {
    let piece: Vec<char> = chars[start..(start + len).min(chars.len())].iter().map(|c| c.ch).collect();
    let mut q = String::new();
    match kind {
        1 => {
            for c in piece {
                let u = c as u32;
                let up = c.is_ascii_lowercase() || (0xe0..=0xfe).contains(&u) && u != 0xf7;
                q.push(if up { char::from_u32(u - 32).unwrap() } else { c });
            }
        }
        2 => {
            for c in piece {
                let u = c as u32;
                let down = c.is_ascii_uppercase() || (0xc0..=0xde).contains(&u) && u != 0xd7;
                q.push(if down { char::from_u32(u + 32).unwrap() } else { c });
            }
        }
        3 => {
            for c in piece {
                q.push(PLAIN.iter().position(|&p| p == c).map_or(c, |i| MARKED[i]));
            }
        }
        4 => {
            for c in piece {
                q.push(MARKED.iter().position(|&p| p == c).map_or(c, |i| PLAIN[i]));
            }
        }
        5 => {
            let mut i = 0;
            while i < piece.len() {
                let pair = (piece[i], piece.get(i + 1).copied());
                let joined = match pair {
                    ('f', Some('i')) => Some('\u{fb01}'),
                    ('f', Some('l')) => Some('\u{fb02}'),
                    ('f', Some('f')) => Some('\u{fb00}'),
                    _ => None,
                };
                match joined {
                    Some(c) => {
                        q.push(c);
                        i += 2;
                    }
                    None => {
                        q.push(piece[i]);
                        i += 1;
                    }
                }
            }
        }
        6 => {
            q.push_str("  ");
            for c in piece {
                if c == ' ' || c == '\n' {
                    q.push_str(" \n\t\u{a0}");
                } else {
                    q.push(c);
                }
            }
            q.push_str(" \n");
        }
        7 => {
            let mut i = 0;
            while i < piece.len() {
                if piece[i] == '-' && piece.get(i + 1) == Some(&'\n') {
                    i += 2;
                    continue;
                }
                q.push(piece[i]);
                if i == piece.len() / 2 {
                    q.push('\u{ad}');
                }
                i += 1;
            }
        }
        _ => q.extend(piece),
    }
    q
}

fn queries(o: &mut String, text: &PageText, fixed: &[String], seed: u64) {
    for q in fixed {
        run_query(o, text, q);
    }
    if text.chars.is_empty() {
        return;
    }
    let mut g = Rng(seed.wrapping_mul(0x9E3779B97F4A7C15) | 1);
    for k in 0..16u64 {
        let start = (g.next() % text.chars.len() as u64) as usize;
        let len = 1 + (g.next() % 14) as usize;
        let q = derived(&text.chars, start, len, k % 8);
        run_query(o, text, &q);
    }
    // Las palabras partidas por un guion al final de línea, unidas.
    let mut joined = 0;
    for i in 0..text.chars.len().saturating_sub(2) {
        if text.chars[i].ch == '-' && text.chars[i + 1].ch == '\n' && joined < 4 {
            let start = i.saturating_sub(4);
            let q = derived(&text.chars, start, i - start + 6, 7);
            run_query(o, text, &q);
            joined += 1;
        }
    }
}

fn page(o: &mut String, doc: &Document, info: &PageInfo, fixed: &[String], seed: u64, mode: u64) {
    let text = match page_text(doc, info) {
        Ok(text) => text,
        Err(e) => {
            writeln!(o, " E {e}").unwrap();
            return;
        }
    };
    writeln!(o, " T {} {} {}", text.width.to_bits(), text.height.to_bits(), text.chars.len()).unwrap();
    let mut h = SEED;
    for (i, c) in text.chars.iter().enumerate() {
        if mode == 1 {
            write!(o, " c {}", c.ch as u32).unwrap();
            for x in [c.rect.x0(), c.rect.y0(), c.rect.x1(), c.rect.y1()] {
                write!(o, " {}", x.to_bits()).unwrap();
            }
            writeln!(o, " {}", c.synthetic as u8).unwrap();
        }
        mix(&mut h, c.ch as u64);
        rect(&mut h, &c.rect);
        mix(&mut h, c.synthetic as u64);
        if i % 64 == 63 || i + 1 == text.chars.len() {
            writeln!(o, " h {h}").unwrap();
        }
    }
    if mode != 2 {
        queries(o, &text, fixed, seed);
    }
}

fn flush(o: &mut String) {
    let mut out = std::io::stdout();
    out.write_all(o.as_bytes()).unwrap();
    out.flush().unwrap();
    o.clear();
}

fn document(o: &mut String, path: &str, most: u64, fixed: &[String], seed: u64, mode: u64) {
    let doc = match Document::open(std::path::Path::new(path)) {
        Ok(doc) => doc,
        Err(e) => {
            writeln!(o, "E {e}").unwrap();
            return;
        }
    };
    let tree = match PageTree::open(&doc) {
        Ok(tree) => tree,
        Err(e) => {
            writeln!(o, "E {e}").unwrap();
            return;
        }
    };
    let count = u64::from(tree.len());
    writeln!(o, "P {count}").unwrap();
    for i in 0..count.min(most) {
        let number = if count <= most { i + 1 } else { 1 + i * (count - 1) / (most - 1).max(1) };
        writeln!(o, "p {number}").unwrap();
        flush(o);
        match tree.page(&doc, number as u32) {
            Ok(info) => page(o, &doc, &info, fixed, seed.wrapping_add(number), mode),
            Err(e) => writeln!(o, " E {e}").unwrap(),
        }
    }
}

/// Todos los valores escalares de `from..to`: normalización, clases y ligaduras.
fn unicode(o: &mut String, from: u32, to: u32) {
    let mut h = SEED;
    let mut out = Vec::new();
    for u in from..to {
        let Some(c) = char::from_u32(u) else { continue };
        out.clear();
        fold(c, &mut out);
        mix(&mut h, out.len() as u64);
        for &f in &out {
            mix(&mut h, f as u64);
        }
        mix(&mut h, c.is_whitespace() as u64);
        mix(&mut h, c.is_alphabetic() as u64);
        let one = c.to_string();
        for x in expand(&one) {
            mix(&mut h, x as u64);
        }
        mix(&mut h, ligature(c).map_or(0, |s| s.len()) as u64);
        if u % 256 == 255 || u + 1 == to {
            writeln!(o, "{u} {h}").unwrap();
            h = SEED;
        }
    }
}

fn names(o: &mut String, path: &str) {
    for line in std::fs::read_to_string(path).unwrap().lines() {
        let name = unhex(line);
        match glyph_name_text(&String::from_utf8_lossy(&name)) {
            Some(text) => {
                for c in text.chars() {
                    write!(o, "{} ", c as u32).unwrap();
                }
                o.push('\n');
            }
            None => o.push_str("-\n"),
        }
    }
}

/// Búsquedas en textos inventados, con cajas distintas en cada carácter.
fn synthetic(o: &mut String, texts: &str, fixed: &[String], seed: u64) {
    for (k, line) in std::fs::read_to_string(texts).unwrap().lines().enumerate() {
        let chars: Vec<TextChar> = line
            .split_whitespace()
            .enumerate()
            .map(|(i, word)| {
                let synthetic = word.ends_with('s');
                let code: u32 = word.trim_end_matches('s').parse().unwrap();
                let x = (i % 37) as f64 * 7.5;
                let y = (i / 37) as f64 * 11.25 - (i % 5) as f64;
                TextChar {
                    ch: char::from_u32(code).unwrap(),
                    rect: Rect::new(x, y, x + 7.0, y + 10.0),
                    synthetic,
                }
            })
            .collect();
        let text = PageText { chars, width: 300.0, height: 300.0 };
        writeln!(o, "t {k}").unwrap();
        queries(o, &text, fixed, seed.wrapping_add(k as u64));
    }
}

pub fn cases(path: &str) {
    let listing = std::fs::read_to_string(path).unwrap();
    let mut o = String::new();
    for (k, line) in listing.lines().enumerate() {
        writeln!(o, "# {k}").unwrap();
        flush(&mut o);
        let f: Vec<&str> = line.split('\t').collect();
        let number = |i: usize| f[i].parse::<u64>().unwrap();
        match f[0] {
            "D" => document(&mut o, f[1], number(2), &query_list(f[3]), number(4), number(5)),
            "U" => unicode(&mut o, number(1) as u32, number(2) as u32),
            "N" => names(&mut o, f[1]),
            "S" => synthetic(&mut o, f[1], &query_list(f[2]), number(3)),
            other => panic!("caso desconocido: {other}"),
        }
        flush(&mut o);
    }
}
