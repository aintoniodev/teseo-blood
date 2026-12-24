//! `referencia raster CASOS` da la misma salida que `comparar raster CASOS` (formato en `raster.py`).
//! `referencia raster-paths N PDF...` escribe casos `P` con trazados de las páginas de los PDF.
//! `referencia raster-killer ANCHO N` escribe claves que llevan la ordenación inestable de Rust al montículo.
use std::cell::{Cell, RefCell};
use std::io::Write;
use std::path::Path;

use teseo::geom::{Matrix, Point, Rect};
use teseo::render::fast::coverage::{Coverage, Rasterizer, Span};
use teseo::render::fast::flatten::{Line, Region, flatten};
use teseo::scene::{FillRule, NodeId, Op, PathStore, PathId, Scene, Segment};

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
    fn lines(&mut self) -> Vec<Line> {
        let n = self.u32();
        (0..n)
            .map(|_| {
                let (x0, y0, x1, y1) = (self.f32(), self.f32(), self.f32(), self.f32());
                Line { x0, y0, x1, y1 }
            })
            .collect()
    }
}

fn number(o: &mut Vec<u8>, x: u64) {
    write!(o, " {x}").unwrap();
}

fn put_spans(o: &mut Vec<u8>, spans: &[Span], alphas: &[u16], tag: u64) {
    o.push(b'f');
    number(o, tag);
    number(o, spans.len() as u64);
    for s in spans {
        write!(o, "\n{} {} {} {}", s.y, s.x, s.len, s.alpha).unwrap();
    }
    o.extend(b"\na");
    number(o, alphas.len() as u64);
    for &a in alphas {
        number(o, u64::from(a));
    }
    o.push(b'\n');
}

fn put_lines(o: &mut Vec<u8>, lines: &[Line]) {
    o.push(b'l');
    number(o, lines.len() as u64);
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

const RULES: [FillRule; 2] = [FillRule::NonZero, FillRule::EvenOdd];

fn both_rules(o: &mut Vec<u8>, ras: &mut Rasterizer, cov: &mut Coverage, lines: &[Line], region: &Region, rules: u8) {
    for (i, &rule) in RULES.iter().enumerate() {
        if rules >> i & 1 == 0 {
            continue;
        }
        ras.fill(lines, rule, region, cov);
        put_spans(o, cov.spans(), cov.alphas(), i as u64);
    }
}

/// Un trazado cualquiera (con los verbos y puntos tal cual, aunque no cuadren) como `PathRef`.
fn with_path<R>(verbs: &[u8], points: &[Point], f: impl FnOnce(teseo::scene::PathRef) -> R) -> R {
    let mut b = teseo::scene::PathBuilder::new();
    let mut p = points.iter().copied();
    let mut next = || p.next().expect("puntos de menos");
    for &v in verbs {
        match v {
            0 => b.move_to(next()),
            1 => b.line_to(next()),
            2 => {
                let (a, c, d) = (next(), next(), next());
                b.cubic_to(a, c, d);
            }
            _ => b.close(),
        }
    }
    let mut store = PathStore::new();
    let id = store.add(b.finish());
    f(store.get(id).expect("trazado"))
}

pub fn cases(path: &str) {
    let file = std::fs::read(path).unwrap();
    let mut r = In { b: &file, at: 0 };
    let mut ras = Rasterizer::new();
    let mut cov = Coverage::new();
    let mut lines = Vec::new();
    let mut n = 0u64;
    let out = std::io::stdout();
    while r.at < file.len() {
        let mut o = Vec::new();
        writeln!(o, "caso {n}").unwrap();
        n += 1;
        match r.u8() {
            b'P' => {
                let rules = r.u8();
                let region = r.region();
                let m = Matrix::new(r.f64(), r.f64(), r.f64(), r.f64(), r.f64(), r.f64());
                let verbs: Vec<u8> = (0..r.u32()).map(|_| r.u8()).collect();
                let points: Vec<Point> = (0..r.u32()).map(|_| Point::new(r.f64(), r.f64())).collect();
                with_path(&verbs, &points, |p| flatten(p, &m, &region, &mut lines));
                put_lines(&mut o, &lines);
                both_rules(&mut o, &mut ras, &mut cov, &lines, &region, rules);
            }
            b'L' => {
                let rules = r.u8();
                let region = r.region();
                let lines = r.lines();
                both_rules(&mut o, &mut ras, &mut cov, &lines, &region, rules);
            }
            b'W' => {
                // `append_shifted` no es público: se repite aquí sobre lo que da `fill` en la franja.
                let width = r.i32();
                let (r0, r1) = (r.u32(), r.u32());
                let lines = r.lines();
                let region = Region { x0: 0, y0: 0, x1: width, y1: (r1 - r0) as i32 };
                for (i, &rule) in RULES.iter().enumerate() {
                    let mut spans = vec![Span { y: 0, x: 0, len: 1, alpha: 0 }, Span { y: 0, x: 3, len: 2, alpha: Span::FULL }];
                    let mut alphas = vec![7u16];
                    ras.fill(&lines, rule, &region, &mut cov);
                    for s in cov.spans() {
                        let alpha = if s.is_full() { Span::FULL } else { s.alpha + 1 };
                        spans.push(Span { y: s.y + r0, x: s.x, len: s.len, alpha });
                    }
                    alphas.extend_from_slice(cov.alphas());
                    put_spans(&mut o, &spans, &alphas, i as u64);
                }
            }
            b'S' => {
                let wide = r.u8() != 0;
                let count = r.u32();
                let keys: Vec<u32> = (0..count).map(|_| r.u32()).collect();
                o.push(b's');
                for i in sorted(&keys, wide) {
                    number(&mut o, u64::from(i));
                }
                o.push(b'\n');
            }
            k => panic!("clase {k}"),
        }
        out.lock().write_all(&o).unwrap();
    }
}

/// `raster-bench CASOS VUELTAS`: lo mismo que `comparar raster-bench`.
pub fn bench(path: &str, rounds: usize) {
    let file = std::fs::read(path).unwrap();
    let mut r = In { b: &file, at: 0 };
    let mut cases = Vec::new();
    let mut store = PathStore::new();
    while r.at < file.len() {
        assert_eq!(r.u8(), b'P');
        r.u8();
        let region = r.region();
        let m = Matrix::new(r.f64(), r.f64(), r.f64(), r.f64(), r.f64(), r.f64());
        let verbs: Vec<u8> = (0..r.u32()).map(|_| r.u8()).collect();
        let points: Vec<Point> = (0..r.u32()).map(|_| Point::new(r.f64(), r.f64())).collect();
        let mut b = teseo::scene::PathBuilder::new();
        let mut p = points.iter().copied();
        let mut next = || p.next().expect("puntos de menos");
        for &v in &verbs {
            match v {
                0 => b.move_to(next()),
                1 => b.line_to(next()),
                2 => {
                    let (a, c, d) = (next(), next(), next());
                    b.cubic_to(a, c, d);
                }
                _ => b.close(),
            }
        }
        cases.push((region, m, store.add(b.finish())));
    }
    let mut ras = Rasterizer::new();
    let mut cov = Coverage::new();
    let mut lines = Vec::new();
    let mut sum = 0u64;
    for _ in 0..rounds {
        for (region, m, id) in &cases {
            flatten(store.get(*id).unwrap(), m, region, &mut lines);
            ras.fill(&lines, FillRule::NonZero, region, &mut cov);
            sum = sum.wrapping_mul(31).wrapping_add(cov.spans().len() as u64 * 1_000_003 + cov.alphas().len() as u64);
            if let (Some(&a), Some(&b)) = (cov.alphas().first(), cov.alphas().last()) {
                sum = sum.wrapping_add(u64::from(a) + u64::from(b));
            }
        }
    }
    println!("{sum}");
}

/// Los tipos que ordena `coverage.rs`: `DenseLine` (12 bytes) y `SmallEvent` (24).
#[derive(Clone, Copy)]
struct Narrow {
    key: u32,
    at: u32,
    _pad: f32,
}
#[derive(Clone, Copy)]
struct Wide {
    key: u32,
    at: u32,
    _a: f64,
    _b: f64,
}

fn sorted(keys: &[u32], wide: bool) -> Vec<u32> {
    if wide {
        let mut v: Vec<Wide> = keys.iter().enumerate().map(|(i, &key)| Wide { key, at: i as u32, _a: 0.0, _b: 0.0 }).collect();
        v.sort_unstable_by_key(|e| e.key);
        v.iter().map(|e| e.at).collect()
    } else {
        let mut v: Vec<Narrow> = keys.iter().enumerate().map(|(i, &key)| Narrow { key, at: i as u32, _pad: 0.0 }).collect();
        v.sort_unstable_by_key(|e| e.key);
        v.iter().map(|e| e.at).collect()
    }
}

/// El adversario de McIlroy («A Killer Adversary for Quicksort»): decide las claves mientras se ordena.
pub fn killer(o: &mut Vec<u8>, wide: bool, n: usize) {
    let gas = n as u32;
    // Los tres primeros ya fijados cortan la tirada que ipnsort busca antes de repartir: sin esto el adversario
    // devuelve una sucesión ascendente y no hay reparto.
    let mut start = vec![gas; n];
    start[..3].copy_from_slice(&[1, 2, 0]);
    let values = RefCell::new(start);
    let solid = Cell::new(3u32);
    let candidate = Cell::new(0usize);
    let less = |x: usize, y: usize| {
        let mut v = values.borrow_mut();
        if v[x] == gas && v[y] == gas {
            let freeze = if x == candidate.get() { x } else { y };
            v[freeze] = solid.get();
            solid.set(solid.get() + 1);
        }
        if v[x] == gas {
            candidate.set(x);
        } else if v[y] == gas {
            candidate.set(y);
        }
        v[x] < v[y]
    };
    // Solo cuenta la respuesta «menor»: preguntar además al revés ablandaría al adversario.
    let order = |x: usize, y: usize| if less(x, y) { std::cmp::Ordering::Less } else { std::cmp::Ordering::Greater };
    if wide {
        let mut v: Vec<(u64, u64, u64)> = (0..n).map(|i| (i as u64, 0, 0)).collect();
        v.sort_unstable_by(|a, b| order(a.0 as usize, b.0 as usize));
    } else {
        let mut v: Vec<(u32, u32, u32)> = (0..n).map(|i| (i as u32, 0, 0)).collect();
        v.sort_unstable_by(|a, b| order(a.0 as usize, b.0 as usize));
    }
    for k in values.borrow().iter() {
        o.extend(k.to_le_bytes());
    }
}

fn p32(o: &mut Vec<u8>, x: u32) {
    o.extend(x.to_le_bytes());
}
fn p64(o: &mut Vec<u8>, x: f64) {
    o.extend(x.to_bits().to_le_bytes());
}

fn put_case(o: &mut Vec<u8>, region: Region, m: &Matrix, verbs: &[u8], points: &[Point]) {
    o.push(b'P');
    o.push(3);
    for v in [region.x0, region.y0, region.x1, region.y1] {
        p32(o, v as u32);
    }
    for v in [m.a, m.b, m.c, m.d, m.e, m.f] {
        p64(o, v);
    }
    p32(o, verbs.len() as u32);
    o.extend_from_slice(verbs);
    p32(o, points.len() as u32);
    for p in points {
        p64(o, p.x);
        p64(o, p.y);
    }
}

/// Los pares (trazado, matriz a página) que dibuja la escena, recorriendo sus nodos.
fn collect(scene: &Scene) -> Vec<(PathId, Matrix)> {
    let mut out = Vec::new();
    let mut stack: Vec<(NodeId, Matrix, u32)> = vec![(scene.root, Matrix::identity(), 0)];
    let mut visited = 0;
    while let Some((id, base, depth)) = stack.pop() {
        visited += 1;
        if visited > 2000 || out.len() > 20_000 {
            break;
        }
        let Some(node) = scene.nodes.get(id.0 as usize) else { continue };
        for op in &node.ops {
            match *op {
                Op::Fill { path, to_node, .. } | Op::Stroke { path, to_node, .. } => {
                    if let Some(m) = scene.matrices.get(to_node.0 as usize) {
                        out.push((path, m.then(base)));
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
    for c in scene.clips.iter().take(200) {
        out.push((c.path, c.to_node));
    }
    out
}

/// Casos de las dos primeras páginas de cada PDF: los trazados con más segmentos y una muestra del resto, cada uno en
/// su caja y en una banda de 16 filas. Los PDF son datos ajenos: solo se leen.
pub fn paths(o: &mut Vec<u8>, per_pdf: usize, pdfs: &[String]) {
    for pdf in pdfs {
        let before = o.len();
        let done = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let doc = teseo::document::Document::open(Path::new(pdf)).ok()?;
            let tree = teseo::pages::PageTree::open(&doc).ok()?;
            let mut left = per_pdf;
            for number in 1..=tree.len().min(2) {
                let Ok(page) = tree.page(&doc, number) else { continue };
                let Ok(scene) = teseo::content::build_scene(&doc, &page) else { continue };
                let view = teseo::view::View::new(&page, [150, 800, 1600][(o.len() / 977) % 3]);
                let drawn = collect(&scene);
                if drawn.is_empty() {
                    continue;
                }
                let size = |i: usize| scene.paths.get(drawn[i].0).map_or(0, |p| p.segments().count());
                let mut order: Vec<usize> = (0..drawn.len()).collect();
                order.sort_by_cached_key(|&i| std::cmp::Reverse(size(i)));
                let big = order.len().min(left / 2 + 1);
                let step = (drawn.len() / (left - big.min(left) + 1)).max(1);
                let chosen: Vec<usize> = order[..big].iter().copied().chain((0..drawn.len()).step_by(step)).take(left).collect();
                for i in chosen {
                    let Some(path) = scene.paths.get(drawn[i].0) else { continue };
                    let m = drawn[i].1.then(view.page_to_pixel);
                    let mut verbs = Vec::new();
                    let mut points = Vec::new();
                    let mut bbox: Option<Rect> = None;
                    for s in path.segments() {
                        let added: &[Point] = match &s {
                            Segment::Move(p) => {
                                verbs.push(0);
                                std::slice::from_ref(p)
                            }
                            Segment::Line(p) => {
                                verbs.push(1);
                                std::slice::from_ref(p)
                            }
                            Segment::Cubic(a, b, c) => {
                                verbs.push(2);
                                points.extend([*a, *b, *c]);
                                &[]
                            }
                            Segment::Close => {
                                verbs.push(3);
                                &[]
                            }
                        };
                        points.extend_from_slice(added);
                    }
                    if verbs.len() > 60_000 {
                        continue;
                    }
                    for p in &points {
                        let q = m.apply(*p);
                        let here = Rect::new(q.x, q.y, q.x, q.y);
                        bbox = Some(bbox.map_or(here, |b| b.union(&here)));
                    }
                    let Some(b) = bbox else { continue };
                    let clamp = |v: f64, high: u32| v.max(0.0).min(f64::from(high)) as i32;
                    let region = Region {
                        x0: clamp(b.x0().floor(), view.width),
                        y0: clamp(b.y0().floor(), view.height),
                        x1: clamp(b.x1().ceil(), view.width),
                        y1: clamp(b.y1().ceil(), view.height),
                    };
                    if region.is_empty() || i64::from(region.width()) * i64::from(region.height()) > 1 << 20 {
                        continue;
                    }
                    put_case(o, region, &m, &verbs, &points);
                    let y = (region.y0 + region.height() / 2) / 16 * 16;
                    let band = Region { x0: 0, y0: y, x1: view.width as i32, y1: (y + 16).min(view.height as i32) };
                    put_case(o, band, &m, &verbs, &points);
                    left = left.saturating_sub(1);
                }
            }
            Some(())
        }));
        if done.is_err() {
            o.truncate(before);
        }
    }
}
