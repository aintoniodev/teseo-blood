//! `referencia document CASOS`: el mismo recorrido que `comparar/document.blood`.
use std::io::Write;
use teseo::document::Document;
use teseo::error::Error;
use teseo::geom::Rect;
use teseo::syntax::{Obj, ObjRef, Stream};
use teseo::PageTree;

use super::{dump, real};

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

fn failure(o: &mut Vec<u8>, e: &Error) {
    write!(o, "E {e}").unwrap();
}

fn stream(o: &mut Vec<u8>, d: &Document, s: &Stream, limit: u64) {
    write!(o, " S {} {} {} {} ", s.id.num, s.id.r#gen, s.range.start, s.range.end).unwrap();
    dump(o, &Obj::Dict(s.dict.clone().into()));
    o.extend(b" raw ");
    let mut size = 0;
    match d.raw_stream(s) {
        Ok(raw) => {
            size = raw.len() as u64;
            write!(o, " {} {}", raw.len(), digest(raw)).unwrap();
        }
        Err(e) => failure(o, &e),
    }
    o.extend(b" data ");
    if size > limit {
        o.extend(b"saltado");
        return;
    }
    match d.stream_data(s) {
        Ok(data) => write!(o, " {} {}", data.len(), digest(&data)).unwrap(),
        Err(e) => failure(o, &e),
    }
}

fn object(o: &mut Vec<u8>, d: &Document, num: u32, generation: u16, limit: u64) {
    write!(o, "{num}.{generation} ").unwrap();
    match d.resolve(ObjRef { num, r#gen: generation }) {
        Ok(Obj::Stream(s)) => stream(o, d, &s, limit),
        Ok(x) => dump(o, &x),
        Err(e) => failure(o, &e),
    }
    o.push(b'\n');
}

fn corners(o: &mut Vec<u8>, r: &Rect) {
    for x in [r.x0(), r.y0(), r.x1(), r.y1()] {
        real(o, x);
    }
}

fn page(o: &mut Vec<u8>, d: &Document, t: &PageTree, number: u32) {
    write!(o, "p {number}").unwrap();
    match t.page(d, number) {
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

/// Resuelve el objeto, descodifica su flujo si cabe en `limit` y devuelve los bytes que salen.
fn touch(d: &Document, num: u32, generation: u16, limit: u64) -> u64 {
    match d.resolve(ObjRef { num, r#gen: generation }) {
        Ok(Obj::Stream(s)) if limit > 0 => 1 + d.stream_data(&s).map_or(0, |data| data.len() as u64),
        Ok(_) => 1,
        Err(_) => 0,
    }
}

fn case(o: &mut Vec<u8>, line: &[u8]) {
    let mut fields = line.split(|&b| b == b'\t');
    let mut field = || std::str::from_utf8(fields.next().unwrap_or(b"")).unwrap();
    let path = field();
    let max_pages: u32 = field().parse().unwrap();
    let limit = field();
    let quiet = limit.starts_with('q');
    let limit: u64 = limit.trim_start_matches('q').parse().unwrap();
    let mut touched = 0u64;
    let queries = field();
    let d = match Document::open(std::path::Path::new(path)) {
        Ok(d) => d,
        Err(e) => {
            o.extend(b"open ");
            failure(o, &e);
            o.push(b'\n');
            return;
        }
    };
    o.extend(b"open ok\nT ");
    match d.trailer() {
        Ok(t) => dump(o, &Obj::Dict(t.clone().into())),
        Err(e) => failure(o, &e),
    }
    o.push(b'\n');
    for token in queries.split(' ').filter(|t| !t.is_empty()) {
        let (from, to, step, generation) = if let Some((from, rest)) = token.split_once(':') {
            let (to, step) = rest.split_once(':').unwrap();
            (from.parse::<u64>().unwrap(), to.parse::<u64>().unwrap(), step.parse::<u64>().unwrap().max(1), 0)
        } else {
            let (num, generation) = token.split_once('.').unwrap();
            let num = num.parse::<u64>().unwrap();
            (num, num, 1, generation.parse::<u16>().unwrap())
        };
        let mut num = from;
        while num <= to {
            if quiet {
                touched += touch(&d, num as u32, generation, limit);
            } else {
                object(o, &d, num as u32, generation, limit);
            }
            if o.len() > 65536 {
                flush(o);
            }
            num += step;
        }
    }
    match PageTree::open(&d) {
        Err(e) => {
            o.extend(b"P ");
            failure(o, &e);
            o.push(b'\n');
        }
        Ok(tree) => {
            let len = tree.len();
            writeln!(o, "P {len}").unwrap();
            if quiet {
                for number in 1..=len.min(max_pages) {
                    if let Ok(p) = tree.page(&d, number) {
                        touched += p.contents.len() as u64 + 1;
                    }
                }
                writeln!(o, "{touched}").unwrap();
                return;
            }
            let first = len.min(max_pages);
            let rest = (len - first) / 16 + 1;
            let mut number = 0;
            loop {
                page(o, &d, &tree, number);
                if o.len() > 65536 {
                    flush(o);
                }
                if number >= len {
                    break;
                }
                number = if number < first { number + 1 } else if len - number <= rest { len } else { number + rest };
            }
            if len < u32::MAX {
                page(o, &d, &tree, len + 1);
            }
        }
    }
}

pub fn cases(path: &str) {
    let text = std::fs::read(path).unwrap();
    let mut o = Vec::new();
    for (k, line) in text.split(|&b| b == b'\n').filter(|l| !l.is_empty()).enumerate() {
        writeln!(o, "# {k}").unwrap();
        flush(&mut o);
        case(&mut o, line);
        flush(&mut o);
    }
}
