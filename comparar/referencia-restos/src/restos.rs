//! Lo que `fastr` ganó con las piezas que solo cambian la velocidad, función a función. `referencia-restos CASOS ENTRADAS
//! RESPUESTAS` lee un caso por línea y deja en `ENTRADAS` lo que ha de leer `comparar restos` y en `RESPUESTAS` lo que
//! contesta Rust. Cada registro es `u64` de longitud y sus bytes; el primer byte de una entrada dice su clase. Un caso en
//! el que Rust entra en pánico o no llega a preparar deja los dos vacíos.
//!
//! Casos, separados por tabuladores: `spill SEMILLA`, `box SEMILLA`, `adaptive SEMILLA`, `fonts RUTA`, `winansi`,
//! `timed` seguido de un caso de `referencia-fastr`.

#[path = "../../referencia-fastr/src/dump.rs"]
mod dump;
#[path = "../../referencia-fastr/src/fold.rs"]
mod fold;
#[path = "../../referencia-fastr/src/limits.rs"]
mod limits;
#[path = "../../referencia-fastr/src/gen.rs"]
mod gen_scene;

use super::font_glyphs::{FONT_GLYPH_BASE, FontStore};
use super::glyphs::{GlyphAreaInfo, GlyphBBoxes, GlyphCache, GlyphKey};
use super::rect_stroke::{Corner, GridSpill, RectStroke};
use super::{adaptive, bbox, plan, stream_image};
use crate::geom::{Matrix, Point};
use crate::render::Options;
use crate::scene::*;
use crate::syntax::{Obj, ObjRef};
use crate::view::View;
use dump::Out;
use std::fmt::Write as _;
use std::io::{BufWriter, Write};
use std::time::Duration;

struct Rng(u64);

impl Rng {
    fn new(seed: u64) -> Self {
        let mut r = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
        for _ in 0..8 {
            r.next();
        }
        r
    }
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
    fn chance(&mut self, percent: u64) -> bool {
        self.below(100) < percent
    }
}

fn fnv(h: &mut u64, bytes: &[u8]) {
    for &b in bytes {
        *h = (*h ^ u64::from(b)).wrapping_mul(0x0100_0000_01b3);
    }
}

const SEED: u64 = 0xcbf2_9ce4_8422_2325;

fn scene_dump(scene: &Scene, view: &View) -> Result<Vec<u8>, String> {
    let ready = dump::materialized(scene)?;
    let mut out = Out(Vec::new());
    dump::scene(&mut out, &ready, view, 1, 0);
    if out.0.len() > 1 << 27 {
        return Err("volcado de más de 128 MiB".into());
    }
    Ok(out.0)
}

fn payload(kind: u8, scene: &[u8], extra: &[u64]) -> Vec<u8> {
    let mut out = vec![kind];
    out.extend_from_slice(&(scene.len() as u64).to_le_bytes());
    out.extend_from_slice(scene);
    for x in extra {
        out.extend_from_slice(&x.to_le_bytes());
    }
    out
}

// --- Rejillas leídas por partes ---

/// Una rejilla de rectángulos, a veces estropeada.
fn grid_path(r: &mut Rng, width: f64, height: f64) -> PathData {
    let mut b = PathBuilder::new();
    // Alguna con más rectángulos que un trozo de `GridSpill`.
    let huge = r.chance(3);
    let rows = if huge { 200 } else { 1 + r.below(12) };
    let cols = if huge { 200 + r.below(30) } else { 1 + r.below(12) };
    let broken = r.chance(25);
    let down = r.chance(50);
    let cell_w = if r.chance(20) { width * 1.5 / cols as f64 } else { width / cols as f64 };
    let cell_h = if r.chance(20) { height * 1.5 / rows as f64 } else { height / rows as f64 };
    let shift_x = if r.chance(20) { -(r.below(200) as f64) } else { r.below(8) as f64 * 0.25 };
    let shift_y = if r.chance(20) { -(r.below(200) as f64) } else { r.below(8) as f64 * 0.25 };
    for i in 0..rows {
        let row = if down { i } else { rows - 1 - i };
        let back = r.chance(30);
        for j in 0..cols {
            let col = if back { cols - 1 - j } else { j };
            let x0 = shift_x + col as f64 * cell_w;
            let y0 = shift_y + row as f64 * cell_h;
            let mut x1 = x0 + cell_w * 0.75;
            let y1 = y0 + cell_h * 0.75;
            let mut corners = vec![(x0, y0), (x1, y0), (x1, y1), (x0, y1)];
            if broken && r.chance(if huge { 0 } else { 4 }) {
                match r.below(6) {
                    0 => x1 = x0,
                    1 => corners[1].1 += 1.0,
                    2 => {
                        corners.pop();
                    }
                    3 => corners = vec![(x0 - cell_w, y0), (x1, y0), (x1, y1), (x0 - cell_w, y1)],
                    4 => corners = vec![(x0, y0), (f64::NAN, y0), (f64::NAN, y1), (x0, y1)],
                    _ => corners.push((x0 + 0.5, y0 + 0.5)),
                }
                let _ = x1;
            }
            if r.chance(10) {
                // Un vértice en mitad del lado de arriba y la vuelta explícita.
                corners.insert(1, ((corners[0].0 + corners[1].0) / 2.0, corners[0].1));
            }
            if r.chance(30) {
                let k = r.below(corners.len() as u64) as usize;
                corners.rotate_left(k);
            }
            if r.chance(30) {
                corners.reverse();
            }
            b.move_to(Point::new(corners[0].0, corners[0].1));
            for &(x, y) in &corners[1..] {
                b.line_to(Point::new(x, y));
            }
            if r.chance(10) {
                b.line_to(Point::new(corners[0].0, corners[0].1));
            }
            if broken && r.chance(if huge { 0 } else { 2 }) {
                if r.chance(50) {
                    continue;
                }
                b.cubic_to(Point::new(1.0, 1.0), Point::new(2.0, 2.0), Point::new(corners[0].0, corners[0].1));
            }
            b.close();
        }
    }
    b.finish()
}

fn describe(out: &mut String, stroke: Option<&RectStroke>, band_count: usize) {
    let Some(stroke) = stroke else {
        out.push_str("N\n");
        return;
    };
    let corner = match stroke.corner {
        Corner::Miter => 0,
        Corner::Round => 1,
        Corner::Bevel => 2,
    };
    write!(out, "S {} {corner}", stroke.half_width.to_bits()).unwrap();
    for band in 0..band_count {
        let (mut n, mut h) = (0u64, SEED);
        stroke.for_each_rect(band, |rect| {
            n += 1;
            for v in [rect.x0, rect.y0, rect.x1, rect.y1] {
                fnv(&mut h, &v.to_bits().to_le_bytes());
            }
        });
        write!(out, " {n}:{h:x}").unwrap();
    }
    out.push('\n');
}

fn spill_case(seed: u64) -> Result<(Vec<u8>, Vec<u8>), String> {
    let mut r = Rng::new(seed);
    let width = 1 + r.below(300) as u32;
    let height = 1 + r.below(300) as u32;
    let band_height = [1u64, 2, 4, 16, 32][r.below(5) as usize];
    let scale = [1.0, 0.5, 2.0, 0.37, 1.25, 8.0][r.below(6) as usize];
    let mut m = Matrix::new(scale, 0.0, 0.0, scale, 0.0, 0.0);
    if r.chance(40) {
        m.a = -m.a;
    }
    if r.chance(40) {
        m.d = -m.d;
    }
    m.e = r.below(64) as f64 * 0.125 + if m.a < 0.0 { f64::from(width) } else { 0.0 };
    m.f = r.below(64) as f64 * 0.125 + if m.d < 0.0 { f64::from(height) } else { 0.0 };
    if r.chance(5) {
        m.d *= 1.5;
    }
    if r.chance(5) {
        m.b = 0.25;
    }
    let whole = grid_path(&mut r, f64::from(width) / scale, f64::from(height) / scale);
    let style = StrokeStyle {
        width: [0.0, 0.1, 1.0, 2.5, 0.01, 7.0][r.below(6) as usize],
        cap: LineCap::Butt,
        join: [LineJoin::Miter, LineJoin::Round, LineJoin::Bevel][r.below(3) as usize],
        miter_limit: if r.chance(20) { 1.0 } else { 10.0 },
        dash: if r.chance(3) { vec![1.0, 2.0] } else { Vec::new() },
        dash_phase: 0.0,
    };
    let mut scene = Scene::new();
    scene.nodes.clear();
    scene.matrices.clear();
    scene.matrices.push(Matrix::new(1.0, 0.0, 0.0, 1.0, 0.0, 0.0));
    let path = scene.add_path(whole.clone());
    let op = Op::Stroke {
        path,
        to_node: MatrixId(0),
        style: scene.add_stroke(style),
        paint: scene.add_paint(Paint::Rgb([0.0; 3])),
        state: scene.add_state(State::default()),
    };
    let root = scene.add_node(Node { bbox: None, group: None, ops: vec![op.clone()] });
    scene.root = root;
    let view = View { width, height, page_to_pixel: m };
    // Por dónde se corta: un verbo cualquiera.
    let split = r.below(whole.verbs.len() as u64 + 1);
    let other_matrix = r.chance(5);
    let points_before = whole.verbs[..split as usize].iter().map(|&v| match v {
        VERB_CLOSE => 0,
        VERB_CUBIC => 3,
        _ => 1,
    });
    let cut: usize = points_before.sum();
    let band_count = (height as usize).div_ceil(band_height as usize);
    let mut out = String::new();
    let full = plan::build_rect_stroke(&scene, &op, &m, false, false, band_count, band_height as usize, width, height, None);
    describe(&mut out, full.as_deref(), band_count);
    let mut spill_matrix = m;
    if other_matrix {
        spill_matrix.e += 1.0;
    }
    let mut spill = GridSpill::new(&spill_matrix);
    let rest = PathData { verbs: whole.verbs[split as usize..].to_vec(), points: whole.points[cut..].to_vec() };
    if spill.feed(&whole.verbs[..split as usize], &whole.points[..cut]).is_none() {
        out.push_str("F\n");
    } else {
        let done = plan::build_spilled_rect_stroke(&scene, &op, &m, spill, &rest, band_count, band_height as usize, width, height);
        describe(&mut out, done.as_deref(), band_count);
    }
    let replaced = plan::build_rect_stroke(&scene, &op, &m, false, false, band_count, band_height as usize, width, height, Some(&rest));
    describe(&mut out, replaced.as_deref(), band_count);
    let dumped = scene_dump(&scene, &view)?;
    Ok((payload(b'S', &dumped, &[band_height, split, u64::from(other_matrix)]), out.into_bytes()))
}

// --- Cajas sueltas ---

fn box_case(seed: u64) -> Result<(Vec<u8>, Vec<u8>), String> {
    let mut r = Rng::new(seed);
    let case = if r.chance(50) { gen_scene::wide(seed) } else { gen_scene::generated(seed) };
    let mut scene = case.scene;
    let view = case.view;
    let ops = scene.nodes.get(scene.root.index()).ok_or("sin raíz")?.ops.clone();
    // El trazado que se sustituye es el de alguna operación de la raíz, y lo sustituye otro nuevo.
    let paths: Vec<PathId> = ops
        .iter()
        .filter_map(|op| match *op {
            Op::Fill { path, .. } | Op::Stroke { path, .. } => Some(path),
            _ => None,
        })
        .collect();
    let id = if paths.is_empty() { PathId(0) } else { paths[r.below(paths.len() as u64) as usize] };
    let mut b = PathBuilder::new();
    if !r.chance(10) {
        let at = |r: &mut Rng| r.below(4000) as f64 * 0.125 - 100.0;
        b.move_to(Point::new(at(&mut r), at(&mut r)));
        for _ in 0..r.below(5) {
            b.line_to(Point::new(at(&mut r), at(&mut r)));
        }
    }
    let data = b.finish();
    let replacement = scene.add_path(data.clone());
    let glyphs = GlyphBBoxes::from_scene(&scene, false).map_err(|e| e.to_string())?;
    let mut out = String::new();
    for op in &ops {
        for over in [None, Some((id, &data))] {
            let b = bbox::simple_op_box(&glyphs, &scene, op, &view, over);
            write!(out, "{} {} {} {} / ", b.x0, b.y0, b.x1, b.y1).unwrap();
        }
        out.push('\n');
    }
    let dumped = scene_dump(&scene, &view)?;
    Ok((payload(b'B', &dumped, &[u64::from(id.0), u64::from(replacement.0)]), out.into_bytes()))
}

// --- Un hilo o varios ---

fn adaptive_case(seed: u64) -> (Vec<u8>, Vec<u8>) {
    let mut r = Rng::new(seed);
    let mut input = vec![b'A'];
    let mut out = String::new();
    let base = 1 + r.below(1 << 20);
    for i in 0..3000 {
        let kind = u8::from(i > 1 && r.chance(60));
        let serial = r.chance(50);
        let ns = match r.below(12) {
            0 => 0,
            1 => u64::MAX - r.below(4),
            2 => r.next(),
            _ => base + r.below(64),
        };
        // Al principio, solo medidas pequeñas y parecidas, para que las dos formas se disputen.
        let ns = if i < 2000 { base + ns % 64 } else { ns };
        input.push(kind);
        input.push(u8::from(serial));
        input.extend_from_slice(&ns.to_le_bytes());
        if kind == 1 {
            out.push(if adaptive::choose_serial() { '1' } else { '0' });
        } else {
            adaptive::record(serial, Duration::from_nanos(ns));
        }
    }
    (input, out.into_bytes())
}

// --- Fuentes del PDF ---

fn area_line(out: &mut String, area: Option<&GlyphAreaInfo>) {
    let Some(a) = area else {
        out.push_str(" -");
        return;
    };
    let mut h = SEED;
    for v in a.cells8.iter().chain(&a.cells4).chain(&a.cells2) {
        fnv(&mut h, &v.to_bits().to_le_bytes());
    }
    let b = a.bbox;
    write!(out, " {} {} {} {} {} {h:x}", a.area_em.to_bits(), b.x0().to_bits(), b.y0().to_bits(), b.x1().to_bits(), b.y1().to_bits()).unwrap();
}

fn edges_line(out: &mut String, cache: &mut GlyphCache, id: GlyphId) {
    let m = Matrix::new(12.5, 1.0, -0.5, -11.0, 0.0, 0.0);
    match cache.get(GlyphKey::new(id, &m)) {
        Ok(found) => {
            let mut h = SEED;
            for l in &found.edges {
                for v in [l.x0, l.y0, l.x1, l.y1] {
                    fnv(&mut h, &v.to_bits().to_le_bytes());
                }
            }
            write!(out, " e {} {h:x}", found.edges.len()).unwrap();
            if let Some(b) = found.bbox {
                write!(out, " {} {} {} {}", b.x0().to_bits(), b.y0().to_bits(), b.x1().to_bits(), b.y1().to_bits()).unwrap();
            }
        }
        Err(e) => write!(out, " {e}").unwrap(),
    }
}

fn is_font(d: &crate::syntax::Dict) -> bool {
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

fn find(x: &Obj, depth: usize, out: &mut Vec<crate::syntax::Dict>) {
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
        Obj::Dict(d) => (**d).clone(),
        Obj::Stream(s) => s.dict.clone(),
        _ => return,
    };
    if is_font(&dict) {
        out.push(dict.clone());
    }
    for (_, v) in dict.iter() {
        find(v, depth + 1, out);
    }
}

fn fonts_case(path: &str) -> Result<(Vec<u8>, Vec<u8>), String> {
    let mut input = vec![b'F'];
    input.extend_from_slice(path.as_bytes());
    let doc = crate::document::Document::open(std::path::Path::new(path)).map_err(|e| e.to_string())?;
    let size = match doc.trailer().ok().and_then(|t| t.get(b"Size")) {
        Some(&Obj::Int(n)) if n > 0 => (n as u64).min(20000),
        _ => 0,
    };
    let mut fonts = Vec::new();
    for num in 1..size.max(1) {
        if fonts.len() >= 40 {
            break;
        }
        let mut dicts = Vec::new();
        if let Ok(x) = doc.resolve(ObjRef { num: num as u32, r#gen: 0 }) {
            find(&x, 0, &mut dicts);
        }
        for dict in dicts {
            let subtype = match dict.get(b"Subtype") {
                Some(Obj::Name(n)) => n.to_vec(),
                _ => Vec::new(),
            };
            if let Ok(Some(font)) = crate::fonts::load::load(&doc, &dict, &subtype)
                && fonts.len() < 40
            {
                fonts.push(font);
            }
        }
    }
    let store = std::sync::Arc::new(FontStore::default());
    let mut out = String::new();
    let mut ids = Vec::new();
    // Si solo hay una fuente, se registra además en ranuras de más allá, para ver el tope.
    let slots = if fonts.is_empty() { 0 } else { fonts.len().max(34) };
    for slot in 0..slots {
        let font = &fonts[slot % fonts.len()];
        write!(out, "R {slot}").unwrap();
        match store.register(slot, font) {
            None => out.push_str(" -"),
            Some(codes) => {
                let mut h = SEED;
                for (code, (glyph, width)) in codes.iter().enumerate() {
                    fnv(&mut h, &width.to_bits().to_le_bytes());
                    fnv(&mut h, &[u8::from(glyph.is_some())]);
                    if let Some(g) = glyph
                        && (slot < 6 || code % 37 == 0)
                    {
                        ids.push(*g);
                    }
                }
                write!(out, " {h:x}").unwrap();
                // La ranura se queda con la primera fuente.
                if slot == 0 && fonts.len() > 1 {
                    let again = store.register(0, &fonts[1]).is_some();
                    write!(out, " {}", u8::from(again)).unwrap();
                }
            }
        }
        out.push('\n');
    }
    // Uno de una ranura sin registrar y otro de fuera.
    ids.push(GlyphId(FONT_GLYPH_BASE + 33 * 256));
    let win_ansi = GlyphBBoxes::winansi().ok_or("sin tablas")?;
    let tables = GlyphBBoxes::with_fonts(win_ansi, store.clone());
    let mut cache = GlyphCache::new();
    cache.fonts = Some(store.clone());
    for (n, &id) in ids.iter().enumerate() {
        write!(out, "g {}", id.0).unwrap();
        // Antes de prepararlo no está.
        write!(out, " {}", u8::from(store.get(id).is_some())).unwrap();
        match store.inked(id) {
            Ok(inked) => write!(out, " {}", u8::from(inked)).unwrap(),
            Err(e) => write!(out, " {e}").unwrap(),
        }
        match tables.get(id) {
            Some(b) => write!(out, " b {} {} {} {}", b.x0().to_bits(), b.y0().to_bits(), b.x1().to_bits(), b.y1().to_bits()).unwrap(),
            None => out.push_str(" b -"),
        }
        area_line(&mut out, tables.area(id));
        if n % 3 == 0 {
            edges_line(&mut out, &mut cache, id);
        }
        out.push('\n');
    }
    // Trozos de rótulo de una serie que mezcla glifos de las fuentes y de la incluida.
    let run: Vec<RunGlyph> = ids
        .iter()
        .take(200)
        .enumerate()
        .map(|(i, &glyph)| RunGlyph { glyph: if i % 5 == 4 { GlyphId(36 + (i % 40) as u32) } else { glyph }, x: i as f32 * 0.7 })
        .collect();
    tables.label_pieces(&run, 0.4, |p| {
        writeln!(out, "p {} {} {} {} {}", p.min_x.to_bits(), p.max_x.to_bits(), p.min_y.to_bits(), p.max_y.to_bits(), p.area_em.to_bits()).unwrap();
    });
    Ok((input, out.into_bytes()))
}

fn winansi_case() -> Result<(Vec<u8>, Vec<u8>), String> {
    let tables = GlyphBBoxes::winansi().ok_or("sin tablas")?;
    let mut out = String::new();
    for id in 0..3000u32 {
        let id = GlyphId(id);
        let Some(b) = tables.get(id) else {
            if tables.area(id).is_some() {
                writeln!(out, "{} área sin caja", id.0).unwrap();
            }
            continue;
        };
        write!(out, "{} {} {} {} {}", id.0, b.x0().to_bits(), b.y0().to_bits(), b.x1().to_bits(), b.y1().to_bits()).unwrap();
        area_line(&mut out, tables.area(id));
        out.push('\n');
    }
    Ok((vec![b'W'], out.into_bytes()))
}

// --- `render_timed` ---

fn timed_case(fields: &[&str]) -> Result<(Vec<u8>, Vec<u8>), String> {
    let case = match fields[0] {
        "pdf" => gen_scene::page_case(fields[1], fields[2].parse().unwrap(), fields[3].parse().unwrap(), 1, 0)?,
        "limit" => limits::case(fields[1].parse::<u32>().unwrap() % limits::COUNT),
        "fold" => fold::case(fields[1].parse().unwrap()),
        "wide" => gen_scene::wide(fields[1].parse().unwrap()),
        _ => gen_scene::generated(fields[1].parse().unwrap()),
    };
    let (scene, view) = (&case.scene, &case.view);
    if u64::from(view.width) * u64::from(view.height) > 1 << 22 {
        return Err("vista demasiado grande".into());
    }
    // Sin materializar: `render_timed` tampoco lo hace. Las imágenes que Rust reduce o descomprime al dibujar no se vuelcan.
    if scene.images.iter().any(|_| !matches!(stream_image::materialize(scene, view), Ok(None))) {
        return Err("imágenes sin descomprimir".into());
    }
    let mut out = Out(Vec::new());
    dump::scene(&mut out, scene, view, 1, 0);
    if out.0.len() > 1 << 27 {
        return Err("volcado de más de 128 MiB".into());
    }
    let answer = match super::render_timed(scene, view, &Options::default()) {
        Ok((image, _)) => {
            let mut a = format!("I {} {}\n", image.width, image.height).into_bytes();
            a.extend_from_slice(&image.rgb);
            a
        }
        Err(e) => format!("E {e}").into_bytes(),
    };
    Ok((payload(b'T', &out.0, &[]), answer))
}

fn record(out: &mut impl Write, bytes: &[u8]) {
    out.write_all(&(bytes.len() as u64).to_le_bytes()).unwrap();
    out.write_all(bytes).unwrap();
}

pub fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // `FASTR_PANIC=1` deja ver el mensaje.
    if std::env::var_os("FASTR_PANIC").is_none() {
        std::panic::set_hook(Box::new(|_| {}));
    }
    let text = std::fs::read_to_string(&args[0]).unwrap();
    let mut inputs = BufWriter::new(std::fs::File::create(&args[1]).unwrap());
    let mut answers = BufWriter::new(std::fs::File::create(&args[2]).unwrap());
    for (n, line) in text.lines().enumerate() {
        let fields: Vec<&str> = line.split('\t').collect();
        let found = std::panic::catch_unwind(|| match fields[0] {
            "spill" => spill_case(fields[1].parse().unwrap()),
            "box" => box_case(fields[1].parse().unwrap()),
            "adaptive" => Ok(adaptive_case(fields[1].parse().unwrap())),
            "fonts" => fonts_case(fields[1]),
            "winansi" => winansi_case(),
            _ => timed_case(&fields[1..]),
        });
        let (input, answer, what) = match found {
            Ok(Ok((input, answer))) => (input, answer, "ok".to_string()),
            Ok(Err(why)) => (Vec::new(), Vec::new(), format!("skip {}", why.replace('\n', " "))),
            Err(_) => (Vec::new(), Vec::new(), "skip panic".into()),
        };
        record(&mut inputs, &input);
        record(&mut answers, &answer);
        inputs.flush().unwrap();
        answers.flush().unwrap();
        println!("{n} {what}");
    }
}
