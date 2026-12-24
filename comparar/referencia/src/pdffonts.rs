//! La misma salida que `comparar pdffonts`, sacada de la versión en Rust.
use std::collections::HashSet;
use std::fmt::Write as _;
use std::io::Write as _;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;
use std::sync::Arc;

use teseo::document::Document;
use teseo::error::Error;
use teseo::fonts::cmap::CMap;
use teseo::fonts::load;
use teseo::fonts::standard;
use teseo::fonts::{Kind, Mapping, PdfFont, Program};
use teseo::scene::{PathData, Segment};
use teseo::syntax::{Dict, Obj, ObjRef};

#[path = "/tmp/teseo-blood/rust-nuevo/src/fonts/predefined.rs"]
#[allow(dead_code)]
mod predefined;

const PRIME: u64 = 0x100000001b3;
const SEED: u64 = 0xcbf29ce484222325;

fn byte(h: &mut u64, b: u8) {
    *h = (*h ^ u64::from(b)).wrapping_mul(PRIME);
}

fn word(h: &mut u64, v: u64) {
    for b in v.to_le_bytes() {
        byte(h, b);
    }
}

fn failure(o: &mut String, e: &Error) {
    write!(o, "E {e}").unwrap();
}

fn hex(o: &mut String, xs: &[u8]) {
    for x in xs {
        write!(o, "{x:02x}").unwrap();
    }
}

fn number(o: &mut String, n: u64) {
    write!(o, " {n}").unwrap();
}

fn real(o: &mut String, x: f64) {
    if x.is_nan() {
        o.push_str(" nan");
    } else {
        write!(o, " {}", x.to_bits()).unwrap();
    }
}

fn opt(o: &mut String, v: Option<u32>) {
    match v {
        Some(x) => write!(o, " {x}").unwrap(),
        None => o.push_str(" -"),
    }
}

fn flush(o: &mut String) {
    let mut out = std::io::stdout();
    out.write_all(o.as_bytes()).unwrap();
    out.flush().unwrap();
    o.clear();
}

fn path_digest(o: &mut String, path: &PathData) {
    let mut h = SEED;
    let mut count = 0u64;
    for s in path.segments() {
        count += 1;
        let (verb, points) = match s {
            Segment::Move(p) => (0, vec![p]),
            Segment::Line(p) => (1, vec![p]),
            Segment::Cubic(a, b, p) => (2, vec![a, b, p]),
            Segment::Close => (3, vec![]),
        };
        byte(&mut h, verb);
        for q in points {
            word(&mut h, q.x.to_bits());
            word(&mut h, q.y.to_bits());
        }
    }
    number(o, count);
    number(o, h);
}

/// El `{:?}` de los recursos, con los reales como bits.
fn resources(o: &mut String, text: &str) {
    let mut rest = text;
    while let Some(at) = rest.find("Real(") {
        let (before, after) = rest.split_at(at + 5);
        o.push_str(before);
        let end = after.find(')').unwrap();
        write!(o, "{}", after[..end].parse::<f64>().unwrap().to_bits()).unwrap();
        rest = &after[end..];
    }
    o.push_str(rest);
}

fn kind(o: &mut String, font: &PdfFont) {
    match &font.kind {
        Kind::Type3(t) => {
            o.push_str("T3");
            let m = t.matrix;
            for x in [m.a, m.b, m.c, m.d, m.e, m.f] {
                real(o, x);
            }
            for (content, width) in t.glyphs.iter() {
                if let Some(r) = content {
                    write!(o, " {}.{}", r.num, r.r#gen).unwrap();
                }
                real(o, *width);
            }
            o.push('\n');
            resources(o, &format!("{:?}", t.resources).replace("r#gen", "gen"));
        }
        Kind::Outline(f) => {
            o.push_str(match &f.program {
                Program::TrueType(_) => "truetype",
                Program::Cff(..) => "cff",
                Program::Type1(_) => "type1",
                Program::Substitute(_) => "substitute",
                Program::Fallback(_) => "fallback",
            });
            match &f.mapping {
                Mapping::Simple(table) => {
                    o.push_str(" simple");
                    for (glyph, width) in table.iter() {
                        opt(o, *glyph);
                        real(o, *width);
                    }
                }
                Mapping::Composite(c) => {
                    o.push_str(" composite");
                    o.push_str(if c.cmap.vertical { " 1" } else { " 0" });
                    o.push_str(if c.cmap.is_predefined() { " 1" } else { " 0" });
                    o.push_str(if c.cmap.has_japan1_cids() { " 1" } else { " 0" });
                    real(o, c.default_width);
                    real(o, c.default_vertical.0);
                    real(o, c.default_vertical.1);
                    o.push_str(" w");
                    number(o, c.widths.0.len() as u64);
                    let mut h = SEED;
                    for &(first, last, value) in &c.widths.0 {
                        word(&mut h, first.into());
                        word(&mut h, last.into());
                        word(&mut h, value.to_bits());
                    }
                    number(o, h);
                    o.push_str(" v");
                    number(o, c.vertical.0.len() as u64);
                    let mut v = SEED;
                    for &(first, last, value) in &c.vertical.0 {
                        word(&mut v, first.into());
                        word(&mut v, last.into());
                        word(&mut v, value.advance.to_bits());
                        word(&mut v, value.origin.0.to_bits());
                        word(&mut v, value.origin.1.to_bits());
                    }
                    number(o, v);
                    if let Some(map) = &c.cid_to_gid {
                        let mut h = SEED;
                        for &b in map {
                            byte(&mut h, b);
                        }
                        o.push_str(" map");
                        number(o, map.len() as u64);
                        number(o, h);
                    }
                    o.push_str(if c.characters.is_some() { " chars" } else { " -" });
                }
            }
        }
    }
    o.push('\n');
}

fn outline(o: &mut String, font: &PdfFont, gid: u32) {
    write!(o, "o {gid}").unwrap();
    match font.outline(gid) {
        Ok(Some(path)) => path_digest(o, &path),
        Ok(None) => o.push_str(" -"),
        Err(e) => {
            o.push(' ');
            failure(o, &e);
        }
    }
    o.push('\n');
}

fn dump(o: &mut String, font: &PdfFont, strings: &[Vec<u8>], most: usize) {
    o.push_str("F ");
    hex(o, &font.name);
    o.push_str(if font.is_vertical() { " V\n" } else { " H\n" });
    kind(o, font);
    let mut seen = Vec::new();
    let mut known = HashSet::new();
    for s in strings {
        o.push('s');
        let mut at = 0;
        while at < s.len() {
            let rest = &s[at..];
            if let Kind::Outline(f) = &font.kind
                && let Mapping::Composite(c) = &f.mapping
            {
                let (code, len, cid) = c.cmap.next(rest);
                write!(o, " {code}/{len}/{cid}").unwrap();
            }
            let shown = font.show(rest);
            number(o, shown.len as u64);
            o.push_str(if shown.word_space { " w" } else { " -" });
            opt(o, shown.glyph);
            real(o, shown.width);
            if let Some(v) = shown.vertical {
                real(o, v.advance);
                real(o, v.origin.0);
                real(o, v.origin.1);
            }
            o.push_str(if font.lost(shown.glyph) { " L" } else { " ." });
            if let Some(g) = shown.glyph
                && seen.len() < most
                && known.insert(g)
            {
                seen.push(g);
            }
            at += shown.len.max(1);
        }
        o.push('\n');
    }
    o.push_str(if font.lost(None) { "lost-none 1\n" } else { "lost-none 0\n" });
    for gid in seen {
        outline(o, font, gid);
    }
    for gid in [0, 1, 2, 35, 255, 256, 65535, 65536, u32::MAX] {
        outline(o, font, gid);
    }
}

fn is_font(d: &Dict) -> bool {
    let name = |key: &[u8]| match d.get(key) {
        Some(Obj::Name(n)) => n.to_vec(),
        _ => Vec::new(),
    };
    let (kind, subtype) = (name(b"Type"), name(b"Subtype"));
    if matches!(subtype.as_slice(), b"CIDFontType0" | b"CIDFontType2") {
        return false;
    }
    kind == b"Font" || matches!(subtype.as_slice(), b"Type0" | b"Type1" | b"MMType1" | b"TrueType" | b"Type3")
}

fn find(x: &Obj, depth: usize, out: &mut Vec<Dict>) {
    if depth > 6 {
        return;
    }
    let dict = match x {
        Obj::Array(xs) => {
            for e in xs.iter() {
                find(e, depth + 1, out);
            }
            return;
        }
        Obj::Dict(d) => d.clone(),
        Obj::Stream(s) => Arc::new(s.dict.clone()),
        _ => return,
    };
    if is_font(&dict) {
        out.push((*dict).clone());
    }
    for (_, v) in dict.iter() {
        find(v, depth + 1, out);
    }
}

fn unhex(text: &str) -> Vec<u8> {
    (0..text.len() / 2)
        .map(|i| u8::from_str_radix(&text[2 * i..2 * i + 2], 16).unwrap())
        .collect()
}

/// Como el texto de un `PANIC` no tiene gemelo en Blood, cualquiera se ve como diferencia.
fn guarded(o: &mut String, f: impl FnOnce(&mut String)) {
    if catch_unwind(AssertUnwindSafe(|| f(o))).is_err() {
        o.push_str(" PANIC\n");
    }
}

fn document(o: &mut String, path: &str, strings: &str, most: usize) {
    let strings: Vec<Vec<u8>> = std::fs::read_to_string(strings).unwrap().lines().map(unhex).collect();
    let d = match Document::open(Path::new(path)) {
        Ok(d) => d,
        Err(e) => {
            o.push_str("open ");
            failure(o, &e);
            o.push('\n');
            return;
        }
    };
    o.push_str("open ok\n");
    let size = match d.trailer().ok().and_then(|t| t.get(b"Size")) {
        Some(&Obj::Int(n)) if n > 0 => (n as u64).min(60000),
        _ => 0,
    };
    let mut fonts = 0;
    for num in 1..size.max(1) {
        if fonts >= 120 {
            break;
        }
        let mut dicts = Vec::new();
        match d.resolve(ObjRef { num: num as u32, r#gen: 0 }) {
            Ok(x) => find(&x, 0, &mut dicts),
            Err(e) => {
                write!(o, "r {num} ").unwrap();
                failure(o, &e);
                o.push('\n');
            }
        }
        for (i, dict) in dicts.iter().enumerate() {
            if fonts >= 120 {
                break;
            }
            fonts += 1;
            let subtype = match dict.get(b"Subtype") {
                Some(Obj::Name(n)) => n.to_vec(),
                _ => Vec::new(),
            };
            write!(o, "O {num}.{i} ").unwrap();
            hex(o, &subtype);
            o.push('\n');
            flush(o);
            o.push_str("load ");
            guarded(o, |o| match load::load(&d, dict, &subtype) {
                Ok(Some(font)) => dump(o, &font, &strings, most),
                Ok(None) => o.push_str("N\n"),
                Err(e) => {
                    failure(o, &e);
                    o.push('\n');
                }
            });
            flush(o);
            o.push_str("substitute ");
            guarded(o, |o| match standard::load(&d, dict) {
                Ok(font) => dump(o, &font, &strings, most),
                Err(e) => {
                    failure(o, &e);
                    o.push('\n');
                }
            });
            flush(o);
        }
    }
}

fn limit(o: &mut String, path: &str, num: u32, times: u64) {
    let d = match Document::open(Path::new(path)) {
        Ok(d) => d,
        Err(e) => return failure(o, &e),
    };
    let x = match d.resolve(ObjRef { num, r#gen: 0 }) {
        Ok(x) => x,
        Err(e) => return failure(o, &e),
    };
    let mut dicts = Vec::new();
    find(&x, 0, &mut dicts);
    let Some(dict) = dicts.first() else { return };
    let mut held = Vec::new();
    for i in 0..times {
        match standard::load(&d, dict) {
            Ok(font) => held.push(font),
            Err(e) => {
                write!(o, "{i} ").unwrap();
                failure(o, &e);
                o.push('\n');
                break;
            }
        }
    }
    match standard::load(&d, dict) {
        Ok(font) => held.push(font),
        Err(e) => failure(o, &e),
    }
    o.push('\n');
    drop(held);
    match standard::load(&d, dict) {
        Ok(_) => o.push_str("again ok\n"),
        Err(e) => failure(o, &e),
    }
}

fn codes(o: &mut String, map: &CMap, step: usize) {
    let mut h = SEED;
    let mut at = 0usize;
    let feed = |h: &mut u64, map: &CMap, bytes: &[u8], cut: Option<usize>| {
        let (code, len, cid) = map.next(bytes);
        word(h, code.into());
        word(h, len as u64);
        word(h, cid.into());
        let part = cut.map_or(len, |c| len.min(c));
        let unicode = map.predefined_unicode(&bytes[..part.min(bytes.len())]);
        word(h, unicode.map_or(0xffff_ffff, u64::from));
    };
    while at < 65536 {
        let code = [(at >> 8) as u8, at as u8];
        feed(&mut h, map, &code, Some(2));
        at += step;
        if at % 4096 < step {
            number(o, h);
            h = SEED;
        }
    }
    number(o, h);
    for first in 0..=255u8 {
        let (code, len, cid) = map.next(&[first]);
        word(&mut h, code.into());
        word(&mut h, len as u64);
        word(&mut h, cid.into());
        word(&mut h, map.predefined_unicode(&[first]).map_or(0xffff_ffff, u64::from));
    }
    number(o, h);
    let lead = [0x00, 0x81, 0x8e, 0x8f, 0xd8, 0xe3, 0xf0, 0xfe];
    let tail = [0x00, 0x30, 0x5c, 0x80, 0xa1, 0xa5, 0xdc, 0xff];
    for a in lead {
        for b in tail {
            for c in tail {
                for d in tail {
                    let code: [u8; 4] = [a, b, c, d];
                    for len in 3..5 {
                        feed(&mut h, map, &code[..len], None);
                    }
                }
            }
        }
    }
    number(o, h);
}

fn case(o: &mut String, line: &str) {
    let f: Vec<&str> = line.split('\t').collect();
    match f[0] {
        "D" => document(o, f[1], f[2], f[3].parse().unwrap()),
        "L" => limit(o, f[1], f[2].parse().unwrap(), f[3].parse().unwrap()),
        "N" => {
            guarded(o, |o| match CMap::predefined(&unhex(f[1])) {
                Some(map) => {
                    o.push_str(if map.vertical { "1" } else { "0" });
                    o.push_str(if map.has_japan1_cids() { " 1" } else { " 0" });
                    codes(o, &map, 1);
                }
                None => o.push('-'),
            });
            o.push('\n');
        }
        "J" => {
            let mut h = SEED;
            for cid in 0..10000u32 {
                word(&mut h, predefined::japan1_unicode(cid).map_or(0xffff_ffff, u64::from));
                if cid % 250 == 249 {
                    number(o, h);
                    h = SEED;
                }
            }
            o.push('\n');
        }
        what => {
            let data = std::fs::read(f[1]).unwrap();
            let mut p = 0;
            let mut k = 0;
            while p + 4 <= data.len() {
                let len = u32::from_be_bytes(data[p..p + 4].try_into().unwrap()) as usize;
                p += 4;
                let blob = &data[p..p + len];
                p += len;
                write!(o, "{k} ").unwrap();
                flush(o);
                guarded(o, |o| {
                    if what == "C" {
                        match CMap::parse(blob) {
                            Ok(map) => {
                                o.push_str("ok");
                                o.push_str(if map.vertical { " 1" } else { " 0" });
                                o.push_str(if map.is_predefined() { " 1" } else { " 0" });
                                o.push_str(if map.has_japan1_cids() { " 1" } else { " 0" });
                                codes(o, &map, 97);
                            }
                            Err(e) => failure(o, &e),
                        }
                    } else {
                        program(o, blob);
                    }
                    o.push('\n');
                });
                k += 1;
            }
        }
    }
}

fn program(o: &mut String, data: &[u8]) {
    let program = match load::parse_program(data.to_vec()) {
        Ok(p) => p,
        Err(e) => return failure(o, &e),
    };
    let count = match &program {
        Program::TrueType(f) => {
            o.push_str("truetype");
            f.num_glyphs as u64
        }
        Program::Cff(f, _) => {
            o.push_str("cff");
            f.glyph_count() as u64
        }
        Program::Type1(_) => {
            o.push_str("type1");
            4
        }
        _ => 0,
    };
    number(o, count);
    for gid in [0usize, 1, 2, 3, 4, 5, 7, 36, 68, 100, 65535, 70000] {
        match program.outline(gid) {
            Ok(path) => path_digest(o, &path),
            Err(e) => {
                o.push(' ');
                failure(o, &e);
            }
        }
        match program.advance(gid) {
            Ok(x) => real(o, x),
            Err(e) => {
                o.push(' ');
                failure(o, &e);
            }
        }
    }
}

pub fn cases(path: &str) {
    std::panic::set_hook(Box::new(|info| eprintln!("{info}")));
    let text = std::fs::read_to_string(path).unwrap();
    let mut o = String::new();
    for (k, line) in text.lines().enumerate() {
        writeln!(o, "# {k}").unwrap();
        flush(&mut o);
        case(&mut o, line);
        flush(&mut o);
    }
}
