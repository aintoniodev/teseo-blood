//! La referencia de `trama`: reconocer y dibujar tramas de líneas (`render/fast/hatch`).
//!
//! `referencia-trama CASOS SALIDA` lee un caso por línea (campos separados por tabuladores), deja en `SALIDA` los mismos
//! casos para `comparar trama` y escribe una línea por caso, o `skip motivo` si Rust no puede prepararlo.
//!
//! Casos:
//!   `page RUTA PAGINA LADO`
//!   `lineas ANCHO ALTO pagina_a_pixel matrices estilos tintas recortes estados raiz ops` (los escribe `trama.py`)
//!
//! Lo que se compara en cada caso:
//!   `r`      la trama reconocida: modelo, familias, relación y huella de los bits de todos sus números
//!   `n`      la imagen de `recognize_and_render`
//!   `f`, `s` forzando el dibujo por coberturas y por franjas, sin mirar el del centro
//!   `x`, `y` lo mismo sin exigir lo que pide ese camino (franjas anchas, sin huecos): llega a ramas que solo así se ven
//!   `l`      forzando las subfilas, con cuántas son
//!   `o`, `p` `render_over` sobre una imagen inventada, por el camino natural y por subfilas
//!   `ops`    `recognize_ops` sobre tramos de las operaciones, con el recorte de la primera y sin él
//!
//! Registro de `SALIDA`: `u64` de longitud y, si no es 0, la escena (`dump.rs`).

use super::trama_dump::{self as dump, Out};
use super::{Hatch, fast, recognize, recognize_and_render, recognize_ops};
use crate::geom::{Matrix, Point, Rect};
use crate::image::Image;
use crate::scene::*;
use crate::view::View;
use std::io::{BufWriter, Write};

/// Píxeles por encima de los que no se fuerzan otros caminos: el de subfilas tarda demasiado.
const SMALL: u64 = 120_000;

fn fnv(bytes: impl Iterator<Item = u8>) -> u64 {
    bytes.fold(0xcbf29ce484222325, |h, b| (h ^ u64::from(b)).wrapping_mul(0x100000001b3))
}

fn picture(image: &Image) -> String {
    if let Some(dir) = std::env::var_os("TRAMA_SAVE") {
        let mut bytes = format!("P6\n{} {}\n255\n", image.width, image.height).into_bytes();
        bytes.extend_from_slice(&image.rgb);
        let name = format!("{:016x}.rust.ppm", fnv(image.rgb.iter().copied()));
        let _ = std::fs::write(std::path::Path::new(&dir).join(name), bytes);
    }
    format!("{:016x}", fnv(image.rgb.iter().copied()))
}

fn describe(hatch: &Hatch) -> String {
    let mut numbers: Vec<f64> = Vec::new();
    for family in &hatch.families {
        numbers.extend([family.normal.x, family.normal.y, family.inv_nx]);
        numbers.extend(family.g.iter().flat_map(|g| [g.x, g.y]));
        for s in &family.strips {
            numbers.extend([s.lo, s.hi, s.start, s.ink, s.color[0], s.color[1], s.color[2], s.relation_shift]);
            numbers.push(f64::from(u8::from(s.dashed)));
            for &(start, len) in s.intervals.iter().flatten() {
                numbers.extend([start, len]);
            }
        }
    }
    let mut out = String::new();
    out.push(if hatch.center { 'c' } else { '.' });
    out.push(if hatch.fast { 'f' } else { '.' });
    out.push(if fast::phases_synchronized(hatch) { 's' } else { '.' });
    if let Some(r) = &hatch.relation {
        out.push('r');
        for c in r.coeff {
            out.push(if c < 0 { '-' } else { '+' });
        }
        numbers.extend([r.residual.x, r.residual.y]);
    }
    for family in &hatch.families {
        out.push_str(&format!("/{}", family.strips.len()));
    }
    out.push_str(&format!(":{:016x}", fnv(numbers.iter().flat_map(|x| x.to_bits().to_le_bytes()))));
    out
}

/// Un dibujo cualquiera para poner debajo.
fn under(view: &View) -> Image {
    let n = view.width as usize * view.height as usize * 3;
    let rgb = (0..n as u64).map(|i| (i.wrapping_mul(0x9E37_79B9_7F4A_7C15) >> 56) as u8).collect();
    Image { width: view.width, height: view.height, rgb }
}

fn answers(scene: &Scene, view: &View) -> String {
    let mut out = String::new();
    let force = |center: bool, fast: bool| {
        recognize(scene, view).map(|mut hatch| {
            hatch.center &= center;
            hatch.fast &= fast;
            hatch
        })
    };
    let drawn = recognize_and_render(scene, view);
    match recognize(scene, view) {
        None => out.push_str("r=- n="),
        Some(hatch) => out.push_str(&format!("r={} n=", describe(&hatch))),
    }
    out.push_str(&drawn.as_ref().map_or("-".into(), picture));
    let small = u64::from(view.width) * u64::from(view.height) <= SMALL;
    if let Some(hatch) = force(false, true).filter(|_| small) {
        if hatch.fast {
            out.push_str(&format!(" f={} s={}", picture(&hatch.render()), picture(&fast::trama_fallback(&hatch))));
        }
        let level = hatch.families.iter().filter(|f| f.normal.x.abs() < 1e-12).count();
        if hatch.families.len() == 3 && level == 1 {
            out.push_str(&format!(" x={}", picture(&fast::trama_fallback(&hatch))));
            // Con franjas horizontales de menos de un píxel Rust no tiene sitio para las bandas.
            let narrow = hatch.families.iter().any(|f| f.normal.x.abs() < 1e-12 && f.strips.iter().any(|s| s.hi - s.lo < 1.0));
            if !narrow && fast::phases_synchronized(&hatch) {
                out.push_str(&format!(" y={}", picture(&fast::render_fast(&hatch))));
            }
        }
        let hatch = force(false, false).unwrap();
        out.push_str(&format!(" l={}:{}", hatch.subrows(), picture(&hatch.render())));
        let below = under(view);
        out.push_str(&format!(" o={}", picture(&recognize(scene, view).unwrap().render_over(&below))));
        out.push_str(&format!(" p={}", picture(&hatch.render_over(&below))));
    }
    out.push_str(" ops=");
    let ops = &scene.nodes[scene.root.index()].ops;
    let n = ops.len();
    let own = ops.first().and_then(|op| match *op {
        Op::Stroke { state, .. } | Op::Fill { state, .. } => scene.states.get(state.index()).and_then(|s| s.clip),
        _ => None,
    });
    for (from, to) in [(0, n), (0, n.saturating_sub(1)), (1.min(n), n), (0, n / 2), (n / 3, 2 * n / 3)] {
        for clip in [None, own] {
            match recognize_ops(scene, &ops[from..to], clip, view) {
                None => out.push('-'),
                Some(hatch) => out.push_str(&describe(&hatch)),
            }
            out.push(',');
        }
    }
    out
}

struct Fields<'a>(std::str::Split<'a, char>);

impl<'a> Fields<'a> {
    fn text(&mut self) -> &'a str {
        self.0.next().expect("falta un campo")
    }
    fn int(&mut self) -> u32 {
        self.text().parse().unwrap()
    }
    fn items(&mut self) -> Vec<&'a str> {
        self.text().split(';').filter(|s| !s.is_empty()).collect()
    }
}

fn reals(text: &str) -> Vec<f64> {
    text.split(',').filter(|s| !s.is_empty()).map(|s| s.parse().unwrap()).collect()
}

fn matrix(text: &str) -> Matrix {
    let v = reals(text);
    Matrix::new(v[0], v[1], v[2], v[3], v[4], v[5])
}

fn lines_case(f: &mut Fields) -> (Scene, View) {
    let (width, height) = (f.int(), f.int());
    let view = View { width, height, page_to_pixel: matrix(f.text()) };
    let mut scene = Scene::new();
    // La matriz 0 ya es la identidad: las del caso van detrás.
    let first = scene.matrices.len() as u32;
    for m in f.items() {
        scene.add_matrix(matrix(m));
    }
    // `ancho:remate:fase:guiones`
    for text in f.items() {
        let v: Vec<&str> = text.split(':').collect();
        scene.add_stroke(StrokeStyle {
            width: v[0].parse().unwrap(),
            cap: match v[1] {
                "r" => LineCap::Round,
                "s" => LineCap::Square,
                _ => LineCap::Butt,
            },
            join: LineJoin::Miter,
            miter_limit: 10.0,
            dash: reals(v[3]),
            dash_phase: v[2].parse().unwrap(),
        });
    }
    for text in f.items() {
        let paint = if text == "mosaico" {
            Paint::Tiling(TilingId(0))
        } else {
            let v = reals(text);
            Paint::Rgb([v[0] as f32, v[1] as f32, v[2] as f32])
        };
        scene.add_paint(paint);
    }
    // `padre:matriz:cierre:puntos`; el padre, -1 si no tiene.
    for text in f.items() {
        let v: Vec<&str> = text.split(':').collect();
        let parent: i64 = v[0].parse().unwrap();
        let mut path = PathBuilder::new();
        for (i, p) in reals(v[3]).chunks(2).enumerate() {
            let p = Point::new(p[0], p[1]);
            if i == 0 { path.move_to(p) } else { path.line_to(p) }
        }
        if v[2] == "1" {
            path.close();
        }
        let path = scene.add_path(path.finish());
        let to_node = scene.matrices[(first + v[1].parse::<u32>().unwrap()) as usize];
        let parent = (parent >= 0).then(|| ClipId(parent as u32));
        scene.add_clip(Clip { parent, path, to_node, rule: FillRule::NonZero });
    }
    for text in f.items() {
        let mut state = State::default();
        for option in text.split(',') {
            let (name, value) = option.split_once('=').unwrap_or((option, "0"));
            let value: f64 = value.parse().unwrap();
            match name {
                "clip" => state.clip = Some(ClipId(value as u32)),
                "trazo" => state.stroke_alpha = value as f32,
                "relleno" => state.fill_alpha = value as f32,
                "mezcla" => state.blend = Blend::Multiply,
                "mascara" => {
                    let node = scene.add_node(Node::default());
                    state.soft_mask = Some(SoftMask { node, to_node: Matrix::identity(), params: None });
                }
                "normal" => {}
                other => panic!("estado desconocido {other}"),
            }
        }
        scene.add_state(state);
    }
    let root = scene.root.index();
    match f.text() {
        "caja" => scene.nodes[root].bbox = Some(Rect::new(-1e6, -1e6, 1e6, 1e6)),
        "grupo" => scene.nodes[root].group = Some(Group { isolated: true, knockout: false }),
        _ => {}
    }
    // `clase,matriz,estilo,tinta,estado,x,y,...`: `l` traza la línea, `z` la cierra, `r` la rellena, `c` acaba en curva.
    for text in f.items() {
        let v: Vec<&str> = text.split(',').collect();
        let id = |i: usize| v[i].parse::<u32>().unwrap();
        let points: Vec<Point> =
            v[5..].chunks(2).map(|p| Point::new(p[0].parse().unwrap(), p[1].parse().unwrap())).collect();
        let mut path = PathBuilder::new();
        for (i, &p) in points.iter().enumerate() {
            match i {
                0 => path.move_to(p),
                1 if v[0] == "c" => path.cubic_to(points[0], p, p),
                _ => path.line_to(p),
            }
        }
        if v[0] == "z" {
            path.close();
        }
        let path = scene.add_path(path.finish());
        let (to_node, paint, state) = (MatrixId(first + id(1)), PaintId(id(3)), StateId(id(4)));
        let op = if v[0] == "r" {
            Op::Fill { path, to_node, rule: FillRule::NonZero, paint, state }
        } else {
            Op::Stroke { path, to_node, style: StrokeId(id(2)), paint, state }
        };
        scene.nodes[root].ops.push(op);
    }
    (scene, view)
}

fn page_case(f: &mut Fields) -> Result<(Scene, View), String> {
    let path = f.text();
    let (page, side) = (f.int(), f.int());
    let doc = crate::document::Document::open(std::path::Path::new(path)).map_err(|e| e.to_string())?;
    let tree = crate::pages::PageTree::open(&doc).map_err(|e| e.to_string())?;
    let info = tree.page(&doc, page).map_err(|e| e.to_string())?;
    let view = View::new(&info, side);
    let scene = crate::content::build_scene_for(&doc, &info, &view).map_err(|e| e.to_string())?;
    Ok((scene, view))
}

fn record_and_answer(line: &str) -> Result<(Vec<u8>, String), String> {
    let mut f = Fields(line.split('\t'));
    let (scene, view) = match f.text() {
        "page" => page_case(&mut f)?,
        "lineas" => lines_case(&mut f),
        other => return Err(format!("clase desconocida {other}")),
    };
    let mut record = Out(Vec::new());
    dump::scene(&mut record, &scene, &view, 1, 0);
    Ok((record.0, answers(&scene, &view)))
}

pub(crate) fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let text = std::fs::read_to_string(&args[0]).unwrap();
    let mut records = BufWriter::new(std::fs::File::create(&args[1]).unwrap());
    if std::env::var_os("TRAMA_PANICS").is_none() {
        std::panic::set_hook(Box::new(|_| {}));
    }
    let mut out = std::io::stdout().lock();
    for (n, line) in text.lines().enumerate() {
        let (record, answer) = match std::panic::catch_unwind(|| record_and_answer(line)) {
            Ok(Ok(x)) => x,
            Ok(Err(why)) => (Vec::new(), format!("skip {why}")),
            Err(_) => (Vec::new(), "skip panic".into()),
        };
        records.write_all(&(record.len() as u64).to_le_bytes()).unwrap();
        records.write_all(&record).unwrap();
        writeln!(out, "{n} {answer}").unwrap();
    }
    records.flush().unwrap();
}
