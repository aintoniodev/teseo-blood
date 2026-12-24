//! La referencia de las aceleraciones `mandelbrot`, `density` y `dots`.
//!
//! `referencia-acel1 CASOS SALIDA` lee un caso por línea (campos separados por tabuladores), deja en `SALIDA` los mismos
//! casos para `comparar acel1` y escribe una línea por caso: `N <modo>=<resultado>...`, donde el resultado es `-` si no le
//! toca, `ancho alto huella` o `E texto`; `skip motivo` si Rust no puede preparar el caso.
//!
//! Casos:
//!   `page RUTA PAGINA LADO`      escena de una página: `mandel` y `density`
//!   `raws RUTA PAGINA LADO`      contenido Flate de una página: `dots`
//!   `dots FICHERO`               un caso de `dots` ya escrito por `acel1.py`
//!   `mandel ...`, `needles ...`  escenas generadas (ver abajo)
//!
//! Registro de `SALIDA`: `u64` de longitud y, si no es 0, `u8` de clase: 1 escena (`dump.rs`); 2 `dots` (`u32` ancho,
//! `u32` alto, 6 `f64`, `u32` n y n × (`u64` longitud, bytes)).

use super::acel1_dump::{self as dump, Out};
use super::{density, dots, mandelbrot};
use crate::function::Function;
use crate::geom::{Matrix, Point, Rect};
use crate::image::Image;
use crate::scene::*;
use crate::shading::{Shading, ShadingKind};
use crate::view::View;
use std::io::{BufWriter, Write};
use std::sync::Arc;

fn fnv(bytes: &[u8]) -> u64 {
    let mut h = 0xcbf29ce484222325u64;
    for &b in bytes {
        h = (h ^ u64::from(b)).wrapping_mul(0x100000001b3);
    }
    h
}

fn picture(image: &Image) -> String {
    if let Some(dir) = std::env::var_os("ACEL1_SAVE") {
        let n = fnv(&image.rgb);
        let mut bytes = format!("P6\n{} {}\n255\n", image.width, image.height).into_bytes();
        bytes.extend_from_slice(&image.rgb);
        let _ = std::fs::write(std::path::Path::new(&dir).join(format!("{n:016x}.rust.ppm")), bytes);
    }
    format!("{} {} {:016x}", image.width, image.height, fnv(&image.rgb))
}

/// Para medir el dibujo solo (`ACEL1_REPS=n`): la diferencia entre dos valores de `n`.
fn reps() -> u32 {
    std::env::var("ACEL1_REPS").ok().and_then(|v| v.parse().ok()).unwrap_or(1)
}

/// Las dos aceleraciones de escena sobre `scene`.
fn scene_answers(scene: &Scene, view: &View) -> String {
    for _ in 1..reps() {
        std::hint::black_box(mandelbrot::try_render(std::hint::black_box(scene), view).and_then(Result::ok));
        std::hint::black_box(density::recognize(std::hint::black_box(scene), view).map(|d| d.render()));
    }
    let mandel = match mandelbrot::try_render(scene, view) {
        None => "-".to_string(),
        Some(Ok(image)) => picture(&image),
        Some(Err(e)) => format!("E {e}"),
    };
    // Los tramos que probaría `layers`: cada una de las primeras operaciones sola, con el recorte de su estado y sin él.
    let mut pieces = String::new();
    let ops = &scene.nodes[scene.root.index()].ops;
    for op in ops.iter().take(3) {
        let own = match *op {
            Op::Fill { state, .. } | Op::Stroke { state, .. } | Op::Shade { state, .. } | Op::Image { state, .. } | Op::Glyphs { state, .. } | Op::Child { state, .. } => {
                scene.states.get(state.index()).and_then(|s| s.clip)
            }
        };
        for clip in [None, own] {
            let slice = std::slice::from_ref(op);
            pieces.push_str(if mandelbrot::recognize_ops(scene, slice, clip, view).is_some() { "m" } else { "." });
            pieces.push_str(if density::recognize_ops(scene, slice, clip, view).is_some() { "d" } else { "." });
        }
    }
    let dense = match density::recognize(scene, view) {
        None => "-".to_string(),
        Some(d) => picture(&d.render()),
    };
    format!("mandel={mandel} density={dense} ops={pieces}")
}

/// Quita los datos de las imágenes: ningún reconocedor los mira.
fn without_images(scene: &Scene) -> Scene {
    let mut out = scene.clone();
    for image in out.images.iter_mut() {
        image.data = ImageData::Rgb(Arc::from(Vec::new()));
    }
    out
}

fn scene_record(scene: &Scene, view: &View) -> Vec<u8> {
    let mut record = Out(vec![1u8]);
    dump::scene(&mut record, &without_images(scene), view, 1, 0);
    record.0
}

fn dots_record(view: &View, raws: &[&[u8]]) -> Vec<u8> {
    let mut r = vec![2u8];
    r.extend_from_slice(&view.width.to_le_bytes());
    r.extend_from_slice(&view.height.to_le_bytes());
    let m = view.page_to_pixel;
    for x in [m.a, m.b, m.c, m.d, m.e, m.f] {
        r.extend_from_slice(&x.to_bits().to_le_bytes());
    }
    r.extend_from_slice(&(raws.len() as u32).to_le_bytes());
    for raw in raws {
        r.extend_from_slice(&(raw.len() as u64).to_le_bytes());
        r.extend_from_slice(raw);
    }
    r
}

fn dots_answer(view: &View, raws: &[&[u8]]) -> String {
    for _ in 1..reps() {
        std::hint::black_box(dots::render(std::hint::black_box(raws), view));
    }
    match dots::render(raws, view) {
        None => "dots=-".to_string(),
        Some(image) => format!("dots={}", picture(&image)),
    }
}

struct Fields<'a>(std::str::Split<'a, char>);

impl<'a> Fields<'a> {
    fn text(&mut self) -> &'a str {
        self.0.next().expect("falta un campo")
    }
    fn int(&mut self) -> u64 {
        self.text().parse().unwrap()
    }
    fn real(&mut self) -> f64 {
        self.text().parse().unwrap()
    }
    fn reals(&mut self) -> Vec<f64> {
        self.text().split(',').filter(|s| !s.is_empty()).map(|s| s.parse().unwrap()).collect()
    }
    fn matrix(&mut self) -> Matrix {
        let v = self.reals();
        Matrix::new(v[0], v[1], v[2], v[3], v[4], v[5])
    }
}

fn page_of(path: &str, page: u32, side: u32) -> Result<(crate::document::Document, crate::pages::PageInfo, View), String> {
    let doc = crate::document::Document::open(std::path::Path::new(path)).map_err(|e| e.to_string())?;
    let tree = crate::pages::PageTree::open(&doc).map_err(|e| e.to_string())?;
    let info = tree.page(&doc, page).map_err(|e| e.to_string())?;
    let view = View::new(&info, side);
    Ok((doc, info, view))
}

/// `mandel ANCHO ALTO pagina_a_pixel matriz_sombreado a_nodo dominio rango envoltura programa`
fn mandel_case(f: &mut Fields) -> Result<(Scene, View), String> {
    let width = f.int() as u32;
    let height = f.int() as u32;
    let page_to_pixel = f.matrix();
    let view = View { width, height, page_to_pixel };
    let matrix = f.matrix();
    let to_node = f.matrix();
    let d = f.reals();
    let r = f.reals();
    let wraps = f.text();
    let program = f.text();
    let ranges: Vec<[f64; 2]> = r.chunks(2).map(|c| [c[0], c[1]]).collect();
    let function = Function::from_type4(program.as_bytes(), &[[d[0], d[1]], [d[2], d[3]]], &ranges).map_err(|e| e.to_string())?;
    let mut scene = Scene::new();
    let mut shading = Shading {
        kind: ShadingKind::FunctionBased { domain: [d[0], d[1], d[2], d[3]], matrix, function: Arc::new(function) },
        background: None,
        bbox: None,
    };
    let mut state = State::default();
    let mut forms: Vec<(Option<Rect>, Option<Group>, State, Matrix, u32)> = Vec::new();
    let mut root_bbox = None;
    let mut root_group = None;
    let mut extra = false;
    for wrap in wraps.split(';').filter(|w| !w.is_empty()) {
        let (name, arg) = wrap.split_once(':').unwrap_or((wrap, ""));
        let nums: Vec<f64> = arg.split(',').filter_map(|s| s.parse().ok()).collect();
        let rect = || Rect::new(nums[0], nums[1], nums[2], nums[3]);
        match name {
            "alpha" => state.fill_alpha = nums[0] as f32,
            "stroke_alpha" => state.stroke_alpha = nums[0] as f32,
            "blend" => state.blend = Blend::Multiply,
            "mask" => {
                let node = scene.add_node(Node::default());
                state.soft_mask = Some(SoftMask { node, to_node: Matrix::identity(), params: None });
            }
            "bg" => shading.background = Some([0.5; 3]),
            "sbbox" => shading.bbox = Some(rect()),
            // `clip:x0,y0,x1,y1,...` añade un recorte al estado del elemento más interior que se esté definiendo; `tri`,
            // uno que no es un rectángulo; `rot`, un rectángulo girado.
            "clip" | "tri" | "rot" | "lines" | "fclip" => {
                let mut path = PathBuilder::new();
                match name {
                    "tri" => {
                        path.move_to(Point::new(nums[0], nums[1]));
                        path.line_to(Point::new(nums[2], nums[1]));
                        path.line_to(Point::new(nums[2], nums[3]));
                        path.close();
                    }
                    "lines" => {
                        path.move_to(Point::new(nums[0], nums[1]));
                        for p in nums[2..].chunks(2) {
                            path.line_to(Point::new(p[0], p[1]));
                        }
                    }
                    _ => path.rect(rect()),
                }
                let path = scene.add_path(path.finish());
                let to = if name == "rot" { Matrix::new(1.0, 0.001, -0.001, 1.0, 0.0, 0.0) } else { Matrix::identity() };
                let target = match forms.last_mut() {
                    Some(form) if name == "fclip" => &mut form.2,
                    _ => &mut state,
                };
                let parent = target.clip;
                target.clip = Some(scene.add_clip(Clip { parent, path, to_node: to, rule: FillRule::NonZero }));
            }
            // `form:ops` envuelve en un Form; las opciones `f*` cambian el último.
            "form" => forms.push((None, None, State::default(), Matrix::identity(), 1)),
            "fbbox" => forms.last_mut().unwrap().0 = Some(rect()),
            "fgroup" => forms.last_mut().unwrap().1 = Some(Group { isolated: true, knockout: false }),
            "falpha" => forms.last_mut().unwrap().2.fill_alpha = nums[0] as f32,
            "fblend" => forms.last_mut().unwrap().2.blend = Blend::Multiply,
            "fmatrix" => forms.last_mut().unwrap().3 = Matrix::new(nums[0], nums[1], nums[2], nums[3], nums[4], nums[5]),
            "fops" => forms.last_mut().unwrap().4 = nums[0] as u32,
            "rootbbox" => root_bbox = Some(rect()),
            "rootgroup" => root_group = Some(Group { isolated: true, knockout: false }),
            "extra" => extra = true,
            other => return Err(format!("envoltura desconocida {other}")),
        }
    }
    let shading = scene.add_shading(shading);
    let to = scene.add_matrix(to_node);
    let state = scene.add_state(state);
    let mut op = Op::Shade { shading, to_node: to, state };
    // El primer `form` de la lista es el más interior.
    for (bbox, group, state, matrix, ops) in forms {
        let node = scene.add_node(Node { bbox, group, ops: vec![op; ops as usize] });
        let to_node = scene.add_matrix(matrix);
        let state = scene.add_state(state);
        op = Op::Child { node, to_node, state };
    }
    let root = scene.root.index();
    scene.nodes[root].bbox = root_bbox;
    scene.nodes[root].group = root_group;
    scene.nodes[root].ops.push(op);
    if extra {
        scene.nodes[root].ops.push(op);
    }
    Ok((scene, view))
}

/// `needles ANCHO ALTO pagina_a_pixel a_nodo color regla envoltura FICHERO`: un relleno con el trazado del fichero, una
/// orden por línea (`m`, `l`, `c`, `h`).
fn needles_case(f: &mut Fields) -> (Scene, View) {
    let width = f.int() as u32;
    let height = f.int() as u32;
    let page_to_pixel = f.matrix();
    let view = View { width, height, page_to_pixel };
    let to_node = f.matrix();
    let color = f.reals();
    let rule = if f.text() == "evenodd" { FillRule::EvenOdd } else { FillRule::NonZero };
    let wraps = f.text();
    let text = std::fs::read_to_string(f.text()).unwrap();
    let (mut verbs, mut points) = (Vec::new(), Vec::new());
    for line in text.lines() {
        let mut words = line.split(' ');
        verbs.push(match words.next() {
            Some("m") => VERB_MOVE,
            Some("l") => VERB_LINE,
            Some("c") => VERB_CUBIC,
            _ => VERB_CLOSE,
        });
        let v: Vec<f64> = words.map(|w| w.parse().unwrap()).collect();
        points.extend(v.chunks(2).map(|p| Point::new(p[0], p[1])));
    }
    let mut scene = Scene::new();
    let mut state = State::default();
    let (mut root_bbox, mut root_group, mut extra) = (None, None, false);
    for wrap in wraps.split(';').filter(|w| !w.is_empty()) {
        let (name, arg) = wrap.split_once(':').unwrap_or((wrap, ""));
        let nums: Vec<f64> = arg.split(',').filter_map(|s| s.parse().ok()).collect();
        let rect = || Rect::new(nums[0], nums[1], nums[2], nums[3]);
        match name {
            "alpha" => state.fill_alpha = nums[0] as f32,
            "stroke_alpha" => state.stroke_alpha = nums[0] as f32,
            "blend" => state.blend = Blend::Multiply,
            "mask" => {
                let node = scene.add_node(Node::default());
                state.soft_mask = Some(SoftMask { node, to_node: Matrix::identity(), params: None });
            }
            "clip" => {
                let mut path = PathBuilder::new();
                path.rect(rect());
                let path = scene.add_path(path.finish());
                state.clip = Some(scene.add_clip(Clip { parent: None, path, to_node: Matrix::identity(), rule: FillRule::NonZero }));
            }
            "rootbbox" => root_bbox = Some(rect()),
            "rootgroup" => root_group = Some(Group { isolated: true, knockout: false }),
            "extra" => extra = true,
            other => panic!("envoltura desconocida {other}"),
        }
    }
    let path = scene.add_path_slice(&verbs, &points);
    let to = scene.add_matrix(to_node);
    let paint = scene.add_paint(Paint::Rgb([color[0] as f32, color[1] as f32, color[2] as f32]));
    let state = scene.add_state(state);
    let op = Op::Fill { path, to_node: to, rule, paint, state };
    let root = scene.root.index();
    scene.nodes[root].bbox = root_bbox;
    scene.nodes[root].group = root_group;
    scene.nodes[root].ops.push(op);
    if extra {
        scene.nodes[root].ops.push(op);
    }
    (scene, view)
}

fn record_and_answer(line: &str) -> Result<(Vec<u8>, String), String> {
    let mut f = Fields(line.split('\t'));
    let kind = f.text();
    match kind {
        "page" => {
            let path = f.text();
            let (doc, info, view) = page_of(path, f.int() as u32, f.int() as u32)?;
            let scene = crate::content::build_scene_for(&doc, &info, &view).map_err(|e| e.to_string())?;
            scene.validate().map_err(|e| e.to_string())?;
            Ok((scene_record(&scene, &view), scene_answers(&scene, &view)))
        }
        "raws" => {
            let path = f.text();
            let (doc, info, view) = page_of(path, f.int() as u32, f.int() as u32)?;
            let builder = crate::content::Builder::new(&doc);
            let raws = builder.raw_flate_contents(&info).ok_or("sin contenido Flate")?;
            let total: usize = raws.iter().map(|r| r.len()).sum();
            if total > 1 << 29 {
                return Err("contenido de más de 512 MiB".into());
            }
            Ok((dots_record(&view, &raws), dots_answer(&view, &raws)))
        }
        "dots" => {
            let data = std::fs::read(f.text()).unwrap();
            let u32_at = |at: usize| u32::from_le_bytes(data[at..at + 4].try_into().unwrap());
            let u64_at = |at: usize| u64::from_le_bytes(data[at..at + 8].try_into().unwrap());
            let (width, height) = (u32_at(0), u32_at(4));
            let v: Vec<f64> = (0..6).map(|i| f64::from_bits(u64_at(8 + 8 * i))).collect();
            let view = View { width, height, page_to_pixel: Matrix::new(v[0], v[1], v[2], v[3], v[4], v[5]) };
            let n = u32_at(56);
            let mut at = 60;
            let mut raws = Vec::new();
            for _ in 0..n {
                let len = u64_at(at) as usize;
                at += 8;
                raws.push(&data[at..at + len]);
                at += len;
            }
            Ok((dots_record(&view, &raws), dots_answer(&view, &raws)))
        }
        "mandel" => {
            let (scene, view) = mandel_case(&mut f)?;
            scene.validate().map_err(|e| e.to_string())?;
            Ok((scene_record(&scene, &view), scene_answers(&scene, &view)))
        }
        "needles" => {
            let (scene, view) = needles_case(&mut f);
            scene.validate().map_err(|e| e.to_string())?;
            Ok((scene_record(&scene, &view), scene_answers(&scene, &view)))
        }
        other => Err(format!("clase desconocida {other}")),
    }
}

pub(crate) fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let text = std::fs::read_to_string(&args[0]).unwrap();
    let mut records = BufWriter::new(std::fs::File::create(&args[1]).unwrap());
    let stdout = std::io::stdout();
    let panics = std::env::var_os("ACEL1_PANICS").is_none();
    if panics {
        std::panic::set_hook(Box::new(|_| {}));
    }
    for (n, line) in text.lines().enumerate() {
        let started = std::time::Instant::now();
        let (record, answer) = match std::panic::catch_unwind(|| record_and_answer(line)) {
            Ok(Ok(x)) => x,
            Ok(Err(why)) => (Vec::new(), format!("skip {why}")),
            Err(_) => (Vec::new(), "skip panic".into()),
        };
        records.write_all(&(record.len() as u64).to_le_bytes()).unwrap();
        records.write_all(&record).unwrap();
        records.flush().unwrap();
        if std::env::var_os("ACEL1_TIMES").is_some() {
            eprintln!("T {n} {} {} {}", started.elapsed().as_millis(), record.len(), line.chars().take(200).collect::<String>());
        }
        let mut o = stdout.lock();
        writeln!(o, "{n} {answer}").unwrap();
        o.flush().unwrap();
    }
    eprintln!("RUTAS {}", crate::render::fast::probe::report());
}
