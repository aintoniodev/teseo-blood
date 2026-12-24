//! `comparar shading CASOS` en Rust. Mismo recorrido y mismo formato que `comparar/shading.blood`, que los describe.
use std::io::Write;
use teseo::document::Document;
use teseo::error::Error;
use teseo::geom::{Point, Rect};
use teseo::syntax::{Obj, ObjRef};

use crate::function::BatchFunction;
use crate::function::Function;
use crate::shading_tree as sh;
use sh::{MeshVertex, MeshVertices, Shading, ShadingKind};

struct Rd<'a> {
    b: &'a [u8],
    at: usize,
}

impl<'a> Rd<'a> {
    fn take(&mut self, n: usize) -> &'a [u8] {
        self.at += n;
        &self.b[self.at - n..self.at]
    }
    fn u8(&mut self) -> u8 {
        self.take(1)[0]
    }
    fn u32(&mut self) -> usize {
        u32::from_le_bytes(self.take(4).try_into().unwrap()) as usize
    }
    fn u64(&mut self) -> u64 {
        u64::from_le_bytes(self.take(8).try_into().unwrap())
    }
    fn f64(&mut self) -> f64 {
        f64::from_bits(self.u64())
    }
    fn pairs(&mut self, n: usize) -> Vec<(f64, f64)> {
        (0..n).map(|_| (self.f64(), self.f64())).collect()
    }
    fn blob(&mut self) -> &'a [u8] {
        let n = self.u32();
        self.take(n)
    }
}

const SEED: u64 = 0xcbf2_9ce4_8422_2325;

fn mix(h: &mut u64, x: u64) {
    *h = (*h ^ x).wrapping_mul(0x0000_0100_0000_01b3);
    *h ^= *h >> 29;
}

fn hash_bytes(b: &[u8]) -> u64 {
    let mut h = SEED;
    let mut words = b.chunks_exact(8);
    for w in &mut words {
        mix(&mut h, u64::from_le_bytes(w.try_into().unwrap()));
    }
    for &x in words.remainder() {
        mix(&mut h, u64::from(x));
    }
    h
}

fn real(o: &mut Vec<u8>, x: f64) {
    if x.is_nan() {
        o.extend(b" nan");
    } else {
        write!(o, " {}", x.to_bits()).unwrap();
    }
}

fn bits32(x: f32) -> u64 {
    if x.is_nan() { 0x7fc0_0000 } else { u64::from(x.to_bits()) }
}

fn rect(o: &mut Vec<u8>, r: Option<Rect>) {
    match r {
        Some(r) => {
            for x in [r.x0(), r.y0(), r.x1(), r.y1()] {
                real(o, x);
            }
        }
        None => o.extend(b" -"),
    }
}

fn color(o: &mut Vec<u8>, c: Option<[f32; 3]>) {
    match c {
        Some(c) => {
            for x in c {
                write!(o, " {}", bits32(x)).unwrap();
            }
        }
        None => o.extend(b" -"),
    }
}

fn fail(o: &mut Vec<u8>, e: &Error) {
    writeln!(o, "E {e}").unwrap();
}

fn mix_vertex(h: &mut u64, v: MeshVertex) {
    mix(h, bits32(v.x));
    mix(h, bits32(v.y));
    mix(h, u64::from(v.color[0]) | u64::from(v.color[1]) << 8 | u64::from(v.color[2]) << 16);
}

fn store(o: &mut Vec<u8>, v: &MeshVertices) {
    let kind = match v {
        MeshVertices::Decoded(_) => "D",
        MeshVertices::Packed(_) => "P",
        MeshVertices::Compact(_) => "C",
    };
    write!(o, "store {kind} n={} b", v.len()).unwrap();
    rect(o, v.bounds());
    let mut h = SEED;
    for i in 0..v.len() {
        let p = v.get(i);
        if v.len() <= 48 {
            write!(o, " ; {} {} {} {} {}", bits32(p.x), bits32(p.y), p.color[0], p.color[1], p.color[2]).unwrap();
        }
        mix_vertex(&mut h, p);
    }
    write!(o, " h={h}").unwrap();
    if v.len() <= 4096 {
        let all = v.to_vec();
        let mut h = SEED;
        for &p in &all {
            mix_vertex(&mut h, p);
        }
        write!(o, " tv={},{h}", all.len()).unwrap();
    }
    o.push(b'\n');
    if let MeshVertices::Compact(c) = v {
        compact(o, c);
    }
}

/// Hasta `most` índices de `0..n`, repartidos, y el último.
fn sample(n: usize, most: usize) -> Vec<usize> {
    let mut out: Vec<usize> = (0..n).step_by(n / most + 1).collect();
    if n > 0 && out.last() != Some(&(n - 1)) {
        out.push(n - 1);
    }
    out
}

fn compact(o: &mut Vec<u8>, c: &sh::CompactVertices) {
    let (cols, rows, spr, epr, slabs) = sh::probe_layout(c);
    writeln!(o, "compact cols={cols} rows={rows} spr={spr} epr={epr} slabs={}", slabs.len()).unwrap();
    for s in &slabs {
        write!(o, "s ne={} he={}", s.endpoints.len(), hash_bytes(s.endpoints)).unwrap();
        let mut h = SEED;
        for &x in s.residuals {
            mix(&mut h, u64::from(x));
        }
        write!(o, " nr={} hr={h}", s.residuals.len()).unwrap();
        let mut h = SEED;
        for &x in s.bits {
            mix(&mut h, x);
        }
        write!(o, " nb={} hb={h} no={}", s.bits.len(), s.overflows.len()).unwrap();
        let mut h = SEED;
        for (i, (k, raw)) in s.overflows.iter().enumerate() {
            if i < 6 {
                write!(o, " {k}:{}", hash_bytes(raw)).unwrap();
            }
            mix(&mut h, u64::from(*k));
            mix(&mut h, hash_bytes(raw));
        }
        let mut e = SEED;
        for x in s.extents {
            for &v in x {
                mix(&mut e, u64::from(v));
            }
        }
        writeln!(o, " ho={h} nx={} hx={e}", s.extents.len()).unwrap();
    }
    let mut xt = Box::new([0f32; 65536]);
    let mut yt = Box::new([0f32; 65536]);
    for i in 0..65536 {
        xt[i] = i as f32 * 0.5 + 1.0;
        yt[i] = i as f32;
    }
    let mut picked: Vec<usize> = Vec::new();
    for r in [0, 1, 63, 64, 65, rows / 2, rows.saturating_sub(2), rows.saturating_sub(1)] {
        if r < rows && !picked.contains(&r) {
            picked.push(r);
        }
    }
    let mut h = SEED;
    for &row in &picked {
        for g in sample(spr.div_ceil(4), 64) {
            for v in c.group_extent(row, g) {
                mix(&mut h, u64::from(v));
            }
        }
        for s in sample(spr, 64) {
            let mut out = [(0u16, 0u16); sh::SPAN + 1];
            c.decode_span_xy(row, s, &mut out);
            for (x, y) in out {
                mix(&mut h, u64::from(x) << 16 | u64::from(y));
            }
        }
        for col in sample(cols, 200) {
            mix_vertex(&mut h, c.get_rc(row, col));
            mix_vertex(&mut h, c.get(row * cols + col));
            let (x, y) = c.raw_xy_at(row * cols + col);
            mix(&mut h, u64::from(x) << 16 | u64::from(y));
            let (x, y) = c.raw_xy_rc(row, col);
            mix(&mut h, u64::from(x) << 16 | u64::from(y));
            if col + 1 < cols {
                let (p, q) = c.get_pair_rc(row, col);
                mix_vertex(&mut h, p);
                mix_vertex(&mut h, q);
            }
        }
        for col0 in [0, 1, 7, 8, cols / 2] {
            if col0 < cols {
                let mut out = vec![[0f32; 2]; (cols - col0).min(100)];
                c.decode_row_xy_f32(row, col0, &xt, &yt, &mut out);
                for p in out {
                    mix(&mut h, bits32(p[0]));
                    mix(&mut h, bits32(p[1]));
                }
            }
        }
    }
    writeln!(o, "acc h={h} len={} empty={}", c.len(), u8::from(c.is_empty())).unwrap();
}

/// Puntos de la rejilla de colores alrededor de dos anclas y con lo raro.
fn axis(a: f64, b: f64, w: f64) -> [f64; 12] {
    [a, b, a - w, b + w, (a + b) / 2.0, a + w * 0.25, a - 0.3 * w, f64::NAN, f64::INFINITY, f64::NEG_INFINITY, 0.0, 1e300]
}

fn colors(o: &mut Vec<u8>, s: &Shading, f: &Function, xs: [f64; 12], ys: [f64; 12]) {
    let mut points = Vec::new();
    for x in xs {
        for y in ys {
            points.push(Point::new(x, y));
        }
    }
    let batch: BatchFunction = f.batch();
    let mut all = vec![None; points.len()];
    s.colors_at(&batch, &points, &mut all);
    for (i, &p) in points.iter().enumerate() {
        match &s.kind {
            ShadingKind::Axial { coords, domain, extend, .. } => match sh::probe_axial(p, *coords, *domain, *extend) {
                Some(t) => real(o, t),
                None => o.extend(b" -"),
            },
            ShadingKind::Radial { coords, domain, extend, .. } => match sh::probe_radial(p, *coords, *domain, *extend) {
                Some(t) => real(o, t),
                None => o.extend(b" -"),
            },
            _ => {}
        }
        color(o, s.color_at(p));
        o.push(b'|');
        color(o, all[i]);
        o.push(b';');
    }
    o.push(b'\n');
}

fn shading(o: &mut Vec<u8>, s: &Shading) {
    o.extend(b"bg");
    color(o, s.background);
    o.extend(b" bbox");
    rect(o, s.bbox);
    o.push(b'\n');
    match &s.kind {
        ShadingKind::FunctionBased { domain, matrix, function } => {
            o.extend(b"F");
            for x in domain {
                real(o, *x);
            }
            for x in [matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f] {
                real(o, x);
            }
            o.push(b'\n');
            let xs = axis(domain[0], domain[1], (domain[1] - domain[0]) / 6.0);
            let ys = axis(domain[2], domain[3], (domain[3] - domain[2]) / 6.0);
            colors(o, s, function, xs, ys);
        }
        ShadingKind::Axial { coords, domain, function, extend } => {
            o.extend(b"A");
            for x in coords.iter().chain(domain) {
                real(o, *x);
            }
            writeln!(o, " {} {}", u8::from(extend[0]), u8::from(extend[1])).unwrap();
            let w = (coords[2] - coords[0]).abs() + (coords[3] - coords[1]).abs();
            colors(o, s, function, axis(coords[0], coords[2], w), axis(coords[1], coords[3], w));
        }
        ShadingKind::Radial { coords, domain, function, extend } => {
            o.extend(b"R");
            for x in coords.iter().chain(domain) {
                real(o, *x);
            }
            writeln!(o, " {} {}", u8::from(extend[0]), u8::from(extend[1])).unwrap();
            let w = (coords[3] - coords[0]).abs() + (coords[4] - coords[1]).abs() + coords[2].abs() + coords[5].abs();
            colors(o, s, function, axis(coords[0], coords[3], w), axis(coords[1], coords[4], w));
        }
        ShadingKind::LatticeMesh { columns, rows, vertices } => {
            writeln!(o, "L {columns} {rows}").unwrap();
            store(o, vertices);
        }
    }
}

/// El sombreado entero y, si es una malla grande o falla, lo que sale con poco sitio.
fn parse(o: &mut Vec<u8>, doc: &Document, obj: &Obj, formula: bool) {
    let _formula = crate::color::cmyk::use_device_formula(formula);
    match doc.deref(obj) {
        Ok(v) => {
            if let Some(dict) = v.as_dict() {
                let matters = crate::color::Space::formula_matters(doc, dict);
                writeln!(o, "fm {}", u8::from(matters)).unwrap();
            }
        }
        Err(e) => fail(o, &e),
    }
    let len = match Shading::parse(doc, obj) {
        Ok(s) => {
            shading(o, &s);
            match &s.kind {
                ShadingKind::LatticeMesh { vertices, .. } => Some(vertices.len()),
                _ => None,
            }
        }
        Err(e) => {
            fail(o, &e);
            Some(usize::MAX)
        }
    };
    let Some(len) = len else { return };
    let rooms: &[usize] = match len {
        usize::MAX => &[0],
        n if n > 65536 => &[0, 100_000, n - 1, n],
        _ => &[],
    };
    for &room in rooms {
        writeln!(o, "room {room}").unwrap();
        match Shading::parse_within(doc, obj, room) {
            Ok(s) => shading(o, &s),
            Err(e) => fail(o, &e),
        }
    }
}

fn walk(v: &Obj, depth: usize, found: &mut Vec<Obj>) {
    let dict = match v {
        Obj::Dict(d) => Some(&**d),
        Obj::Stream(s) => Some(&s.dict),
        _ => None,
    };
    if dict.is_some_and(|d| d.get(b"ShadingType").is_some()) && found.len() < 40 {
        found.push(v.clone());
    }
    if depth >= 8 {
        return;
    }
    if let Obj::Array(a) = v {
        a.iter().take(5000).for_each(|x| walk(x, depth + 1, found));
    }
    if let Some(d) = dict {
        d.iter().for_each(|(_, x)| walk(x, depth + 1, found));
    }
}

fn case(o: &mut Vec<u8>, kind: u8, r: &mut Rd) {
    match kind {
        // Un PDF entero cuyo objeto 1 es el sombreado.
        b'P' | b'D' => match Document::from_bytes(r.b.to_vec()) {
            Ok(doc) => parse(o, &doc, &Obj::Ref(ObjRef { num: 1, r#gen: 0 }), kind == b'D'),
            Err(e) => fail(o, &e),
        },
        // Sombreados de un PDF del disco: ruta y números de objeto.
        b'R' => {
            let path = std::str::from_utf8(r.blob()).unwrap();
            let doc = match Document::open(std::path::Path::new(path)) {
                Ok(d) => d,
                Err(e) => return fail(o, &e),
            };
            let n = r.u32();
            for _ in 0..n {
                let num = r.u32() as u32;
                writeln!(o, "obj {num}").unwrap();
                let v = match doc.resolve(ObjRef { num, r#gen: 0 }) {
                    Ok(v) => v,
                    Err(e) => {
                        fail(o, &e);
                        continue;
                    }
                };
                let mut found = Vec::new();
                walk(&v, 0, &mut found);
                for x in &found {
                    parse(o, &doc, x, false);
                    parse(o, &doc, x, true);
                }
            }
        }
        // Solo leer, para medir: ruta y número del objeto del sombreado.
        b'Q' => {
            let path = std::str::from_utf8(r.blob()).unwrap();
            let num = r.u32() as u32;
            let doc = Document::open(std::path::Path::new(path)).unwrap();
            match Shading::parse(&doc, &Obj::Ref(ObjRef { num, r#gen: 0 })) {
                Ok(s) => match &s.kind {
                    ShadingKind::LatticeMesh { columns, rows, vertices } => {
                        writeln!(o, "L {columns} {rows} {}", vertices.len()).unwrap()
                    }
                    _ => o.extend(b"ok\n"),
                },
                Err(e) => fail(o, &e),
            }
        }
        b'T' => {
            let (width, size, most) = (r.u32(), r.u32(), r.u32());
            let room = r.u64();
            let data = r.blob();
            write!(o, "budget={} ", sh::probe_budget(room as usize)).unwrap();
            match sh::probe_thin(data, width, size, most) {
                Ok((out, cols)) => writeln!(o, "cols={cols} len={} h={}", out.len(), hash_bytes(&out)).unwrap(),
                Err(e) => fail(o, &e),
            }
        }
        b'M' => {
            let (bpc, bpcomp, components, nd) = (r.u32() as u32, r.u32() as u32, r.u32(), r.u32());
            let decode = r.pairs(nd);
            let vpr = r.u32() as u32;
            let data = r.blob();
            let params = sh::probe_params(bpc, bpcomp, components, decode, vpr);
            for general in [None, Some(true)] {
                match sh::probe_mesh(data, &params, general) {
                    Ok((cols, rows, vertices)) => {
                        writeln!(o, "L {cols} {rows}").unwrap();
                        store(o, &vertices);
                    }
                    Err(e) => fail(o, &e),
                }
            }
        }
        b'C' => {
            let cols = r.u32();
            let rows = r.u32();
            let n = r.u32();
            let chunks: Vec<(u64, &[u8])> = (0..n).map(|_| (r.u64(), r.blob())).collect();
            let total = r.u64() as usize;
            let decode = r.pairs(5);
            match sh::probe_compact(cols, &chunks, total, rows, &decode) {
                Ok(Some(c)) => store(o, &MeshVertices::Compact(c)),
                Ok(None) => o.extend(b"none\n"),
                Err(e) => fail(o, &e),
            }
        }
        b'G' => {
            let c: Vec<f64> = (0..6).map(|_| r.f64()).collect();
            let domain = [r.f64(), r.f64()];
            let extend = [r.u8() == 1, r.u8() == 1];
            let n = r.u32();
            for _ in 0..n {
                let p = Point::new(r.f64(), r.f64());
                match sh::probe_axial(p, [c[0], c[1], c[2], c[3]], domain, extend) {
                    Some(t) => real(o, t),
                    None => o.extend(b" -"),
                }
                match sh::probe_radial(p, [c[0], c[1], c[2], c[3], c[4], c[5]], domain, extend) {
                    Some(t) => real(o, t),
                    None => o.extend(b" -"),
                }
                o.push(b';');
            }
            o.push(b'\n');
        }
        other => panic!("caso desconocido {other}"),
    }
}

pub fn cases(path: &str) {
    let file = std::fs::read(path).unwrap();
    let mut r = Rd { b: &file, at: 0 };
    let mut out = std::io::stdout().lock();
    std::panic::set_hook(Box::new(|_| {}));
    let mut i = 0;
    while r.at < file.len() {
        let kind = r.u8();
        let body = r.blob();
        let mut o = Vec::new();
        writeln!(o, "caso {i}").unwrap();
        let caught = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            case(&mut o, kind, &mut Rd { b: body, at: 0 });
        }));
        if caught.is_err() {
            o.extend(b"PANIC\n");
        }
        out.write_all(&o).unwrap();
        out.flush().unwrap();
        i += 1;
    }
}

/// Los objetos de cada PDF que llevan algún sombreado: `cuántos \t ruta \t número`.
pub fn list(dirs: &[String]) {
    let mut files = Vec::new();
    let mut pending: Vec<std::path::PathBuf> = dirs.iter().map(Into::into).collect();
    while let Some(path) = pending.pop() {
        if path.is_dir() {
            pending.extend(std::fs::read_dir(&path).unwrap().map(|e| e.unwrap().path()));
        } else if path.extension().is_some_and(|x| x.eq_ignore_ascii_case("pdf")) {
            files.push(path);
        }
    }
    files.sort();
    std::panic::set_hook(Box::new(|_| {}));
    let mut out = std::io::stdout().lock();
    writeln!(out, "pdfs\t{}", files.len()).unwrap();
    for path in &files {
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let Ok(doc) = Document::open(path) else { return };
            let size = doc.trailer().map_or(0, |t| t.get(b"Size").and_then(|s| s.as_i64()).unwrap_or(0));
            for num in 1..size.clamp(0, 200_000) as u32 {
                let Ok(v) = doc.resolve(ObjRef { num, r#gen: 0 }) else { continue };
                let mut found = Vec::new();
                walk(&v, 0, &mut found);
                if !found.is_empty() {
                    writeln!(out, "{}\t{}\t{num}", found.len(), path.display()).unwrap();
                }
            }
        }));
    }
}
