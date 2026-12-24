//! `referencia pageindex CASOS`: el mismo recorrido que `comparar/pageindex.blood`. Se compila dentro de la copia del
//! árbol que hace `referencia-pages/build.rs`, que es quien tiene los volcados.
use std::io::Write;

use crate::document::Document;
use crate::error::Error;
use crate::geom::Rect;
use crate::pages::{self, PageTree};
use crate::syntax::Obj;

fn hex(o: &mut Vec<u8>, xs: &[u8]) {
    for x in xs {
        write!(o, "{x:02x}").unwrap();
    }
}

fn dump(o: &mut Vec<u8>, x: &Obj) {
    match x {
        Obj::Null => o.push(b'n'),
        Obj::Bool(b) => o.push(if *b { b't' } else { b'f' }),
        Obj::Int(i) => write!(o, "i{i}").unwrap(),
        Obj::Real(r) => write!(o, "r{}", r.to_bits()).unwrap(),
        Obj::Str(s) => {
            o.push(b's');
            hex(o, s);
        }
        Obj::Name(s) => {
            o.push(b'/');
            hex(o, s);
        }
        Obj::Array(xs) => {
            o.push(b'[');
            for e in xs.iter() {
                dump(o, e);
                o.push(b' ');
            }
            o.push(b']');
        }
        Obj::Dict(d) => {
            o.push(b'<');
            for (k, v) in d.iter() {
                hex(o, k);
                o.push(b'=');
                dump(o, v);
                o.push(b' ');
            }
            o.push(b'>');
        }
        Obj::Ref(r) => write!(o, "R{}.{}", r.num, r.r#gen).unwrap(),
        Obj::Stream(_) => {}
    }
}

fn real(o: &mut Vec<u8>, x: f64) {
    if x.is_nan() {
        o.extend(b" nan");
    } else {
        write!(o, " {}", x.to_bits()).unwrap();
    }
}

fn failure(o: &mut Vec<u8>, e: &Error) {
    write!(o, "E {e}").unwrap();
}

fn corners(o: &mut Vec<u8>, r: &Rect) {
    for x in [r.x0(), r.y0(), r.x1(), r.y1()] {
        real(o, x);
    }
}

fn page(o: &mut Vec<u8>, d: &Document, t: &PageTree, number: u32, walk: bool) {
    write!(o, "{} {number}", if walk { 'w' } else { 'p' }).unwrap();
    let found = if walk { t.dump_walk(d, number) } else { t.page(d, number) };
    match found {
        Ok(p) => {
            corners(o, &p.media_box);
            corners(o, &p.crop_box);
            write!(o, " {}", p.rotate.degrees()).unwrap();
            real(o, p.user_unit);
            o.push(b' ');
            dump(o, &Obj::Dict(p.resources.clone()));
            o.extend(b" c");
            for r in &p.contents {
                write!(o, " {} {}", r.num, r.r#gen).unwrap();
            }
            if let Some(g) = p.group {
                o.extend(if g.isolated { b" g1" } else { b" g0" });
                o.extend(if g.knockout { b"k1" } else { b"k0" });
            }
            if let Some(v) = &p.annots {
                o.extend(b" a ");
                dump(o, v);
            }
        }
        Err(e) => {
            o.push(b' ');
            failure(o, &e);
        }
    }
    o.push(b'\n');
}

fn flush(o: &mut Vec<u8>) {
    let mut out = std::io::stdout().lock();
    out.write_all(o).unwrap();
    out.flush().unwrap();
    o.clear();
}

/// Las páginas que se piden: todas si son pocas; si no, las de los bordes y el medio y unas al azar. En orden creciente.
fn samples(len: u64, edge: u64, random: u64, seed: u64) -> Vec<u64> {
    if len <= 4 * edge + random {
        return (1..=len).collect();
    }
    let mut out: Vec<u64> = (1..=edge).collect();
    let middle = len / 2;
    out.extend(middle - edge / 2..middle + edge - edge / 2);
    out.extend(len - edge + 1..=len);
    let mut s = seed;
    for _ in 0..random {
        s = s.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        out.push((s >> 33) % len + 1);
    }
    out.sort_unstable();
    out
}

fn case(o: &mut Vec<u8>, line: &[u8]) {
    let mut fields = line.split(|&b| b == b'\t');
    let mut field = || std::str::from_utf8(fields.next().unwrap_or(b"")).unwrap();
    let path = field();
    let edge: u64 = field().parse().unwrap();
    let random: u64 = field().parse().unwrap();
    let seed: u64 = field().parse().unwrap();
    let mode = field();
    let d = match Document::open(std::path::Path::new(path)) {
        Ok(d) => d,
        Err(e) => {
            o.extend(b"open ");
            failure(o, &e);
            o.push(b'\n');
            return;
        }
    };
    o.extend(b"open ok\n");
    let quiet = mode == "q";
    let verbose = mode == "v";
    if !quiet {
        pages::dump_index(&d, verbose, o);
    }
    match PageTree::open(&d) {
        Err(e) => {
            o.extend(b"P ");
            failure(o, &e);
            o.push(b'\n');
        }
        Ok(tree) => {
            let len = tree.len();
            writeln!(o, "P {len} {}", tree.dump_strategy()).unwrap();
            if quiet {
                for number in [1, len / 2, len] {
                    if number >= 1 {
                        page(o, &d, &tree, number, false);
                    }
                }
                return;
            }
            flush(o);
            tree.dump_chain(&d, verbose, o);
            match tree.chain_profile(&d) {
                Some(p) => writeln!(o, "profile {} {} {} {}", p.inflated_bytes, p.objects, p.nodes, p.slow_streams).unwrap(),
                None => o.extend(b"profile none\n"),
            }
            flush(o);
            page(o, &d, &tree, 0, false);
            if len < u32::MAX {
                page(o, &d, &tree, len + 1, false);
            }
            for number in samples(u64::from(len), edge, random, seed) {
                page(o, &d, &tree, number as u32, false);
                // Bajar sin índice cuesta lo que la profundidad: solo donde es barato.
                if len <= 600 || number <= 24 {
                    page(o, &d, &tree, number as u32, true);
                }
                if o.len() > 65536 {
                    flush(o);
                }
            }
        }
    }
}

pub fn main() {
    let path = std::env::args().nth(1).unwrap();
    let text = std::fs::read(path).unwrap();
    let mut o = Vec::new();
    for (k, line) in text.split(|&b| b == b'\n').filter(|l| !l.is_empty()).enumerate() {
        writeln!(o, "# {k}").unwrap();
        flush(&mut o);
        case(&mut o, line);
        flush(&mut o);
    }
}
