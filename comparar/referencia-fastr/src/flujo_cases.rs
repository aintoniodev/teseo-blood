//! `referencia-fastr flujo CASOS`: lo mismo que `comparar flujo CASOS`, con Teseo. En el modo `g` va por el lector general;
//! con `d`, prueba antes el directo.
use super::super::stream::{render_streaming_tuned, StreamTuning};
use crate::document::Document;
use crate::error::Error;
use crate::image::Image;
use crate::pages::PageTree;
use crate::view::View;
use std::io::Write;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::Path;

/// La imagen y por dónde ha ido: en el modo `p`, el nombre de la ruta; en los otros, si la respuesta es del directo, si pintó
/// un final y cuántos bloques repitió (con el general, no se dice).
fn draw(f: &[&str]) -> Result<(Option<Image>, String), Error> {
    super::MARKS.lock().unwrap_or_else(|e| e.into_inner()).clear();
    let num = |i: usize| f[i].parse::<usize>().unwrap();
    let doc = Document::open(Path::new(f[0]))?;
    let tree = PageTree::open(&doc)?;
    let page = tree.page(&doc, num(1) as u32)?;
    let view = View::new(&page, num(2) as u32);
    if f[3] == "p" {
        let image = crate::content::render_page_streaming(&doc, &page, &view)?;
        let way = if image.is_none() { "entera".into() } else { ways().unwrap_or_else(|| "recortes".into()) };
        return Ok((image, way));
    }
    if f[3] == "m" || f[3] == "t" {
        let scene = crate::content::build_scene(&doc, &page)?;
        let said = if f[3] == "m" { measure(scene, &view, num(5))? } else { super::super::tables::said(&super::super::plan::prepare(&scene, &view, super::super::plan::BAND_HEIGHT)?, &scene) };
        return Ok((None, said));
    }
    let mut raws: Vec<&[u8]> = Vec::new();
    for reference in &page.contents {
        let found = doc.resolve(*reference)?;
        let Some(stream) = found.as_stream() else { return Ok((None, "sin flujos".into())) };
        raws.push(doc.raw_stream(stream)?);
    }
    let tuning = StreamTuning { threads: num(4).max(1), direct: f[3] == "d", min_ops: num(5), early_min_ops: num(6), block: num(10), tail_after: num(11) };
    let (image, direct) = render_streaming_tuned(&doc, &page, &raws, &view, tuning);
    let redone = crate::content::last_stream_phases().redone;
    let way = if direct { format!("directo final={} repetidos={redone}", u8::from(ways().is_some_and(|w| w.contains("final")))) } else { "general".into() };
    Ok((image, way))
}

/// Todo el contenido medido como un bloque y completado como en la entrega.
fn measure(mut scene: crate::scene::Scene, view: &View, prior: usize) -> Result<String, Error> {
    let glyph_bbox = super::super::glyphs::GlyphBBoxes::all_winansi(true)?;
    let ops = std::mem::take(&mut scene.nodes[0].ops);
    let open = prior.checked_sub(1).and_then(|i| ops.get(i)).and_then(|op| match *op {
        crate::scene::Op::Fill { path, .. } | crate::scene::Op::Stroke { path, .. } => Some(path),
        _ => None,
    });
    Ok(super::super::stream::said_measure(scene, ops, view, &glyph_bbox, open))
}

/// Lo que apuntan `fast.rs`, `stream.rs` y `tail.rs` (ver `build.rs`).
fn ways() -> Option<String> {
    let seen: Vec<String> = super::MARKS.lock().unwrap_or_else(|e| e.into_inner()).iter().filter_map(|m| m.strip_prefix("ruta-").map(String::from)).collect();
    (!seen.is_empty()).then(|| seen.join(" "))
}

pub fn cases(path: &str) {
    let text = std::fs::read_to_string(path).unwrap();
    for (k, line) in text.lines().enumerate() {
        let f: Vec<&str> = line.split('\t').collect();
        let answer = catch_unwind(AssertUnwindSafe(|| draw(&f)));
        let mut out = std::io::stdout().lock();
        writeln!(out, "# {k}").unwrap();
        match answer {
            Ok(Ok((Some(image), way))) => {
                writeln!(out, "I {} {} {} {way}", image.width, image.height, image.rgb.len()).unwrap();
                out.write_all(&image.rgb).unwrap();
                writeln!(out).unwrap();
            }
            Ok(Ok((None, way))) => writeln!(out, "N {way}").unwrap(),
            Ok(Err(e)) => writeln!(out, "E {e}").unwrap(),
            Err(_) => writeln!(out, "PANIC").unwrap(),
        }
        out.flush().unwrap();
    }
    let hits: Vec<String> = super::TURNS.iter().map(|h| h.load(std::sync::atomic::Ordering::Relaxed).to_string()).collect();
    eprintln!("CUENTAS {}", hits.join(" "));
}
