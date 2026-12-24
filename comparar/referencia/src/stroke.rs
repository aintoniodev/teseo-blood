//! El trazo del modo exacto: `referencia stroke CASOS` da la misma salida que `comparar stroke CASOS`, y
//! `referencia stroke-dump PDF...` escribe los trazos y rellenos de las páginas de los PDF: `u32 a`, `u32 b` y, en un
//! trazo, `trazado(a) estilo(b) matriz(48)`; en un relleno (`b == 0`), `trazado(a) regla(1)`.
use std::io::Write;
use std::path::Path;

use teseo::geom::{Matrix, Point};

use super::geometry::{FillShape, Run, Scratch, StrokeShape, dump_stroke};
use super::hairline::{HairlineCache, HairlineKey};
use crate::scene::{FillRule, LineCap, LineJoin, PathId, Segment, StrokeId, StrokeStyle};

struct In<'a> {
    b: &'a [u8],
    at: usize,
}

impl In<'_> {
    fn u8(&mut self) -> u8 {
        let x = self.b[self.at];
        self.at += 1;
        x
    }
    fn le(&mut self, n: usize) -> u64 {
        let mut x = 0u64;
        for i in 0..n {
            x |= u64::from(self.b[self.at + i]) << (8 * i);
        }
        self.at += n;
        x
    }
    fn u32(&mut self) -> u32 {
        self.le(4) as u32
    }
    fn count(&mut self) -> usize {
        self.le(4) as usize
    }
    fn f64(&mut self) -> f64 {
        f64::from_bits(self.le(8))
    }
    fn point(&mut self) -> Point {
        let x = self.f64();
        let y = self.f64();
        Point::new(x, y)
    }
    fn matrix(&mut self) -> Matrix {
        let v: [f64; 6] = std::array::from_fn(|_| self.f64());
        Matrix::new(v[0], v[1], v[2], v[3], v[4], v[5])
    }
    fn path(&mut self) -> Vec<Segment> {
        let n = self.count();
        (0..n)
            .map(|_| match self.u8() {
                0 => Segment::Move(self.point()),
                1 => Segment::Line(self.point()),
                2 => {
                    let a = self.point();
                    let b = self.point();
                    Segment::Cubic(a, b, self.point())
                }
                _ => Segment::Close,
            })
            .collect()
    }
    fn style(&mut self) -> StrokeStyle {
        let width = self.f64();
        let cap = match self.u8() {
            0 => LineCap::Butt,
            1 => LineCap::Round,
            _ => LineCap::Square,
        };
        let join = match self.u8() {
            0 => LineJoin::Miter,
            1 => LineJoin::Round,
            _ => LineJoin::Bevel,
        };
        let miter_limit = self.f64();
        let n = self.count();
        let dash = (0..n).map(|_| self.f64()).collect();
        let dash_phase = self.f64();
        StrokeStyle { width, cap, join, miter_limit, dash, dash_phase }
    }
}

fn int(o: &mut Vec<u8>, x: u64) {
    write!(o, " {x}").unwrap();
}

fn tokens_out(o: &mut Vec<u8>, shape: &StrokeShape, full: bool) {
    let mut tokens = Vec::new();
    dump_stroke(shape, &mut tokens);
    let hash = tokens.iter().fold(0xcbf29ce484222325u64, |h, &t| (h ^ t).wrapping_mul(0x100000001b3));
    int(o, tokens.len() as u64);
    int(o, hash);
    if full {
        for t in tokens {
            int(o, t);
        }
    }
}

fn spans(o: &mut Vec<u8>, list: &[std::ops::Range<usize>], quiet: bool) {
    int(o, list.len() as u64);
    if quiet {
        return;
    }
    for s in list {
        int(o, s.start as u64);
        int(o, s.end as u64);
    }
}

fn queries(o: &mut Vec<u8>, r: &mut In, shape: Option<&StrokeShape>, scratch: &mut Scratch, quiet: bool) {
    let mut out = Vec::new();
    let n = r.count();
    for _ in 0..n {
        if r.u8() == 0 {
            let origin = r.point();
            let dir = r.point();
            let count = r.count();
            let t: Vec<f64> = (0..count).map(|_| r.f64()).collect();
            if let Some(s) = shape {
                let run = Run { origin, dir, t: &t };
                o.extend(b" c");
                s.cover(&run, scratch, &mut out);
                spans(o, &out, quiet);
                int(o, u64::from(s.point_covered(&run, scratch, &mut out)));
            }
        } else {
            let dir = r.point();
            let count = r.count();
            let mut points = Vec::new();
            let mut origins = Vec::new();
            let mut xs = Vec::new();
            for _ in 0..count {
                points.push(r.point());
                origins.push(r.point());
                xs.push(r.f64());
            }
            let mask = [r.le(8), r.le(8)];
            if let Some(s) = shape {
                let all = s.point_covered_all(&points, &origins, dir, &xs, scratch, &mut out);
                let many = s.point_covered_many(&points, &origins, dir, &xs, mask, scratch, &mut out);
                o.extend(b" m");
                for x in [all[0], all[1], many[0], many[1]] {
                    int(o, x);
                }
            }
        }
    }
}

fn shape_case(o: &mut Vec<u8>, r: &mut In, scratch: &mut Scratch) {
    // `full` 1 añade la geometría entera; 2 es para medir: ni volcado ni los tramos uno a uno.
    let flag = r.u8();
    let full = flag == 1;
    let quiet = flag == 2;
    let segments = r.path();
    let style = r.style();
    let built = match r.u8() {
        0 => StrokeShape::new(segments.iter().copied(), &style),
        1 => {
            let tolerance = r.f64();
            StrokeShape::new_with_tolerance(segments.iter().copied(), &style, tolerance)
        }
        _ => {
            let matrix = r.matrix();
            let max_cut = r.le(8) as usize;
            StrokeShape::new_hairline(segments.iter().copied(), &style, &matrix, max_cut)
        }
    };
    o.push(b'T');
    match built {
        Err(e) => {
            write!(o, " E {e}").unwrap();
            queries(o, r, None, scratch, quiet);
        }
        Ok(shape) => {
            int(o, shape.primitive_count() as u64);
            match shape.bounds() {
                Some(b) => {
                    for x in [b.x0(), b.y0(), b.x1(), b.y1()] {
                        crate::real(o, x);
                    }
                }
                None => o.extend(b" -"),
            }
            if !quiet {
                tokens_out(o, &shape, full);
            }
            queries(o, r, Some(&shape), scratch, quiet);
        }
    }
    o.push(b'\n');
}

fn hairline_case(o: &mut Vec<u8>, r: &mut In) {
    let cache = HairlineCache::default();
    let n = r.count();
    for _ in 0..n {
        let path = PathId(r.u32());
        let style_id = StrokeId(r.u32());
        let segments = r.path();
        let style = r.style();
        let m = r.matrix();
        let key: HairlineKey = (path, style_id, [m.a.to_bits(), m.b.to_bits(), m.c.to_bits(), m.d.to_bits()]);
        o.push(b'H');
        match cache.get(key, |limit| StrokeShape::new_hairline(segments.iter().copied(), &style, &m, limit)) {
            Ok(shape) => {
                int(o, shape.primitive_count() as u64);
                tokens_out(o, &shape, false);
            }
            Err(e) => write!(o, " E {e}").unwrap(),
        }
        o.push(b'\n');
    }
}

fn fill_case(o: &mut Vec<u8>, r: &mut In, scratch: &mut Scratch, quiet: bool) {
    let segments = r.path();
    let rule = if r.u8() == 0 { FillRule::NonZero } else { FillRule::EvenOdd };
    let shape = FillShape::new(segments.iter().copied()).unwrap();
    let mut out = Vec::new();
    let n = r.count();
    o.push(b'F');
    let mut t = Vec::new();
    for _ in 0..n {
        let origin = r.point();
        let dir = r.point();
        let count = r.count();
        t.clear();
        for _ in 0..count {
            t.push(r.f64());
        }
        shape.cover(&Run { origin, dir, t: &t }, rule, scratch, &mut out);
        spans(o, &out, quiet);
    }
    o.push(b'\n');
}

/// Escribe tras cada registro: así un aborto señala su caso.
pub fn run(file: &[u8]) {
    let mut r = In { b: file, at: 0 };
    let mut scratch = Scratch::default();
    while r.at < r.b.len() {
        let mut o = Vec::new();
        match r.u8() {
            b'T' => shape_case(&mut o, &mut r, &mut scratch),
            kind @ (b'F' | b'f') => fill_case(&mut o, &mut r, &mut scratch, kind == b'f'),
            b'H' => hairline_case(&mut o, &mut r),
            _ => {
                o.extend(b"registro desconocido\n");
                r.at = r.b.len();
            }
        }
        std::io::stdout().write_all(&o).unwrap();
    }
}

fn put_point(o: &mut Vec<u8>, x: f64, y: f64) {
    o.extend(x.to_le_bytes());
    o.extend(y.to_le_bytes());
}

fn put_segments(segments: &[teseo::scene::Segment]) -> Vec<u8> {
    use teseo::scene::Segment;
    let mut rec = Vec::new();
    rec.extend((segments.len() as u32).to_le_bytes());
    for s in segments {
        match *s {
            Segment::Move(p) => {
                rec.push(0);
                put_point(&mut rec, p.x, p.y);
            }
            Segment::Line(p) => {
                rec.push(1);
                put_point(&mut rec, p.x, p.y);
            }
            Segment::Cubic(a, b, p) => {
                rec.push(2);
                put_point(&mut rec, a.x, a.y);
                put_point(&mut rec, b.x, b.y);
                put_point(&mut rec, p.x, p.y);
            }
            Segment::Close => rec.push(3),
        }
    }
    rec
}

/// Trazos y rellenos de las dos primeras páginas de cada PDF, como mucho `per_file` repartidos por página.
pub fn dump(o: &mut Vec<u8>, pdfs: &[String]) {
    use teseo::scene::{Op, Segment};
    let per_file = 60usize;
    for pdf in pdfs {
        let before = o.len();
        let done = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let doc = teseo::document::Document::open(Path::new(pdf)).ok()?;
            let tree = teseo::pages::PageTree::open(&doc).ok()?;
            for number in 1..=tree.len().min(2) {
                let Ok(page) = tree.page(&doc, number) else { continue };
                let Ok(scene) = teseo::content::build_scene(&doc, &page) else { continue };
                let fills: Vec<_> = scene
                    .nodes
                    .iter()
                    .flat_map(|n| n.ops.iter())
                    .filter_map(|op| match *op {
                        Op::Fill { path, rule, .. } => Some((path, rule)),
                        _ => None,
                    })
                    .collect();
                let step = (fills.len() / per_file).max(1);
                for &(path, rule) in fills.iter().step_by(step).take(per_file) {
                    let Some(data) = scene.paths.get(path) else { continue };
                    let segments: Vec<Segment> = data.segments().collect();
                    if segments.is_empty() || segments.len() > 4000 {
                        continue;
                    }
                    let rec = put_segments(&segments);
                    o.extend((rec.len() as u32).to_le_bytes());
                    o.extend(0u32.to_le_bytes());
                    o.extend(rec);
                    o.push(rule as u8);
                }
                let strokes: Vec<_> = scene
                    .nodes
                    .iter()
                    .flat_map(|n| n.ops.iter())
                    .filter_map(|op| match *op {
                        Op::Stroke { path, to_node, style, .. } => Some((path, to_node, style)),
                        _ => None,
                    })
                    .collect();
                let step = (strokes.len() / per_file).max(1);
                for &(path, to_node, style) in strokes.iter().step_by(step).take(per_file) {
                    let Some(data) = scene.paths.get(path) else { continue };
                    let segments: Vec<Segment> = data.segments().collect();
                    if segments.is_empty() || segments.len() > 2000 {
                        continue;
                    }
                    let style = &scene.strokes[style.index()];
                    let mut rec = put_segments(&segments);
                    let split = rec.len() as u32;
                    rec.extend(style.width.to_le_bytes());
                    rec.push(style.cap as u8);
                    rec.push(style.join as u8);
                    rec.extend(style.miter_limit.to_le_bytes());
                    rec.extend((style.dash.len() as u32).to_le_bytes());
                    for &v in style.dash.iter() {
                        rec.extend(v.to_le_bytes());
                    }
                    rec.extend(style.dash_phase.to_le_bytes());
                    let style_len = rec.len() as u32 - split;
                    let m = &scene.matrices[to_node.index()];
                    for v in [m.a, m.b, m.c, m.d, m.e, m.f] {
                        rec.extend(v.to_le_bytes());
                    }
                    o.extend(split.to_le_bytes());
                    o.extend(style_len.to_le_bytes());
                    o.extend(rec);
                }
            }
            Some(())
        }));
        if done.is_err() {
            o.truncate(before);
        }
    }
}
