//! `referencia-interp CASOS`: la misma salida que `comparar interp CASOS`, sacada de la versión en Rust. Con
//! `TESEO_THREADS=1` sigue el camino en serie; sin él, los trozos en paralelo de siempre. Una página que aborta da `PANIC`.
use std::io::Write;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;

use crate::content::state::{blend_code, line_cap_code, line_join_code};
use crate::content::{ParallelOptions, build_scene, build_scene_with_options_stats, build_scene_for};
use crate::document::Document;
use crate::filters::Predictor;
use crate::geom::{Matrix, Point, Rect};
use crate::pages::PageTree;
use crate::scene::*;
use crate::shading::{MeshVertices, Shading, ShadingKind};
use crate::view::View;

struct Sink {
    h: u64,
    verbose: bool,
    text: Vec<u8>,
    sums: Vec<u8>,
}

impl Sink {
    fn w(&mut self, x: u64) {
        let h = (self.h ^ x).wrapping_mul(0x9e3779b97f4a7c15);
        self.h = h ^ (h >> 29);
        if self.verbose {
            write!(self.text, " {x}").unwrap();
        }
    }
    fn real(&mut self, x: f64) {
        self.w(if x.is_nan() { 0x7ff8000000000000 } else { x.to_bits() });
    }
    fn single(&mut self, x: f32) {
        self.w(if x.is_nan() { 0x7fc00000 } else { u64::from(x.to_bits()) });
    }
    fn flag(&mut self, x: bool) {
        self.w(u64::from(x));
    }
    fn matrix(&mut self, m: Matrix) {
        for x in [m.a, m.b, m.c, m.d, m.e, m.f] {
            self.real(x);
        }
    }
    fn rect(&mut self, r: Option<Rect>) {
        self.flag(r.is_some());
        if let Some(x) = r {
            for v in [x.x0(), x.y0(), x.x1(), x.y1()] {
                self.real(v);
            }
        }
    }
    fn rgb(&mut self, c: Option<[f32; 3]>) {
        self.flag(c.is_some());
        for v in c.into_iter().flatten() {
            self.single(v);
        }
    }
    fn bytes(&mut self, xs: &[u8]) {
        let (verbose, before) = (self.verbose, self.h);
        self.verbose = false;
        self.h = 7;
        self.w(xs.len() as u64);
        let mut words = xs.chunks_exact(8);
        for x in &mut words {
            self.w(u64::from_le_bytes(x.try_into().unwrap()));
        }
        for &x in words.remainder() {
            self.w(u64::from(x));
        }
        let sum = self.h;
        self.h = before;
        self.verbose = verbose;
        self.w(sum);
    }
    fn begin(&mut self, name: &str, n: usize) {
        self.h = 1;
        write!(self.sums, " {name}={n}").unwrap();
        if self.verbose {
            write!(self.text, "\n= {name}").unwrap();
        }
    }
    fn row(&mut self) {
        if self.verbose {
            self.text.push(b'\n');
        }
    }
    fn done(&mut self) {
        write!(self.sums, ":{}", self.h).unwrap();
    }

    fn op(&mut self, op: &Op) {
        let (kind, ids) = match *op {
            Op::Fill { path, to_node, rule, paint, state } => {
                (1, vec![path.0, to_node.0, u32::from(rule == FillRule::EvenOdd), paint.0, state.0])
            }
            Op::Stroke { path, to_node, style, paint, state } => {
                (2, vec![path.0, to_node.0, style.0, paint.0, state.0])
            }
            Op::Shade { shading, to_node, state } => (3, vec![shading.0, to_node.0, state.0]),
            Op::Image { image, to_node, state } => (4, vec![image.0, to_node.0, state.0]),
            Op::Glyphs { run, state } => (5, vec![run.0, state.0]),
            Op::Child { node, to_node, state } => (6, vec![node.0, to_node.0, state.0]),
        };
        self.w(kind);
        for id in ids {
            self.w(u64::from(id));
        }
    }

    fn state(&mut self, x: &State) {
        self.w(x.clip.map_or(0, |c| u64::from(c.0) + 1));
        self.w(u64::from(blend_code(x.blend)));
        self.single(x.fill_alpha);
        self.single(x.stroke_alpha);
        let Some(m) = &x.soft_mask else {
            return self.w(0);
        };
        self.w(u64::from(m.node.0) + 1);
        self.matrix(m.to_node);
        let Some(p) = &m.params else {
            return self.w(0);
        };
        self.w(1);
        self.single(p.outside());
        self.rgb(p.seed(true));
        self.rgb(p.seed(false));
        let verbose = std::mem::replace(&mut self.verbose, false);
        for i in 0..4097 {
            let v = i as f32 / 4096.0;
            self.single(p.value([v; 3], 1.0));
            self.single(p.value([0.0; 3], v));
        }
        self.verbose = verbose;
        self.w(self.h);
    }

    fn colors(&mut self, x: &Shading, a: Point, b: Point) {
        let w = (b.x - a.x).abs() + (b.y - a.y).abs();
        let h = (b.y - a.y).abs() + (b.x - a.x).abs();
        for i in 0..15 {
            for j in 0..15 {
                let p = Point::new(
                    a.x.min(b.x) + w * (f64::from(i) / 7.0 - 0.5),
                    a.y.min(b.y) + h * (f64::from(j) / 7.0 - 0.5),
                );
                self.rgb(x.color_at(p));
            }
        }
    }

    fn shading(&mut self, x: &Shading) {
        self.rgb(x.background);
        self.rect(x.bbox);
        match &x.kind {
            ShadingKind::FunctionBased { domain, matrix, .. } => {
                self.w(1);
                domain.iter().for_each(|&v| self.real(v));
                self.matrix(*matrix);
                let from = matrix.apply(Point::new(domain[0], domain[2]));
                let to = matrix.apply(Point::new(domain[1], domain[3]));
                self.colors(x, from, to);
            }
            ShadingKind::Axial { coords, domain, extend, .. } => {
                self.w(2);
                coords.iter().chain(domain).for_each(|&v| self.real(v));
                extend.iter().for_each(|&v| self.flag(v));
                self.colors(x, Point::new(coords[0], coords[1]), Point::new(coords[2], coords[3]));
            }
            ShadingKind::Radial { coords, domain, extend, .. } => {
                self.w(3);
                coords.iter().chain(domain).for_each(|&v| self.real(v));
                extend.iter().for_each(|&v| self.flag(v));
                self.colors(x, Point::new(coords[0], coords[1]), Point::new(coords[3], coords[4]));
            }
            ShadingKind::LatticeMesh { columns, rows, vertices } => {
                self.w(4);
                self.w(u64::from(*columns));
                self.w(u64::from(*rows));
                self.w(match vertices {
                    MeshVertices::Decoded(_) => 0,
                    MeshVertices::Packed(_) => 1,
                    MeshVertices::Compact(_) => 2,
                });
                self.rect(vertices.bounds());
                let verbose = std::mem::replace(&mut self.verbose, false);
                for i in 0..vertices.len() {
                    let v = vertices.get(i);
                    self.single(v.x);
                    self.single(v.y);
                    self.w(u64::from(v.color[0]) | u64::from(v.color[1]) << 8 | u64::from(v.color[2]) << 16);
                }
                self.verbose = verbose;
                self.w(self.h);
            }
        }
    }

    fn predictor(&mut self, p: &Predictor) {
        self.flag(p.is_png());
        self.w(p.row_bytes() as u64);
        self.w(p.encoded_limit(1000003) as u64);
        let above: Vec<u8> = (0..64u32).map(|i| (i * 37 % 251) as u8).collect();
        for tag in 0..6 {
            let mut row: Vec<u8> = (0..64u32).map(|i| (i * 91 % 253) as u8).collect();
            let done = p.undo_row(tag, &mut row, Some(&above));
            self.flag(done.is_ok());
            self.bytes(&row);
        }
    }

    fn image(&mut self, x: &ImageSource) {
        self.w(u64::from(x.width));
        self.w(u64::from(x.height));
        self.flag(x.interpolate);
        match &x.data {
            ImageData::Rgb(rgb) => {
                self.w(1);
                self.bytes(rgb);
            }
            ImageData::Flate { source, range, predictor, cut } => {
                self.w(2);
                self.w(range.start as u64);
                self.w(range.end as u64);
                self.bytes(&source[range.clone()]);
                self.flag(predictor.is_some());
                if let Some(p) = predictor {
                    self.predictor(p);
                }
                self.flag(cut.is_set());
            }
            ImageData::Pending(_) => self.w(3),
            ImageData::Masked { rgb, alpha } => {
                self.w(4);
                self.bytes(rgb);
                self.w(u64::from(alpha.width));
                self.w(u64::from(alpha.height));
                self.flag(alpha.interpolate);
                self.flag(alpha.replaces_soft_mask);
                self.bytes(&alpha.data);
            }
        }
    }

    fn scene(&mut self, x: &Scene) {
        self.begin("nodos", x.nodes.len());
        self.w(u64::from(x.root.0));
        for n in &x.nodes {
            self.row();
            self.rect(n.bbox);
            self.w(n.group.map_or(0, |g| 1 + u64::from(g.isolated) + 2 * u64::from(g.knockout)));
            self.w(n.ops.len() as u64);
            for op in &n.ops {
                self.row();
                self.op(op);
            }
        }
        self.done();
        self.begin("trazados", x.paths.spans.len());
        for p in &x.paths.spans {
            self.row();
            for v in [p.verbs.start, p.verbs.end, p.points.start, p.points.end] {
                self.w(v as u64);
            }
        }
        self.done();
        self.begin("verbos", x.paths.verbs.len());
        for &v in &x.paths.verbs {
            self.w(u64::from(v));
        }
        self.done();
        self.begin("puntos", x.paths.points.len());
        for p in &x.paths.points {
            self.row();
            self.real(p.x);
            self.real(p.y);
        }
        self.done();
        self.begin("estados", x.states.len());
        for v in &x.states {
            self.row();
            self.state(v);
        }
        self.done();
        self.begin("recortes", x.clips.len());
        for c in &x.clips {
            self.row();
            self.w(c.parent.map_or(0, |p| u64::from(p.0) + 1));
            self.w(u64::from(c.path.0));
            self.matrix(c.to_node);
            self.flag(c.rule == FillRule::EvenOdd);
        }
        self.done();
        self.begin("sombreados", x.shadings.len());
        for v in &x.shadings {
            self.row();
            self.shading(v);
        }
        self.done();
        self.begin("imagenes", x.images.len());
        for v in &x.images {
            self.row();
            self.image(v);
        }
        self.done();
        self.begin("trazos", x.strokes.len());
        for v in &x.strokes {
            self.row();
            self.real(v.width);
            self.w(u64::from(line_cap_code(v.cap)));
            self.w(u64::from(line_join_code(v.join)));
            self.real(v.miter_limit);
            self.real(v.dash_phase);
            self.w(v.dash.len() as u64);
            v.dash.iter().for_each(|&d| self.real(d));
        }
        self.done();
        self.begin("matrices", x.matrices.len());
        for &m in &x.matrices {
            self.row();
            self.matrix(m);
        }
        self.done();
        self.begin("pinturas", x.paints.len());
        for p in &x.paints {
            self.row();
            match p {
                Paint::Rgb(rgb) => rgb.iter().for_each(|&v| self.single(v)),
                Paint::Tiling(t) => {
                    self.w(99);
                    self.w(u64::from(t.0));
                }
                Paint::Mark => self.w(98),
            }
        }
        self.done();
        self.begin("mosaicos", x.tilings.len());
        for t in &x.tilings {
            self.row();
            self.w(u64::from(t.cell.0));
            self.matrix(t.to_node);
            self.rect(Some(t.bbox));
            self.real(t.x_step);
            self.real(t.y_step);
        }
        self.done();
        self.begin("series", x.runs.len());
        for r in &x.runs {
            self.row();
            self.matrix(r.to_node);
            self.w(u64::from(r.paint.0));
            self.w(u64::from(r.glyphs.start));
            self.w(u64::from(r.glyphs.end));
        }
        self.done();
        self.begin("glifos", x.glyphs.len());
        for g in &x.glyphs {
            self.row();
            self.w(u64::from(g.glyph.0));
            self.single(g.x);
        }
        self.done();
        self.begin("danos", 1);
        self.flag(x.alpha_is_shape);
        self.w(u64::from(x.skipped));
        self.done();
    }
}

/// El dibujo sin los identificadores: cada uno se cambia por la huella de lo que nombra. Dos escenas con las tablas en
/// otro orden, o con entradas de más, dan lo mismo si pintan lo mismo.
struct Drawn<'a> {
    scene: &'a Scene,
    clips: Vec<u64>,
    nodes: Vec<Option<u64>>,
}

fn sum(f: impl FnOnce(&mut Sink)) -> u64 {
    let mut sink = Sink { h: 1, verbose: false, text: Vec::new(), sums: Vec::new() };
    f(&mut sink);
    sink.h
}

impl Drawn<'_> {
    fn path(&self, id: PathId) -> u64 {
        let store = &self.scene.paths;
        let span = &store.spans[id.index()];
        sum(|s| {
            s.bytes(&store.verbs[span.verbs.clone()]);
            for p in &store.points[span.points.clone()] {
                s.real(p.x);
                s.real(p.y);
            }
        })
    }
    fn state(&mut self, id: StateId) -> u64 {
        let mut plain = self.scene.states[id.index()].clone();
        let clip = plain.clip.take().map_or(0, |c| self.clips[c.index()]);
        let mask = plain.soft_mask.as_mut().map(|m| std::mem::replace(&mut m.node, NodeId(0)));
        let mask = mask.map_or(0, |n| self.node(n));
        sum(|s| {
            s.w(clip);
            s.w(mask);
            s.state(&plain);
        })
    }
    fn paint(&mut self, id: PaintId) -> u64 {
        match self.scene.paints[id.index()] {
            Paint::Rgb(rgb) => sum(|s| s.rgb(Some(rgb))),
            Paint::Mark => sum(|s| s.w(98)),
            Paint::Tiling(t) => {
                let t = self.scene.tilings[t.index()].clone();
                let cell = self.node(t.cell);
                sum(|s| {
                    s.w(cell);
                    s.matrix(t.to_node);
                    s.rect(Some(t.bbox));
                    s.real(t.x_step);
                    s.real(t.y_step);
                })
            }
        }
    }
    fn matrix(&self, id: MatrixId) -> u64 {
        sum(|s| s.matrix(self.scene.matrices[id.index()]))
    }
    fn op(&mut self, op: &Op) -> Vec<u64> {
        let scene = self.scene;
        match *op {
            Op::Fill { path, to_node, rule, paint, state } => {
                vec![1, self.path(path), self.matrix(to_node), u64::from(rule == FillRule::EvenOdd), self.paint(paint), self.state(state)]
            }
            Op::Stroke { path, to_node, style, paint, state } => {
                let v = &scene.strokes[style.index()];
                let style = sum(|s| {
                    s.w(u64::from(line_cap_code(v.cap)) << 8 | u64::from(line_join_code(v.join)));
                    [v.width, v.miter_limit, v.dash_phase].iter().chain(v.dash.iter()).for_each(|&d| s.real(d));
                });
                vec![2, self.path(path), self.matrix(to_node), style, self.paint(paint), self.state(state)]
            }
            Op::Shade { shading, to_node, state } => {
                vec![3, sum(|s| s.shading(&scene.shadings[shading.index()])), self.matrix(to_node), self.state(state)]
            }
            Op::Image { image, to_node, state } => {
                vec![4, sum(|s| s.image(&scene.images[image.index()])), self.matrix(to_node), self.state(state)]
            }
            Op::Glyphs { run, state } => {
                let run = &scene.runs[run.index()];
                let glyphs = sum(|s| {
                    for g in &scene.glyphs[run.glyphs.start as usize..run.glyphs.end as usize] {
                        s.w(u64::from(g.glyph.0));
                        s.single(g.x);
                    }
                });
                vec![5, sum(|s| s.matrix(run.to_node)), self.paint(run.paint), glyphs, self.state(state)]
            }
            Op::Child { node, to_node, state } => vec![6, self.node(node), self.matrix(to_node), self.state(state)],
        }
    }
    fn node(&mut self, id: NodeId) -> u64 {
        if let Some(h) = self.nodes[id.index()] {
            return h;
        }
        let n = &self.scene.nodes[id.index()];
        let mut s = Sink { h: 1, verbose: false, text: Vec::new(), sums: Vec::new() };
        s.rect(n.bbox);
        s.w(n.group.map_or(0, |g| 1 + u64::from(g.isolated) + 2 * u64::from(g.knockout)));
        for op in &n.ops {
            self.op(op).into_iter().for_each(|x| s.w(x));
        }
        self.nodes[id.index()] = Some(s.h);
        s.h
    }
}

fn drawn(scene: &Scene) -> u64 {
    let mut d = Drawn { scene, clips: Vec::new(), nodes: vec![None; scene.nodes.len()] };
    for c in &scene.clips {
        let parent = c.parent.map_or(0, |p| d.clips[p.index()]);
        let h = sum(|s| {
            s.w(parent);
            s.w(d.path(c.path));
            s.matrix(c.to_node);
            s.flag(c.rule == FillRule::EvenOdd);
        });
        d.clips.push(h);
    }
    d.node(scene.root)
}

/// `chunk` no nulo: siempre a trozos de ese tamaño, con los hilos de siempre, y delante va qué fue de ellos.
fn page(o: &mut Vec<u8>, tree: &PageTree, doc: &Document, number: u32, side: u32, mode: u8, chunk: usize) {
    write!(o, "p {number}").unwrap();
    let mut stats = None;
    let mut streamed = false;
    let built = tree.page(doc, number).and_then(|page| {
        streamed = crate::content::builder::Builder::new(doc).raw_flate_contents(&page).is_some();
        if chunk != 0 {
            let options = ParallelOptions { chunk_bytes: chunk, threads: crate::pool::thread_count() };
            return build_scene_with_options_stats(doc, &page, options).map(|(scene, s)| {
                stats = Some(s);
                scene
            });
        }
        match side {
            0 => build_scene(doc, &page),
            _ => build_scene_for(doc, &page, &View::new(&page, side)),
        }
    });
    if let Some(s) = stats {
        write!(o, " trozos={}/{}/{}", s.chunks, s.accepted_first, s.redone).unwrap();
    }
    if mode == b'e' && streamed {
        write!(o, " flujo").unwrap();
    }
    match built {
        Err(e) => write!(o, " E {e}").unwrap(),
        Ok(scene) if mode == b'q' => write!(o, " {}", scene.nodes.len()).unwrap(),
        Ok(scene) if mode == b'e' => write!(o, " {}", drawn(&scene)).unwrap(),
        Ok(scene) => {
            let mut sink = Sink { h: 1, verbose: mode == b'v', text: Vec::new(), sums: Vec::new() };
            sink.scene(&scene);
            o.extend(sink.sums);
            o.extend(sink.text);
            for line in scene.warnings() {
                write!(o, "\n! {line}").unwrap();
            }
            // Cuántas marcas de piezas omitidas se han pintado de gris, y si queda alguna por decidir.
            let gray = scene.paints.iter().filter(|p| **p == Paint::Rgb([0.75; 3])).count();
            let left = scene.paints.iter().filter(|p| matches!(p, Paint::Mark)).count();
            if gray + left > 0 {
                write!(o, "\n~ marcas={gray}/{left}").unwrap();
            }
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

fn case(o: &mut Vec<u8>, line: &str) {
    let mut fields = line.split('\t');
    let path = fields.next().unwrap();
    let side: u32 = fields.next().unwrap().parse().unwrap();
    let mode = fields.next().unwrap().as_bytes()[0];
    let ranges = fields.next().unwrap();
    let chunk: usize = fields.next().map_or(0, |x| x.parse().unwrap());
    let doc = match Document::open(Path::new(path)) {
        Ok(doc) => doc,
        Err(e) => return writeln!(o, "open E {e}").unwrap(),
    };
    let tree = match PageTree::open(&doc) {
        Ok(tree) => tree,
        Err(e) => return writeln!(o, "tree E {e}").unwrap(),
    };
    for range in ranges.split(' ').filter(|r| !r.is_empty()) {
        let (first, last) = range.split_once('-').unwrap_or((range, range));
        for number in first.parse::<u32>().unwrap()..=last.parse::<u32>().unwrap().min(tree.len()) {
            let mut one = Vec::new();
            let run = catch_unwind(AssertUnwindSafe(|| page(&mut one, &tree, &doc, number, side, mode, chunk)));
            match run {
                Ok(()) => o.extend(one),
                Err(_) => writeln!(o, "p {number} PANIC").unwrap(),
            }
            flush(o);
        }
    }
}

pub fn main() {
    let path = std::env::args().nth(1).expect("falta el fichero de casos");
    let text = std::fs::read_to_string(path).unwrap();
    if std::env::args().nth(2).is_some_and(|a| a == "dibujo") {
        return super::dibujo_compare::main(&text);
    }
    let mut o = Vec::new();
    for (k, line) in text.lines().filter(|l| !l.is_empty()).enumerate() {
        writeln!(o, "# {k}").unwrap();
        flush(&mut o);
        case(&mut o, line);
        flush(&mut o);
    }
}
