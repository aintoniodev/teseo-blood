//! El camino rápido. `referencia-fastr CASOS VOLCADOS RESPUESTAS` lee un caso por línea y deja en `VOLCADOS` la escena que
//! dibuja Rust (ver `dump.rs`) y en `RESPUESTAS` dos respuestas: la de `fast::render` y la del camino general, sin ninguna
//! aceleración (los mosaicos anidados van con su modelo, como en `render_with_band_height`). Cada registro es `u64` de longitud y sus bytes; una respuesta es `I ancho alto\n` con
//! los bytes RGB, o `E error`. En la salida estándar, por caso: `N RUTA milisegundos rasgos`, con RUTA:
//!
//! - `general` o `knockout`: las dos respuestas se comparan;
//! - el nombre de la aceleración que cogió Rust: solo se compara la del camino general;
//! - `batch`: una función de escape, cifrada o costosa, que decide cómo se muestrea; no se compara nada;
//! - `skip motivo`: Rust no prepara la escena o entra en pánico; los tres registros van vacíos.
//!
//! Casos, separados por tabuladores: `pdf RUTA PAGINA LADO`, `gen SEMILLA`, `wide SEMILLA`, `nest SEMILLA`,
//! `nestx N`, `figs SEMILLA`, `figx N`, `figt N`, `tabla SEMILLA`, `tabla-cmyk SEMILLA`, `pareja SEMILLA` (`ramp_scenes.rs`), `mesh SEMILLA`, `under SEMILLA`, `sub N`, `capas SEMILLA`.
//! `under` es una malla sobre un dibujo: su respuesta completa es la de `mesh::Mesh::render`.
//! También `memo SEMILLA` y `memo-pdf RUTA PAGINA LADO`; estos dos dejan vacía la respuesta del camino general.
//!
//! `referencia-fastr bench RUTA PAGINA LADO N full|general` solo dibuja, `N` veces, y `dump RUTA PAGINA LADO SALIDA` vuelca;
//! `pages LISTA` cuenta las páginas de cada PDF.

#[path = "dump.rs"]
mod dump;
#[path = "fold.rs"]
mod fold;
#[path = "limits.rs"]
mod limits;
#[path = "memo.rs"]
mod memo_scenes;
#[path = "gen.rs"]
mod gen_scene;
#[path = "images.rs"]
mod images;
#[path = "muestras.rs"]
pub(crate) mod muestras;

/// Tope de todas las imágenes Flate juntas: el de Rust, salvo en los casos `mat`.
static TOTAL_LIMIT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(256 << 20);

pub(crate) fn total_limit() -> u64 {
    TOTAL_LIMIT.load(std::sync::atomic::Ordering::Relaxed)
}
#[path = "shapegen.rs"]
mod shapegen;
#[path = "nestgen.rs"]
mod nestgen;
#[path = "mesh_scenes.rs"]
mod mesh_scenes;
#[path = "ramp_scenes.rs"]
mod ramp_scenes;
#[path = "sub.rs"]
mod sub;
#[path = "shrink_cases.rs"]
mod shrink_cases;
#[path = "flujo_cases.rs"]
mod flujo_cases;

#[path = "layers_scenes.rs"]
mod layers_scenes;

/// Las ramas de `layers` que ha tomado el caso: las marca `build.rs` en la copia de `layers.rs`.
static MARKS: std::sync::Mutex<std::collections::BTreeSet<String>> = std::sync::Mutex::new(std::collections::BTreeSet::new());

/// Veces que se toma cada camino de las figuras giradas, en el orden de `comparar/girado.py` (ver `build.rs`).
pub(crate) static TURNS: [std::sync::atomic::AtomicU64; 14] = [const { std::sync::atomic::AtomicU64::new(0) }; 14];

pub(crate) fn turn(which: usize) {
    TURNS[which].fetch_add(1, std::sync::atomic::Ordering::Relaxed);
}

pub(crate) fn mark(name: &str) {
    MARKS.lock().unwrap_or_else(|e| e.into_inner()).insert(name.into());
}

/// Las ramas nuevas del mosaico anidado que alcanza el caso: `build.rs` las apunta en la copia de `nest`.
pub(crate) static BRANCHES: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

const HIT_NAMES: [&str; 21] = [
    "figuras-celda", "figuras-repetida", "figuras-sin-presupuesto", "curvas", "curva-rechazada", "tope-capas-o-bordes",
    "tope-cortes", "sin-trabajo-o-bytes", "muchos-rectos", "tope-trapecios", "sin-sitio-trapecios", "casilla-mixta",
    "recorte-trapecios", "recorte-casilla-sin-trabajo", "textura-trapecios", "textura-gastada", "tramo-agotado",
    "tramo-en-trapecio", "recorte-de-figuras", "recorte-de-figuras-agotado", "escala-mayor",
];

#[inline]
pub(crate) fn branch(k: usize) {
    use std::sync::atomic::Ordering::Relaxed;
    if BRANCHES.load(Relaxed) & (1 << k) == 0 {
        BRANCHES.fetch_or(1 << k, Relaxed);
    }
}

use super::{band, density, hatch, knockout, layers, mandelbrot, memo, mesh, nest, plan, shrink, stream_image, subpixel};
use crate::error::Error;
use crate::image::Image;
use crate::render::Options;
use crate::scene::Scene;
use crate::shading::ShadingKind;
use crate::view::View;
use dump::Out;
use std::io::{BufWriter, Write};

/// Qué camino coge `fast::render`, preguntando en su mismo orden.
fn route(scene: &Scene, view: &View) -> Result<&'static str, Error> {
    scene.validate()?;
    if view.width == 0 || view.height == 0 || view.page_to_pixel.invert().is_none() {
        return Ok("general");
    }
    if knockout::needed(scene) {
        return Ok("knockout");
    }
    if stream_image::recognize(scene, view)?.is_some() {
        return Ok("stream_image");
    }
    let materialized = stream_image::materialize(scene, view)?;
    let scene = materialized.as_ref().unwrap_or(scene);
    if density::recognize(scene, view).is_some() {
        return Ok("density");
    }
    if shrink::recognize(scene, view).and_then(|s| s.render()).is_some() {
        return Ok("shrink");
    }
    if hatch::recognize_and_render(scene, view).is_some() {
        return Ok("hatch");
    }
    if mandelbrot::try_render(scene, view).is_some() {
        return Ok("mandelbrot");
    }
    if !nest::Model::build_at(scene, &view.page_to_pixel).is_empty() {
        return Ok("nest");
    }
    if memo::recognize(scene, view).is_some() {
        return Ok("memo");
    }
    if mesh::try_render(scene, view)?.is_some() {
        return Ok("mesh");
    }
    if layers::render(scene, view)?.is_some() {
        return Ok("layers");
    }
    if subpixel::try_prepare(scene, view)?.is_some() {
        return Ok("subpixel_simple");
    }
    let plan = plan::prepare(scene, view, plan::BAND_HEIGHT)?;
    if subpixel::eligible(scene, &plan) {
        return Ok("subpixel");
    }
    Ok("general")
}

/// Si alguna función de la escena cambia la forma de muestrear.
fn special_function(scene: &Scene) -> bool {
    scene.shadings.iter().any(|shade| match &shade.kind {
        ShadingKind::FunctionBased { function, .. } | ShadingKind::Axial { function, .. } | ShadingKind::Radial { function, .. } => {
            let batch = function.batch();
            batch.is_escape_iteration() || batch.is_cell_cipher() || batch.is_costly()
        }
        ShadingKind::LatticeMesh { .. } => false,
    })
}

/// `render_with_band_height`.
fn general(scene: &Scene, view: &View) -> Result<Image, Error> {
    scene.validate()?;
    if view.width == 0 || view.height == 0 {
        return Image::new(view.width, view.height, Vec::new());
    }
    if view.page_to_pixel.invert().is_none() {
        let total = (view.width as usize) * (view.height as usize) * 3;
        return Image::new(view.width, view.height, vec![255u8; total]);
    }
    let materialized = stream_image::materialize(scene, view)?;
    let scene = materialized.as_ref().unwrap_or(scene);
    let plan = plan::prepare(scene, view, plan::BAND_HEIGHT)?;
    band::render_bands(scene, &plan, view, None)
}

/// Las imágenes de la escena que se han cortado al dibujar.
fn cut_images(scene: &Scene) -> u64 {
    scene.images.iter().filter(|i| matches!(&i.data, crate::scene::ImageData::Flate { cut, .. } if cut.is_set())).count() as u64
}

/// Una respuesta de `render`, y detrás, si hay alguna cortada, cuántas.
fn drawn_answer(scene: &Scene, result: Result<Image, Error>) -> Vec<u8> {
    let mut out = answer(result);
    if cut_images(scene) != 0 {
        out.extend_from_slice(format!(" cortadas {}", cut_images(scene)).as_bytes());
    }
    out
}

fn answer(result: Result<Image, Error>) -> Vec<u8> {
    match result {
        Ok(image) => {
            let mut out = format!("I {} {}\n", image.width, image.height).into_bytes();
            out.extend_from_slice(&image.rgb);
            out
        }
        Err(e) => format!("E {e}").into_bytes(),
    }
}

fn record(out: &mut impl Write, bytes: &[u8]) {
    out.write_all(&(bytes.len() as u64).to_le_bytes()).unwrap();
    out.write_all(bytes).unwrap();
}

/// El volcado de la escena, con las imágenes Flate todavía comprimidas: cada lado las descomprime.
fn dumped(scene: &Scene, view: &View, samples: u32, seed: u32) -> Result<Vec<u8>, String> {
    let mut out = Out(Vec::new());
    dump::scene(&mut out, scene, view, samples, seed);
    if out.0.len() > 1 << 27 {
        return Err("volcado de más de 128 MiB".into());
    }
    Ok(out.0)
}

type Answers = (String, Vec<u8>, Vec<u8>, Vec<u8>);

/// Lo que da `materialize_within` con topes pequeños, que Blood lee de las muestras y la semilla del volcado.
fn materialized_case(seed: u64) -> Result<Answers, String> {
    let (case, limit, total) = images::small_limits(seed);
    let volcado = dumped(&case.scene, &case.view, limit, total)?;
    TOTAL_LIMIT.store(total.into(), std::sync::atomic::Ordering::Relaxed);
    MARKS.lock().unwrap_or_else(|e| e.into_inner()).clear();
    let done = case.scene.validate().and_then(|()| stream_image::materialize_within(&case.scene, &case.view, limit.into()));
    TOTAL_LIMIT.store(256 << 20, std::sync::atomic::Ordering::Relaxed);
    let (way, answer) = match done {
        Ok(out) => ("general materialize", images::serialize(out.as_ref().unwrap_or(&case.scene))),
        Err(e) => ("general materialize-error", format!("E {e}").into_bytes()),
    };
    let mut answer = answer;
    answer.extend_from_slice(format!(" cortadas {}", cut_images(&case.scene)).as_bytes());
    let seen: Vec<String> = MARKS.lock().unwrap_or_else(|e| e.into_inner()).iter().cloned().collect();
    Ok((format!("{way} {}", seen.join(" ")), volcado, answer.clone(), answer))
}

/// La escena `img` en modo exacto: la semilla 1 del volcado la distingue.
fn exact_case(seed: u64) -> Result<Answers, String> {
    let case = images::generated(seed);
    let volcado = dumped(&case.scene, &case.view, 1, 1)?;
    MARKS.lock().unwrap_or_else(|e| e.into_inner()).clear();
    let options = Options { mode: crate::render::Mode::Exact { samples: 1, seed: 1 }, ..Options::default() };
    let mut out = answer(crate::render::exact::render(&case.scene, &case.view, &options));
    out.extend_from_slice(format!(" cortadas {}", cut_images(&case.scene)).as_bytes());
    let seen: Vec<String> = MARKS.lock().unwrap_or_else(|e| e.into_inner()).iter().map(|m| format!("exacto-{m}")).collect();
    Ok((format!("general {}", seen.join(" ")), volcado, out.clone(), out))
}

fn case(fields: &[&str]) -> Result<Answers, String> {
    if fields[0] == "exa" {
        return exact_case(fields[1].parse().unwrap());
    }
    if fields[0] == "mat" {
        return materialized_case(fields[1].parse().unwrap());
    }
    let mut marks = Vec::new();
    let mut marked = |(case, seen)| {
        marks = seen;
        case
    };
    let case = match fields[0] {
        "pdf" | "memo-pdf" => gen_scene::page_case(fields[1], fields[2].parse().unwrap(), fields[3].parse().unwrap(), 1, 0)?,
        "limit" => limits::case(fields[1].parse::<u32>().unwrap() % limits::COUNT),
        "fold" => fold::case(fields[1].parse().unwrap()),
        "mesh" => marked(mesh_scenes::case(fields[1].parse().unwrap())),
        "capas" => marked(layers_scenes::case(fields[1].parse().unwrap())),
        "under" => marked(mesh_scenes::under_case(fields[1].parse().unwrap())),
        "memo" => memo_scenes::case(fields[1].parse().unwrap()),
        "wide" => gen_scene::wide(fields[1].parse().unwrap()),
        "img" => images::generated(fields[1].parse().unwrap()),
        "big" => images::big(fields[1].parse::<u64>().unwrap() % images::BIG),
        "nest" => nestgen::case(fields[1].parse().unwrap()),
        "nestx" => nestgen::special(fields[1].parse::<u32>().unwrap() % nestgen::SPECIAL),
        "figs" => shapegen::case(fields[1].parse().unwrap()),
        "figx" => shapegen::special(fields[1].parse::<u32>().unwrap() % shapegen::SPECIAL),
        "figt" => shapegen::limit(fields[1].parse().unwrap()),
        "tabla" | "tabla-cmyk" => ramp_scenes::table(fields[1].parse().unwrap(), fields[0] == "tabla-cmyk"),
        "pareja" => ramp_scenes::pair(fields[1].parse().unwrap()),
        "sub" => sub::case(fields[1].parse().unwrap()),
        "shrink" => shrink_cases::scene(fields[1].parse().unwrap()),
        _ => gen_scene::generated(fields[1].parse().unwrap()),
    };
    let (scene, view) = (&case.scene, &case.view);
    if u64::from(view.width) * u64::from(view.height) > 1 << 22 {
        return Err("vista demasiado grande".into());
    }
    // Una escena no válida se vuelca tal cual: los dos lados la rechazan.
    if fields[0] == "under" {
        // El bit alto de las muestras la distingue de los topes de `mat`.
        let volcado = dumped(scene, view, case.samples | 1 << 31, case.seed)?;
        let drawn = mesh_scenes::over(&case).transpose().map_or(b"E ninguna".to_vec(), answer);
        let way = if drawn == b"E ninguna" { "no-under" } else { "under" };
        return Ok((format!("{way} {}", marks.join(" ")), volcado, drawn, Vec::new()));
    }
    let volcado = dumped(scene, view, 1, 0)?;
    MARKS.lock().unwrap_or_else(|e| e.into_inner()).clear();
    BRANCHES.store(0, std::sync::atomic::Ordering::Relaxed);
    // En `capas` el oráculo se compara como lo demás: su núcleo es esa función.
    let way = if special_function(scene) && fields[0] != "capas" && !fields[0].starts_with("tabla") && !fields[0].starts_with("memo") { "batch" } else { route(scene, view).unwrap_or("general") };
    let full = drawn_answer(scene, super::render(scene, view, &Options::default()));
    // Las de grupos repetidos solo se comparan enteras: por el camino general algunas tardan segundos.
    if fields[0].starts_with("memo") {
        let kind = memo::recognize(scene, view).map_or("", |m| m.kind());
        return Ok((format!("{way} {kind}"), volcado, full, Vec::new()));
    }
    let drawn = general(scene, view);
    let mut seen: Vec<String> = gen_scene::features(scene).into_iter().chain(marks).collect();
    seen.extend(MARKS.lock().unwrap_or_else(|e| e.into_inner()).iter().cloned());
    let hits = BRANCHES.load(std::sync::atomic::Ordering::Relaxed);
    seen.extend((0..HIT_NAMES.len()).filter(|k| hits & (1 << k) != 0).map(|k| HIT_NAMES[k].to_string()));
    if let ("fold", Ok(image)) = (fields[0], &drawn) {
        let near = fold::close(&case, image);
        seen.push(if near { "general-cerca-del-exacto" } else { "general-lejos-del-exacto" }.into());
    }
    let general = drawn_answer(scene, drawn);
    Ok((format!("{way} {}", seen.join(" ")), volcado, full, general))
}

fn cases(args: &[String]) {
    // `FASTR_PANIC=1` deja ver el mensaje.
    if std::env::var_os("FASTR_PANIC").is_none() {
        std::panic::set_hook(Box::new(|_| {}));
    }
    let text = std::fs::read_to_string(&args[0]).unwrap();
    let mut dumps = BufWriter::new(std::fs::File::create(&args[1]).unwrap());
    let mut answers = BufWriter::new(std::fs::File::create(&args[2]).unwrap());
    for (n, line) in text.lines().enumerate() {
        let fields: Vec<&str> = line.split('\t').collect();
        let started = std::time::Instant::now();
        let (what, volcado, full, general) = match std::panic::catch_unwind(|| case(&fields)) {
            Ok(Ok(x)) => x,
            Ok(Err(why)) => (format!("skip {}", why.replace('\n', " ")), Vec::new(), Vec::new(), Vec::new()),
            Err(_) => ("skip panic".into(), Vec::new(), Vec::new(), Vec::new()),
        };
        record(&mut dumps, &volcado);
        record(&mut answers, &full);
        record(&mut answers, &general);
        dumps.flush().unwrap();
        answers.flush().unwrap();
        let (way, seen) = what.split_once(' ').unwrap_or((&what, ""));
        println!("{n} {way} {} {seen}", started.elapsed().as_millis());
    }
    let hits: Vec<String> = TURNS.iter().map(|h| h.load(std::sync::atomic::Ordering::Relaxed).to_string()).collect();
    eprintln!("CUENTAS {}", hits.join(" "));
}

pub fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args[0].as_str() {
        // Páginas de cada PDF de una lista, 0 si no abre.
        "pages" => {
            std::panic::set_hook(Box::new(|_| {}));
            for path in std::fs::read_to_string(&args[1]).unwrap().lines() {
                let count = std::panic::catch_unwind(|| {
                    let doc = crate::document::Document::open(std::path::Path::new(path)).ok()?;
                    Some(crate::pages::PageTree::open(&doc).ok()?.len())
                });
                println!("{}", count.ok().flatten().unwrap_or(0));
            }
        }
        "bench" | "dump" => {
            let (page, side) = (args[2].parse().unwrap(), args[3].parse().unwrap());
            let case = gen_scene::page_case(&args[1], page, side, 1, 0).unwrap();
            if args[0] == "dump" {
                let mut file = std::fs::File::create(&args[4]).unwrap();
                record(&mut file, &dumped(&case.scene, &case.view, 1, 0).unwrap());
                println!("{}", route(&case.scene, &case.view).unwrap());
                return;
            }
            for _ in 0..args[4].parse::<u32>().unwrap() {
                let image = if args[5] == "full" {
                    super::render(&case.scene, &case.view, &Options::default())
                } else {
                    general(&case.scene, &case.view)
                };
                std::hint::black_box(image.ok());
            }
        }
        "shrink-stream" => {
            let answer = shrink_cases::stream(&args[1], args[2].parse().unwrap(), args[3].parse().unwrap());
            std::io::stdout().write_all(&answer).unwrap();
        }
        "muestras" => muestras::run(args[1].parse().unwrap(), args[2].parse().unwrap()),
        "flujo" => flujo_cases::cases(&args[1]),
        "shrink-cut" => shrink_cases::cuts(&args[1]),
        "shrink-sort" => shrink_cases::sorts(&args[1]),
        _ => cases(&args),
    }
}
