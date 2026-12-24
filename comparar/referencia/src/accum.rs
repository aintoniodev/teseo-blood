// `referencia accum CASOS` da la misma salida que `comparar accum CASOS`: el rasterizador con acumulador, la caché de
// coberturas y el trazo rápido (formato de los casos en `accum.py`).
// `referencia accum-paths N PDF...` escribe casos `P` y `K` con los rellenos y trazos de las páginas de los PDF.
//
// Vive dentro de `crate::render::fast` para llegar a los contadores del acumulador y a la caché.
use std::io::Write;
use std::path::Path;

use super::coverage::{Coverage, Rasterizer};
use super::coverage_cache;
use super::flatten::{Line, Region, flatten};
use super::stroke;
use crate::geom::{Matrix, Point};
use crate::scene::{FillRule, LineCap, LineJoin, PathBuilder, PathData, StrokeStyle};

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
    fn u32(&mut self) -> u32 {
        let x = u32::from_le_bytes(self.b[self.at..self.at + 4].try_into().unwrap());
        self.at += 4;
        x
    }
    fn i32(&mut self) -> i32 {
        self.u32() as i32
    }
    fn f64(&mut self) -> f64 {
        let x = u64::from_le_bytes(self.b[self.at..self.at + 8].try_into().unwrap());
        self.at += 8;
        f64::from_bits(x)
    }
    fn f32(&mut self) -> f32 {
        f32::from_bits(self.u32())
    }
    fn region(&mut self) -> Region {
        let (x0, y0, x1, y1) = (self.i32(), self.i32(), self.i32(), self.i32());
        Region { x0, y0, x1, y1 }
    }
    fn matrix(&mut self) -> Matrix {
        let (a, b, c, d, e, f) = (self.f64(), self.f64(), self.f64(), self.f64(), self.f64(), self.f64());
        Matrix::new(a, b, c, d, e, f)
    }
    fn lines(&mut self) -> Vec<Line> {
        let n = self.u32();
        (0..n)
            .map(|_| {
                let (x0, y0, x1, y1) = (self.f32(), self.f32(), self.f32(), self.f32());
                Line { x0, y0, x1, y1 }
            })
            .collect()
    }
    /// Los verbos y puntos tal cual, sin pasar por las órdenes del constructor.
    fn path(&mut self) -> PathData {
        let mut b = PathBuilder::new();
        let nv = self.u32();
        for _ in 0..nv {
            let v = self.u8();
            b.verbs.push(v);
        }
        let np = self.u32();
        for _ in 0..np {
            let (x, y) = (self.f64(), self.f64());
            b.points.push(Point::new(x, y));
        }
        b.finish()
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
        let n = self.u32();
        let dash = (0..n).map(|_| self.f64()).collect();
        let dash_phase = self.f64();
        StrokeStyle { width, cap, join, miter_limit, dash, dash_phase }
    }
}

fn number(o: &mut Vec<u8>, x: u64) {
    write!(o, " {x}").unwrap();
}

fn put_coverage(o: &mut Vec<u8>, c: &Coverage, tag: u64) {
    o.push(b'f');
    number(o, tag);
    number(o, c.spans().len() as u64);
    for s in c.spans() {
        write!(o, "\n{} {} {} {}", s.y, s.x, s.len, s.alpha).unwrap();
    }
    o.extend(b"\na");
    number(o, c.alphas().len() as u64);
    for &a in c.alphas() {
        number(o, u64::from(a));
    }
    o.push(b'\n');
}

fn put_lines(o: &mut Vec<u8>, lines: &[Line]) {
    o.push(b'l');
    number(o, lines.len() as u64);
    // Las listas enormes van como una suma de sus bits.
    if lines.len() > 4000 {
        let mut h = 0xcbf2_9ce4_8422_2325u64;
        for l in lines {
            for x in [l.x0, l.y0, l.x1, l.y1] {
                h = (h ^ u64::from(x.to_bits())).wrapping_mul(0x0000_0100_0000_01b3);
            }
        }
        number(o, h);
        o.push(b'\n');
        return;
    }
    for l in lines {
        write!(o, "\n{} {} {} {}", l.x0.to_bits(), l.y0.to_bits(), l.x1.to_bits(), l.y1.to_bits()).unwrap();
    }
    o.push(b'\n');
}

fn put_counters(o: &mut Vec<u8>, ras: &Rasterizer) {
    o.push(b'c');
    for v in [ras.accum.accepted, ras.accum.rejected, ras.accum.resolved, ras.accum.exact_rows] {
        number(o, v);
    }
    o.push(b'\n');
}

fn rule_of(rule: u8) -> FillRule {
    if rule == 1 { FillRule::EvenOdd } else { FillRule::NonZero }
}

struct State {
    ras: Rasterizer,
    cov: Coverage,
    lines: Vec<Line>,
}

impl State {
    fn shapes(&mut self, o: &mut Vec<u8>, lines: &[Line], region: &Region, rules: u8) {
        for rule in 0..2 {
            if (rules >> rule) & 1 == 0 {
                continue;
            }
            self.ras.fill_shape(lines, rule_of(rule), region, &mut self.cov);
            put_coverage(o, &self.cov, u64::from(rule));
            put_counters(o, &self.ras);
        }
    }

    fn case(&mut self, r: &mut In<'_>, o: &mut Vec<u8>) {
        match r.u8() {
            b'L' => {
                let rules = r.u8();
                let region = r.region();
                let lines = r.lines();
                self.shapes(o, &lines, &region, rules);
            }
            b'P' => {
                let rules = r.u8();
                let region = r.region();
                let m = r.matrix();
                let data = r.path();
                let path = data.path_ref();
                let mut lines = std::mem::take(&mut self.lines);
                flatten(path, &m, &region, &mut lines);
                put_lines(o, &lines);
                self.shapes(o, &lines, &region, rules);
                // La caché de coberturas, como la usa `BandState::fill_coverage`.
                for rule in 0..2 {
                    if (rules >> rule) & 1 == 0 {
                        continue;
                    }
                    let mut drawn = false;
                    let (ras, lines) = (&mut self.ras, &mut lines);
                    coverage_cache::coverage(path, &m, rule_of(rule), &region, &mut self.cov, |out| {
                        drawn = true;
                        flatten(path, &m, &region, lines);
                        ras.fill_shape(lines, rule_of(rule), &region, out);
                    });
                    o.extend(if drawn { b"k d\n" } else { b"k h\n" });
                    put_coverage(o, &self.cov, u64::from(rule));
                    put_counters(o, &self.ras);
                }
                self.lines = lines;
            }
            b'K' => {
                let region = r.region();
                let m = r.matrix();
                let style = r.style();
                let data = r.path();
                let mut lines = std::mem::take(&mut self.lines);
                match stroke::stroke(data.path_ref(), &style, &m, &region, &mut lines) {
                    Ok(tone) => {
                        writeln!(o, "t {}", tone.0.to_bits()).unwrap();
                        put_lines(o, &lines);
                        // Rellenar miles de contornos superpuestos tarda segundos: de esos solo cuenta la lista.
                        if lines.len() <= 1_500 && i64::from(region.width()) * i64::from(region.height()) <= 1 << 16 {
                            self.shapes(o, &lines, &region, 1);
                        }
                    }
                    Err(e) => writeln!(o, "E {e}").unwrap(),
                }
                self.lines = lines;
            }
            other => panic!("tipo de caso {other}"),
        }
    }
}

pub fn cases(path: &str) {
    let file = std::fs::read(path).unwrap();
    let mut r = In { b: &file, at: 0 };
    let mut state = State { ras: Rasterizer::new(), cov: Coverage::new(), lines: Vec::new() };
    let mut n = 0u64;
    let stdout = std::io::stdout();
    while r.at < file.len() {
        let mut o = Vec::new();
        writeln!(o, "caso {n}").unwrap();
        n += 1;
        let began = std::time::Instant::now();
        state.case(&mut r, &mut o);
        // Para buscar los casos lentos de una batería: `ACCUM_SLOW=1 referencia accum CASOS`.
        if std::env::var_os("ACCUM_SLOW").is_some() && began.elapsed().as_millis() > 200 {
            eprintln!("lento: caso {} {} ms", n - 1, began.elapsed().as_millis());
        }
        stdout.lock().write_all(&o).unwrap();
        stdout.lock().flush().unwrap();
    }
}

fn p32(o: &mut Vec<u8>, x: u32) {
    o.extend(x.to_le_bytes());
}
fn p64(o: &mut Vec<u8>, x: f64) {
    o.extend(x.to_bits().to_le_bytes());
}

fn put_region(o: &mut Vec<u8>, region: Region) {
    for v in [region.x0, region.y0, region.x1, region.y1] {
        p32(o, v as u32);
    }
}

fn put_path(o: &mut Vec<u8>, verbs: &[u8], points: &[(f64, f64)]) {
    p32(o, verbs.len() as u32);
    o.extend_from_slice(verbs);
    p32(o, points.len() as u32);
    for &(x, y) in points {
        p64(o, x);
        p64(o, y);
    }
}

/// Casos de las dos primeras páginas de cada PDF: los rellenos y trazos con más segmentos y una muestra del resto,
/// cada uno en su caja y en una banda de 16 filas. Los PDF son datos ajenos: solo se leen.
pub fn paths(o: &mut Vec<u8>, per_pdf: usize, pdfs: &[String]) {
    use teseo::geom::Rect;
    use teseo::scene::{NodeId, Op, Segment};
    for pdf in pdfs {
        let before = o.len();
        let done = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let doc = teseo::document::Document::open(Path::new(pdf)).ok()?;
            let tree = teseo::pages::PageTree::open(&doc).ok()?;
            for number in 1..=tree.len().min(2) {
                let Ok(page) = tree.page(&doc, number) else { continue };
                let Ok(scene) = teseo::content::build_scene(&doc, &page) else { continue };
                let view = teseo::view::View::new(&page, [150, 800, 1600][(o.len() / 977) % 3]);
                // (trazado, matriz a página, regla o estilo)
                let mut fills = Vec::new();
                let mut strokes = Vec::new();
                let mut stack = vec![(scene.root, teseo::geom::Matrix::identity(), 0u32)];
                let mut visited = 0;
                while let Some((NodeId(id), base, depth)) = stack.pop() {
                    visited += 1;
                    if visited > 2000 || fills.len() + strokes.len() > 20_000 {
                        break;
                    }
                    let Some(node) = scene.nodes.get(id as usize) else { continue };
                    for op in &node.ops {
                        match *op {
                            Op::Fill { path, to_node, rule, .. } => {
                                if let Some(m) = scene.matrices.get(to_node.0 as usize) {
                                    fills.push((path, m.then(base), rule));
                                }
                            }
                            Op::Stroke { path, to_node, style, .. } => {
                                if let (Some(m), Some(s)) = (scene.matrices.get(to_node.0 as usize), scene.strokes.get(style.0 as usize)) {
                                    strokes.push((path, m.then(base), s));
                                }
                            }
                            Op::Child { node, to_node, .. } => {
                                if depth < 8
                                    && let Some(m) = scene.matrices.get(to_node.0 as usize)
                                {
                                    stack.push((node, m.then(base), depth + 1));
                                }
                            }
                            _ => {}
                        }
                    }
                }
                let size = |id| scene.paths.get(id).map_or(0, |p| p.segments().count());
                // Los mayores y una muestra repartida del resto.
                let chosen = |sizes: Vec<usize>| -> Vec<usize> {
                    let n = sizes.len();
                    let mut order: Vec<usize> = (0..n).collect();
                    order.sort_by_key(|&i| std::cmp::Reverse(sizes[i]));
                    let big = n.min(per_pdf / 2 + 1);
                    let step = (n / (per_pdf - big.min(per_pdf) + 1)).max(1);
                    order[..big].iter().copied().chain((0..n).step_by(step)).take(per_pdf).collect()
                };
                let picked_fills = chosen(fills.iter().map(|f| size(f.0)).collect());
                let picked_strokes = chosen(strokes.iter().map(|s| size(s.0)).collect());
                let jobs = picked_fills.into_iter().map(|i| (fills[i].0, fills[i].1, Some(fills[i].2), None))
                    .chain(picked_strokes.into_iter().map(|i| (strokes[i].0, strokes[i].1, None, Some(strokes[i].2))));
                for (id, matrix, rule, style) in jobs {
                    let Some(path) = scene.paths.get(id) else { continue };
                    let m = matrix.then(view.page_to_pixel);
                    let mut verbs = Vec::new();
                    let mut points = Vec::new();
                    for s in path.segments() {
                        match s {
                            Segment::Move(p) => {
                                verbs.push(0u8);
                                points.push((p.x, p.y));
                            }
                            Segment::Line(p) => {
                                verbs.push(1);
                                points.push((p.x, p.y));
                            }
                            Segment::Cubic(a, b, c) => {
                                verbs.push(2);
                                points.extend([(a.x, a.y), (b.x, b.y), (c.x, c.y)]);
                            }
                            Segment::Close => verbs.push(3),
                        }
                    }
                    if verbs.is_empty() || verbs.len() > 20_000 {
                        continue;
                    }
                    let mut bbox: Option<Rect> = None;
                    for &(x, y) in &points {
                        let q = m.apply(teseo::geom::Point::new(x, y));
                        let here = Rect::new(q.x, q.y, q.x, q.y);
                        bbox = Some(bbox.map_or(here, |b| b.union(&here)));
                    }
                    let Some(b) = bbox else { continue };
                    let pad = if style.is_some() { 4.0 } else { 0.0 };
                    let clamp = |v: f64, high: u32| v.max(0.0).min(f64::from(high)) as i32;
                    let region = Region {
                        x0: clamp((b.x0() - pad).floor(), view.width),
                        y0: clamp((b.y0() - pad).floor(), view.height),
                        x1: clamp((b.x1() + pad).ceil(), view.width),
                        y1: clamp((b.y1() + pad).ceil(), view.height),
                    };
                    if region.is_empty() || i64::from(region.width()) * i64::from(region.height()) > 1 << 19 {
                        continue;
                    }
                    let y = (region.y0 + region.height() / 2) / 16 * 16;
                    let band = Region { x0: 0, y0: y, x1: view.width as i32, y1: (y + 16).min(view.height as i32) };
                    for area in [region, band] {
                        if let Some(rule) = rule {
                            o.push(b'P');
                            o.push(if rule == teseo::scene::FillRule::EvenOdd { 2 } else { 1 });
                        } else {
                            o.push(b'K');
                        }
                        put_region(o, area);
                        for v in [m.a, m.b, m.c, m.d, m.e, m.f] {
                            p64(o, v);
                        }
                        if let Some(s) = style {
                            p64(o, s.width);
                            o.push(match s.cap {
                                teseo::scene::LineCap::Butt => 0,
                                teseo::scene::LineCap::Round => 1,
                                teseo::scene::LineCap::Square => 2,
                            });
                            o.push(match s.join {
                                teseo::scene::LineJoin::Miter => 0,
                                teseo::scene::LineJoin::Round => 1,
                                teseo::scene::LineJoin::Bevel => 2,
                            });
                            p64(o, s.miter_limit);
                            p32(o, s.dash.len() as u32);
                            for &d in &s.dash {
                                p64(o, d);
                            }
                            p64(o, s.dash_phase);
                        }
                        put_path(o, &verbs, &points);
                    }
                }
            }
            Some(())
        }));
        if done.is_err() {
            o.truncate(before);
        }
    }
}

/// `accum-bench CASOS VUELTAS`: lo mismo que `comparar accum-bench`.
pub fn bench(path: &str, rounds: usize) {
    let file = std::fs::read(path).unwrap();
    let mut r = In { b: &file, at: 0 };
    let mut cases = Vec::new();
    while r.at < file.len() {
        let kind = r.u8();
        assert!(kind == b'P' || kind == b'K');
        let rules = if kind == b'P' { r.u8() } else { 1 };
        let region = r.region();
        let m = r.matrix();
        let style = (kind == b'K').then(|| r.style());
        cases.push((rules == 2, region, m, style, r.path()));
    }
    let mut ras = Rasterizer::new();
    let mut cov = Coverage::new();
    let mut lines = Vec::new();
    let mut sum = 0u64;
    for _ in 0..rounds {
        for (even_odd, region, m, style, data) in &cases {
            match style {
                Some(style) => match stroke::stroke(data.path_ref(), style, m, region, &mut lines) {
                    Ok(tone) => sum = sum.wrapping_add(u64::from(tone.0.to_bits())),
                    Err(_) => {
                        sum = sum.wrapping_add(1);
                        continue;
                    }
                },
                None => flatten(data.path_ref(), m, region, &mut lines),
            }
            ras.fill_shape(&lines, rule_of(u8::from(*even_odd)), region, &mut cov);
            sum = sum
                .wrapping_mul(31)
                .wrapping_add(lines.len() as u64 + cov.spans().len() as u64 * 1_000_003 + cov.alphas().len() as u64);
            if let (Some(&a), Some(&b)) = (cov.alphas().first(), cov.alphas().last()) {
                sum = sum.wrapping_add(u64::from(a) + u64::from(b));
            }
        }
    }
    println!("{sum}");
}
