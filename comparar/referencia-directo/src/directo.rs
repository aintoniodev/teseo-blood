//! `referencia-directo CASOS`: la misma salida que `comparar directo CASOS`, sacada de la versión en Rust. El formato de los
//! casos está en `comparar/directo.blood`. Un caso que aborta da `PANIC`.
//!
//! `referencia-directo extraer LISTA CARPETA MÁXIMO`: el contenido descomprimido de las `MÁXIMO` primeras páginas de cada PDF
//! de la lista, en `CARPETA/i_página`, un archivo por página, si se puede leer.
use super::deliver::Tail;
use super::res::Resources;
use super::session::Session;
use super::{DirectEnd, DirectSource, stream_direct, stream_direct_serial};
use crate::content::builder::Builder;
use crate::content::parallel::OutputChunk;
use crate::content::parallel::render::{OpenPath, last_stream_phases, new_scene_pool, reset_phases, return_scene};
use crate::content::state::{ColorSpace, ColorValue, DeviceSpace, GraphicsState, line_cap_code, line_join_code};
use crate::document::Document;
use crate::geom::Matrix;
use crate::pages::PageTree;
use crate::render::fast::font_glyphs::FontStore;
use crate::scene::*;
use std::cell::RefCell;
use std::io::Write;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;
use std::sync::Arc;

struct Sink {
    h: u64,
    verbose: bool,
    out: Vec<u8>,
}

impl Sink {
    fn w(&mut self, x: u64) {
        let h = (self.h ^ x).wrapping_mul(0x9e3779b97f4a7c15);
        self.h = h ^ (h >> 29);
        if self.verbose {
            write!(self.out, " {x}").unwrap();
        }
    }
    fn real(&mut self, x: f64) {
        self.w(if x.is_nan() { 0x7ff8000000000000 } else { x.to_bits() });
    }
    fn single(&mut self, x: f32) {
        self.w(if x.is_nan() { 0x7fc00000 } else { u64::from(x.to_bits()) });
    }
    fn matrix(&mut self, m: Matrix) {
        for x in [m.a, m.b, m.c, m.d, m.e, m.f] {
            self.real(x);
        }
    }
    /// Un resumen aparte de unos bytes.
    fn bytes(&mut self, xs: &[u8]) {
        let mut h = Sink { h: 7, verbose: false, out: Vec::new() };
        h.w(xs.len() as u64);
        for &x in xs {
            h.w(u64::from(x));
        }
        self.w(h.h);
    }
    /// Una tabla de `n` valores: su nombre, cuántos y su huella.
    fn table(&mut self, name: &str, n: usize, fill: impl FnOnce(&mut Sink)) {
        self.h = 1;
        write!(self.out, "\n {name}={n}").unwrap();
        fill(self);
        write!(self.out, ":{}", self.h).unwrap();
    }
}

fn state_line(s: &mut Sink, state: &GraphicsState) {
    s.matrix(state.ctm);
    s.real(state.line_width);
    s.w(u64::from(line_cap_code(state.line_cap)));
    s.w(u64::from(line_join_code(state.line_join)));
    s.real(state.miter_limit);
    s.w(state.dash.len() as u64);
    for &d in state.dash.iter() {
        s.real(d);
    }
    s.real(state.dash_phase);
    for (space, color) in [(&state.fill_space, state.fill_color), (&state.stroke_space, state.stroke_color)] {
        s.w(match space {
            ColorSpace::Device(DeviceSpace::Gray) => 1,
            ColorSpace::Device(DeviceSpace::Rgb) => 2,
            ColorSpace::Device(DeviceSpace::Cmyk) => 3,
            _ => 9,
        });
        match color {
            ColorValue::Rgb(rgb) => rgb.iter().for_each(|&v| s.single(v)),
            _ => s.w(99),
        }
    }
    for v in [state.char_spacing, state.word_spacing, state.horizontal_scale, state.leading, state.font_size] {
        s.real(v);
    }
    s.w(state.render_mode as u64);
    s.real(state.rise);
    s.matrix(state.text_matrix);
    s.matrix(state.text_line_matrix);
    s.single(state.fill_alpha);
    s.single(state.stroke_alpha);
    s.w(u64::from(state.clip.is_some()) + 2 * u64::from(state.soft_mask.is_some()));
}

#[derive(Default)]
struct Noted {
    state: Option<GraphicsState>,
    saved: usize,
    font: Option<Vec<u8>>,
    names: Vec<Vec<u8>>,
}

thread_local! {
    static NOTED: RefCell<Noted> = RefCell::default();
}

/// Lo llama la entrega antes de dar cada bloque.
pub(super) fn note_state(res: &Resources<'_>, session: &Session) {
    NOTED.with(|n| {
        let mut n = n.borrow_mut();
        n.state = Some(session.state.clone());
        n.saved = session.saved.len();
        n.font = session.state.font.and_then(|id| res.font_name(id));
        n.names.clear();
        while let Some(name) = res.font_name(crate::content::state::FontDefId(n.names.len() as u32)) {
            n.names.push(name);
        }
    });
}

fn path(s: &mut Sink, verbs: &[u8], points: &[crate::geom::Point]) {
    s.bytes(verbs);
    s.w(points.len() as u64);
    for p in points {
        s.real(p.x);
        s.real(p.y);
    }
}

fn stroke(s: &mut Sink, v: &StrokeStyle) {
    s.real(v.width);
    s.w(u64::from(line_cap_code(v.cap)));
    s.w(u64::from(line_join_code(v.join)));
    s.real(v.miter_limit);
    s.real(v.dash_phase);
    s.w(v.dash.len() as u64);
    v.dash.iter().for_each(|&d| s.real(d));
}

fn glyph(s: &mut Sink, g: &RunGlyph, sums: &[u64]) {
    if g.glyph.0 >= 1 << 30 {
        let id = g.glyph.0 - (1 << 30);
        s.w(sums[id as usize / 256]);
        s.w(u64::from(id % 256));
    } else {
        s.w(u64::from(g.glyph.0));
    }
    s.single(g.x);
}

/// La huella acumulada de lo que se dibuja, con cada operación por sus valores: no depende de los cortes ni de lo repetido.
struct Trace {
    ops: usize,
    sum: Sink,
}

impl Trace {
    fn path(&mut self, c: &OutputChunk, id: PathId) {
        match &c.path_override {
            Some((over, data)) if *over == id => path(&mut self.sum, &data.verbs, &data.points),
            _ => {
                let p = &c.scene.paths.spans[id.0 as usize];
                path(&mut self.sum, &c.scene.paths.verbs[p.verbs.clone()], &c.scene.paths.points[p.points.clone()]);
            }
        }
    }
    /// Un color igual a otro ya visto toma el suyo, y `-0` es igual a `0`: cuál queda depende de lo que se repita.
    fn paint(&mut self, p: &Paint) {
        match p {
            Paint::Rgb(rgb) => rgb.iter().for_each(|&v| self.sum.single(if v == 0.0 { 0.0 } else { v })),
            _ => self.sum.w(99),
        }
    }
    fn add(&mut self, out: &mut Vec<u8>, c: &OutputChunk) {
        let x = &c.scene;
        let sums = name_sums();
        let plain = |id: StateId| u64::from(x.states[id.0 as usize] == State::default());
        write!(out, "\n pasos=").unwrap();
        for op in &c.ops {
            match *op {
                Op::Fill { path, to_node, rule, paint, state } => {
                    self.sum.w(if rule == FillRule::EvenOdd { 2 } else { 1 });
                    self.path(c, path);
                    self.sum.matrix(x.matrices[to_node.0 as usize]);
                    self.paint(&x.paints[paint.0 as usize]);
                    self.sum.w(plain(state));
                }
                Op::Stroke { path, to_node, style, paint, state } => {
                    self.sum.w(3);
                    self.path(c, path);
                    self.sum.matrix(x.matrices[to_node.0 as usize]);
                    stroke(&mut self.sum, &x.strokes[style.0 as usize]);
                    self.paint(&x.paints[paint.0 as usize]);
                    self.sum.w(plain(state));
                }
                Op::Glyphs { run, state } => {
                    let r = &x.runs[run.0 as usize];
                    self.sum.w(5);
                    self.sum.matrix(r.to_node);
                    self.paint(&x.paints[r.paint.0 as usize]);
                    self.sum.w(u64::from(r.glyphs.end - r.glyphs.start));
                    for g in &x.glyphs[r.glyphs.start as usize..r.glyphs.end as usize] {
                        glyph(&mut self.sum, g, &sums);
                    }
                    self.sum.w(plain(state));
                }
                _ => self.sum.w(9),
            }
            self.ops += 1;
            if self.ops % 32 == 0 {
                write!(out, "{}/{},", self.ops, self.sum.h).unwrap();
            }
        }
        write!(out, "{}/{},", self.ops, self.sum.h).unwrap();
    }
}

fn name_sums() -> Vec<u64> {
    NOTED.with(|n| {
        n.borrow().names.iter().map(|name| {
            let mut h = Sink { h: 1, verbose: false, out: Vec::new() };
            h.bytes(name);
            h.h
        }).collect()
    })
}

fn chunk(s: &mut Sink, index: usize, c: &OutputChunk, open: &OpenPath<'_>, trace: &mut Trace) {
    write!(s.out, "c {index}").unwrap();
    let x = &c.scene;
    s.table("ops", c.ops.len(), |s| {
        for op in &c.ops {
            let ids: [u32; 6] = match *op {
                Op::Fill { path, to_node, rule, paint, state } => {
                    [1, path.0, to_node.0, u32::from(rule == FillRule::EvenOdd), paint.0, state.0]
                }
                Op::Stroke { path, to_node, style, paint, state } => [2, path.0, to_node.0, style.0, paint.0, state.0],
                Op::Glyphs { run, state } => [5, run.0, state.0, 0, 0, 0],
                _ => [9; 6],
            };
            ids.iter().for_each(|&v| s.w(u64::from(v)));
        }
    });
    s.table("trazados", x.paths.spans.len(), |s| {
        for p in &x.paths.spans {
            s.w(p.verbs.start as u64);
            s.w(p.verbs.end as u64);
            s.w(p.points.start as u64);
            s.w(p.points.end as u64);
        }
    });
    s.table("verbos", x.paths.verbs.len(), |s| x.paths.verbs.iter().for_each(|&v| s.w(u64::from(v))));
    s.table("puntos", x.paths.points.len(), |s| {
        for p in &x.paths.points {
            s.real(p.x);
            s.real(p.y);
        }
    });
    s.table("matrices", x.matrices.len(), |s| x.matrices.iter().for_each(|&m| s.matrix(m)));
    s.table("pinturas", x.paints.len(), |s| {
        for p in &x.paints {
            match p {
                Paint::Rgb(rgb) => rgb.iter().for_each(|&v| s.single(v)),
                _ => s.w(99),
            }
        }
    });
    s.table("trazos", x.strokes.len(), |s| {
        for v in &x.strokes {
            stroke(s, v);
        }
    });
    s.table("series", x.runs.len(), |s| {
        for r in &x.runs {
            s.matrix(r.to_node);
            s.w(u64::from(r.paint.0));
            s.w(u64::from(r.glyphs.start));
            s.w(u64::from(r.glyphs.end));
        }
    });
    NOTED.with(|n| {
        let n = n.borrow();
        // Las fuentes se numeran según las pide cada hilo: un glifo suyo se nombra por la fuente y el código.
        let sums = name_sums();
        trace.add(&mut s.out, c);
        s.table("glifos", x.glyphs.len(), |s| x.glyphs.iter().for_each(|g| glyph(s, g, &sums)));
        s.table("otros", x.states.len(), |s| {
            s.w((x.clips.len() + x.shadings.len() + x.images.len() + x.tilings.len()) as u64);
            s.w(x.nodes.len() as u64);
            for v in &x.states {
                s.w(u64::from(*v == State::default()));
            }
        });
        s.table("unido", c.path_override.iter().count(), |s| {
            if let Some((id, data)) = &c.path_override {
                s.w(u64::from(id.0));
                path(s, &data.verbs, &data.points);
            }
        });
        s.table("abierto", open.builder.verbs.len(), |s| {
            s.w(u64::from(open.open) + 2 * u64::from(open.reset));
            s.matrix(open.ctm);
            path(s, &open.builder.verbs, &open.builder.points);
        });
        s.table("estado", n.saved, |s| {
            state_line(s, n.state.as_ref().unwrap());
            s.bytes(n.font.as_deref().unwrap_or(b"-"));
        });
    });
}

/// Quita del principio del trazado abierto los subtrazados completos, como quien dibuja.
fn trim(b: &mut PathBuilder) {
    let Some(at) = b.verbs.iter().rposition(|&v| v == VERB_MOVE) else {
        return;
    };
    let points: usize = b.verbs[..at].iter().map(|&v| match v {
        VERB_CUBIC => 3,
        VERB_CLOSE => 0,
        _ => 1,
    }).sum();
    b.verbs.drain(..at);
    b.points.drain(..points);
}

fn flush(o: &mut Vec<u8>) {
    let mut out = std::io::stdout().lock();
    out.write_all(o).unwrap();
    out.flush().unwrap();
    o.clear();
}

fn case(line: &str) {
    let f: Vec<&str> = line.split('\t').collect();
    let number = |i: usize| f[i].parse::<usize>().unwrap();
    let doc = Document::open(Path::new(f[0])).unwrap();
    let tree = PageTree::open(&doc).unwrap();
    let page = tree.page(&doc, number(1) as u32).unwrap();
    let file = if f[2] == "-" { Vec::new() } else { std::fs::read(f[2]).unwrap() };
    let builder = Builder::new(&doc);
    let raws: Vec<&[u8]> = if f[2] == "-" {
        builder.raw_flate_contents(&page).expect("sin contenido en flujo")
    } else {
        let mut rest = &file[..];
        let mut raws = Vec::new();
        while !rest.is_empty() {
            let (head, tail) = rest.split_at(4);
            let (raw, tail) = tail.split_at(u32::from_le_bytes(head.try_into().unwrap()) as usize);
            raws.push(raw);
            rest = tail;
        }
        raws
    };
    let (threads, mode, stop, trims) = (number(5), f[6].as_bytes()[0], number(7), f[8] == "r");
    let pool = new_scene_pool();
    let fonts = Arc::new(FontStore::default());
    let source = DirectSource { doc: &doc, page: &page, raws: &raws, fonts: &fonts, block: number(3), tail_after: number(4), measure: &NoMeasure };
    reset_phases();
    let mut count = 0usize;
    let mut total = 0usize;
    let mut trace = Trace { ops: 0, sum: Sink { h: 1, verbose: false, out: Vec::new() } };
    let on_chunk = |c: OutputChunk, open: OpenPath<'_>| {
        if mode == b'q' {
            total += c.ops.len();
        } else {
            let mut s = Sink { h: 1, verbose: mode == b'v', out: Vec::new() };
            chunk(&mut s, count, &c, &open, &mut trace);
            s.out.push(b'\n');
            flush(&mut s.out);
        }
        count += 1;
        if trims || mode == b'q' {
            trim(open.builder);
        }
        return_scene(&pool, c.scene);
        count != stop
    };
    let (end, tail): (DirectEnd, Option<Tail>) =
        if threads == 0 { stream_direct_serial(source, &pool, on_chunk) } else { stream_direct(source, threads, &pool, on_chunk) };
    let mut s = Sink { h: 1, verbose: mode == b'v', out: Vec::new() };
    write!(s.out, "fin {end:?} {count} {total} repetidos={}", last_stream_phases().redone).unwrap();
    s.table("final", tail.iter().map(|t| t.bytes.len()).sum(), |s| {
        if let Some(t) = &tail {
            s.bytes(&t.bytes);
            state_line(s, &t.state);
            assert!(t.state.font.is_none());
            s.w(u64::from(t.font.is_some()));
            s.bytes(t.font.as_deref().unwrap_or(b""));
        }
    });
    s.out.push(b'\n');
    flush(&mut s.out);
}

fn extract(list: &str, folder: &str, most: u32) {
    for (i, path) in std::fs::read_to_string(list).unwrap().lines().enumerate() {
        let _ = catch_unwind(AssertUnwindSafe(|| {
            let Ok(doc) = Document::open(Path::new(path)) else { return };
            let Ok(tree) = PageTree::open(&doc) else { return };
            for number in 1..=tree.len().min(most) {
                let Ok(page) = tree.page(&doc, number) else { continue };
                let Ok(chunks) = Builder::new(&doc).load_content_chunks(&page) else { continue };
                std::fs::write(format!("{folder}/{i}_{number}"), chunks.join(&b"\n"[..])).unwrap();
            }
        }));
    }
}

pub(crate) fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args[1] == "extraer" {
        return extract(&args[2], &args[3], args[4].parse().unwrap());
    }
    let text = std::fs::read_to_string(&args[1]).unwrap();
    for (k, line) in text.lines().filter(|l| !l.is_empty()).enumerate() {
        let mut o = format!("# {k}\n").into_bytes();
        flush(&mut o);
        if catch_unwind(AssertUnwindSafe(|| case(line))).is_err() {
            flush(&mut b"PANIC\n".to_vec());
        }
    }
}

/// Lo que se prepara al interpretar lo compara `flujo`: aquí nadie lo pide.
struct NoMeasure;

impl super::Measure for NoMeasure {
    fn measure(&self, _scene: &Scene, _ops: &[Op], _prior: Option<PathId>) -> Option<crate::render::fast::Measured> {
        None
    }
}
