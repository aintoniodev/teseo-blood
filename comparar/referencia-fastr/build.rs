//! `referencia-fastr` necesita llegar a lo privado de Teseo: se copia `src` tal cual a `OUT_DIR`, con `lib.rs` como
//! raíz y `src/cases.rs` colgado de `render::fast`, que es donde se ven sus módulos hermanos.
use std::fs;
use std::path::Path;


fn copy(from: &Path, to: &Path) {
    fs::create_dir_all(to).unwrap();
    for entry in fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            if entry.file_name() != "bin" {
                copy(&entry.path(), &target);
            }
        } else {
            fs::copy(entry.path(), target).unwrap();
        }
    }
}

const MEMO_KIND: &str = r#"
impl Memo {
    pub fn kind(&self) -> &'static str {
        match &self.plan.pyramid {
            _ if self.plan.stack.is_some() => "memo-tramos",
            Some(plan) if pyramid::cacheable(plan) => "memo-piramide",
            Some(_) => "memo-puntos",
            None => "memo-nodos",
        }
    }
}
"#;
const SAMPLED: &str = r#"
impl Function {
    /// Muestreada de una entrada y ocho bits.
    pub(crate) fn sampled_for_compare(size: usize, outputs: usize, data: Vec<u8>) -> Self {
        Function::from_extended(Extended::Sampled(Sampled {
            domain: vec![(0.0, 1.0)],
            range: vec![(0.0, 1.0); outputs],
            size: vec![size],
            bits: 8,
            encode: vec![(0.0, size as f64 - 1.0)],
            decode: vec![(0.0, 1.0); outputs],
            data,
        }))
    }
}
"#;
/// Cambia trozos de un archivo de la copia; cada uno tiene que estar una sola vez.
fn patch(path: &Path, changes: &[(&str, &str)]) {
    let mut source = fs::read_to_string(path).unwrap();
    for (old, new) in changes {
        assert_eq!(source.matches(old).count(), 1, "{old}");
        source = source.replacen(old, new, 1);
    }
    fs::write(path, source).unwrap();
}

const MEASURE_SAID: &str = r#"
pub(super) fn said(boxes: &[Region], offsets: &[u32], ops: &[u32]) -> String {
    let mut h = 14695981039346656037u64;
    let mut mix = |v: u64| h = (h ^ v).wrapping_mul(1099511628211);
    for b in boxes { for v in [b.x0, b.y0, b.x1, b.y1] { mix(i64::from(v) as u64) } }
    offsets.iter().chain(ops).for_each(|&v| mix(u64::from(v)));
    format!("cajas={} entradas={} suma={h}", boxes.len(), ops.len())
}
impl Measured {
    pub(super) fn said(&self) -> String {
        format!("medida: tarde={} {}", self.late.len(), said(&self.layout.boxes, &self.layout.band_offsets, &self.layout.band_ops))
    }
}
"#;

const STREAM_SAID: &str = r#"
pub(crate) fn said_measure(scene: Scene, ops: Vec<Op>, view: &View, glyph_bbox: &GlyphBBoxes, prior: Option<PathId>) -> String {
    use crate::content::parallel::Measure;
    let layout = BandLayout { height: SIMPLE_BAND_HEIGHT, count: (view.height as usize).div_ceil(SIMPLE_BAND_HEIGHT) };
    let measurer = Measurer { view, glyph_bbox, layout };
    let measured = measurer.measure(&scene, &ops, prior);
    let mut out = measured.as_ref().map_or("medida=no".to_string(), Measured::said);
    let done = match measured {
        Some(m) => measurer.complete(m, &scene, &ops, None, None),
        None => measurer.plan_all(&scene, &ops, None, None),
    };
    for (label, done) in [("entrega", done), ("sin medir", measurer.plan_all(&scene, &ops, None, None))] {
        out += &format!(" / {label}: ");
        out += &done.map_or("no".to_string(), |k| format!("rejillas={} {}", k.strokes.iter().flatten().count(), measure::said(&k.boxes, &k.band_offsets, &k.band_ops)));
    }
    out
}
"#;

const TABLES_SAID: &str = r#"
pub(super) fn said(plan: &Plan, scene: &Scene) -> String {
    let mut out = format!("tablas alto={}", plan.band_height);
    for (n, batch) in samples(plan, scene).iter().zip(&plan.batches) {
        out += &format!(" {n}:{}", if batch.as_ref().is_some_and(BatchFunction::has_table) { "si" } else { "no" });
    }
    out
}
"#;

/// Añade `text` al final de un archivo de la copia.
fn append(path: &Path, text: &str) {
    let mut source = fs::read_to_string(path).unwrap();
    source.push_str(text);
    fs::write(path, source).unwrap();
}

fn main() {
    // Fuera del repositorio (una copia de `blood/`), `TESEO_RAIZ` dice dónde está.
    let teseo = std::env::var("TESEO_RAIZ").unwrap_or_else(|_| "/tmp/teseo-blood/rust-nuevo".into());
    let teseo = Path::new(&teseo);
    let out = std::env::var("OUT_DIR").unwrap();
    let out = Path::new(&out);
    let manifest = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    let tree = out.join("tree");
    let _ = fs::remove_dir_all(&tree);
    copy(&teseo.join("src"), &tree);
    copy(&teseo.join("assets"), &out.join("assets"));

    // Por dónde va cada página de contenido enorme.
    patch(&tree.join("render/fast.rs"), &[
        ("        && let Some(image) = dots::render(raws, view)\n    {\n", "        && let Some(image) = dots::render(raws, view)\n    {\n        compare::mark(\"ruta-puntos\");\n"),
    ]);
    patch(&tree.join("render/fast/stream.rs"), &[
        ("    Ok(render_streaming_tuned(doc, page, raws, view, tuning).0)", "    let (image, direct) = render_streaming_tuned(doc, page, raws, view, tuning);\n    crate::render::fast::compare::mark(if direct { \"ruta-directo\" } else { \"ruta-general\" });\n    Ok(image)"),
    ]);
    patch(&tree.join("render/fast/stream/tail.rs"), &[
        ("    crate::render::fast::render_over(&scene, view, base)", "    let done = crate::render::fast::render_over(&scene, view, base);\n    if done.is_some() {\n        crate::render::fast::compare::mark(\"ruta-final\");\n    }\n    done"),
    ]);

    // Cuántas veces se toma cada camino de las figuras giradas (`comparar/girado.py`).
    const HIT: &str = "crate::render::fast::compare::turn";
    let count = |file: &str, changes: &[(&str, usize, bool)]| {
        let path = tree.join(file);
        let done: Vec<(String, String)> = changes
            .iter()
            .map(|&(old, which, after)| {
                let call = format!("{HIT}({which});");
                let new = if after { format!("{old}{call}") } else { format!("{call}{old}") };
                (old.to_string(), new)
            })
            .collect();
        let done: Vec<(&str, &str)> = done.iter().map(|(a, b)| (a.as_str(), b.as_str())).collect();
        patch(&path, &done);
    };
    count("render/fast/plan.rs", &[
        ("    Some(Arc::new(RectStroke {\n        half_width,\n        corner,\n        bands,\n        compact: None,\n        frame,\n    }))", 0, false),
        ("        spill.finish_compact(rest.path_ref(), half_width, band_count, band_height, height)?;\n", 1, true),
    ]);
    count("render/fast/subpixel/framed.rs", &[
        ("worker.add_hair_quad(&quad(m4, x0, y0, x1, y1), widths);\n", 2, true),
        ("worker.add_contours(&quad(m4, x0, y0, x1, y1), inner, 1.0);\n", 3, true),
        ("let outer = cut_contour(m4, rect, r, rings.corner, rings.device_r);\n", 4, true),
        ("        if !small {\n            return false;\n        }\n", 5, true),
        ("    worker.ensure_batch_color(color);\n    let m4 = to_subpixels(r);\n    tables.label_pieces", 8, false),
        ("pub(super) fn draw_tiny_glyphs(\n    worker: &mut Worker,\n    tables: &GlyphBBoxes,\n    items: &[RunGlyph],\n    r: &Matrix,\n    color: [f32; 3],\n) {\n", 9, true),
    ]);
    count("render/fast/subpixel/framed/hairline.rs", &[
        ("            let mut lot = Lot::new(self);\n", 6, true),
        ("        } else {\n            for side in sides {\n", 7, true),
    ]);
    count("render/fast/coverage/sublines.rs", &[
        ("        let spans = edges.iter().map(|e| (e.ya, e.yb, e.dir));\n", 10, true),
        ("        let last = if open::right_open(&mut self.events, spans) {\n", 11, true),
    ]);
    count("render/fast/coverage.rs", &[
        ("            if hi < width && open::right_open(&mut self.events, spans) {\n", 12, true),
    ]);
    count("render/fast/stroke.rs", &[
        ("                return;\n            }\n            let delta = cross(u1, u2).atan2", 13, false),
    ]);
    // Lo medido de un bloque y las tablas de los sombreados, para los modos `m` y `t`.
    append(&tree.join("render/fast/stream/measure.rs"), MEASURE_SAID);
    append(&tree.join("render/fast/stream.rs"), STREAM_SAID);
    append(&tree.join("render/fast/tables.rs"), TABLES_SAID);
    patch(&tree.join("function/batch/mod.rs"), &[("    #[cfg(test)]\n    pub(crate) fn has_table", "    pub(crate) fn has_table")]);
    patch(&tree.join("function/rounds.rs"), &[("    #[cfg(test)]\n    pub(crate) fn has_table", "    pub(crate) fn has_table")]);
    patch(&tree.join("function/straight.rs"), &[("    #[cfg(test)]\n    pub(crate) fn has_table", "    pub(crate) fn has_table")]);

    let library = fs::read_to_string(tree.join("lib.rs")).unwrap();
    let mut root: String = library
        .lines()
        .filter(|line| !line.starts_with("//!") && !line.starts_with("#!"))
        .map(|line| format!("{line}\n"))
        .collect();
    root.push_str("pub fn fastr_main() {\n    render::fast::compare::main()\n}\n");
    fs::write(tree.join("root.rs"), root).unwrap();

    // El cortador de bloques, sin sus comentarios de módulo, para `shrink_cases.rs`.
    let cut = fs::read_to_string(tree.join("content/parallel/cut.rs")).unwrap();
    let cut: String = cut.lines().filter(|line| !line.starts_with("//!")).map(|line| format!("{line}\n")).collect();
    fs::write(tree.join("shrink_cut.rs"), cut).unwrap();

    // El módulo privado `render::fast` gana un hijo, que ve a sus hermanos.
    let fast = tree.join("render/fast.rs");
    let mut source = fs::read_to_string(&fast).unwrap();
    source.push_str(&format!("#[path = \"{manifest}/src/cases.rs\"]\npub(crate) mod compare;\n"));
    fs::write(fast, source).unwrap();

    // Qué ramas nuevas de las celdas con figuras alcanza cada caso.
    let hit = |k: usize| format!("crate::render::fast::compare::branch({k});");
    let nest = |name: &str| tree.join("render/fast/nest").join(name);
    let before = |file: &str, k: usize, old: &str| patch(&nest(file), &[(old, &format!("{} {old}", hit(k)))]);
    let after = |file: &str, k: usize, old: &str| patch(&nest(file), &[(old, &format!("{old} {}", hit(k)))]);
    before("shapes.rs", 0, "let layout = layout(bbox, &layers, &mut self.work).map(Rc::new);");
    patch(&nest("shapes.rs"), &[("Some(layout) => layout.clone(),", &format!("Some(layout) => {{ {} layout.clone() }}", hit(1)))]);
    // La salida de `grid` sin presupuesto solo se toma si queda justo a cero: cuenta la de `model.rs`.
    patch(&nest("model.rs"), &[(
        "if !contours.is_empty() && self.layouts.exhausted() {",
        &format!("if !contours.is_empty() && self.layouts.exhausted() {{ {}", hit(2)),
    )]);
    before("shapes.rs", 3, "let bend = |a: Point");
    after("shapes.rs", 4, "if !steps.is_finite() || steps > MAX_EXCESS * MAX_STEPS {");
    patch(&nest("model.rs"), &[(
        "(!(self.figures && heavy)).then_some(())",
        &format!("if self.figures && heavy {{ {} }} (!(self.figures && heavy)).then_some(())", hit(5)),
    )]);
    after("shapes.rs", 6, "            if out.len() > 4 * MAX_EDGES {");
    after("shapes.rs", 6, "    merge(&mut out, eps);\n    if out.len() > 4 * MAX_EDGES {");
    patch(&nest("shapes.rs"), &[("*left = rest.unwrap_or(0);", &format!("*left = rest.unwrap_or(0); if rest.is_none() {{ {} }}", hit(7)))]);
    after("shapes.rs", 8, "slanted = [true; SPLIT];");
    after("shapes.rs", 9, "if out.trapezoids.len() > MAX_TRAPEZOIDS {");
    patch(&nest("shapes.rs"), &[("*room = room.checked_sub(1)?;", &format!("if *room == 0 {{ {} }} *room = room.checked_sub(1)?;", hit(10)))]);
    after("shapes.rs", 11, "out.ranges.push((from, out.trapezoids.len() as u32));");
    after("area.rs", 12, "let shapes = cell.shapes(index);");
    after("area.rs", 13, "if !self.spend(1 + (shapes.len() / 4) as u32) {");
    after("raster.rs", 14, "let whole = Polygon::rectangle(rect);");
    after("raster.rs", 15, "if work == 0 {");
    before("eval.rs", 16, "out.fill_row(y, (x, end), to_bytes(cell.mean.map(f64::from)));\n                x = end;");
    before("eval.rs", 17, "cell.slot_over((ix0, ix1)");
    patch(&nest("eval.rs"), &[(
        "crate::render::fast::compare::branch(17); cell.slot_over((ix0, ix1), (iy0, iy1), [min.0, min.1, max.0, max.1], work)?",
        "{ let over = cell.slot_over((ix0, ix1), (iy0, iy1), [min.0, min.1, max.0, max.1], work)?; if matches!(cell.slots[iy0 * nx + ix0], Slot::Mixed(_)) { crate::render::fast::compare::branch(17); } over }",
    )]);
    after("eval.rs", 18, "let limit = FIGURE_WORK.min(*left);");
    patch(&nest("eval.rs"), &[("*left -= limit - work;", &format!("*left -= limit - work; if work == 0 {{ {} }}", hit(19)))]);
    patch(&nest("scales.rs"), &[("*seen = Some(scale);", &format!("if seen.is_some() {{ {} }} *seen = Some(scale);", hit(20)))]);

    // `materialize_within` queda a la vista, y el tope de todas las imágenes juntas lo pone el caso.
    let stream = tree.join("render/fast/stream_image.rs");
    let mut source = fs::read_to_string(&stream).unwrap();
    for (old, new) in [
        ("fn materialize_within(", "pub(crate) fn materialize_within("),
        ("over_budget::crowded(scene, view, FAST_TOTAL_LIMIT)?", "over_budget::crowded(scene, view, crate::render::fast::compare::total_limit())?"),
    ] {
        assert!(source.contains(old), "{old}");
        source = source.replace(old, new);
    }
    fs::write(&stream, source).unwrap();
    // El muestreo de imágenes cuenta sus caminos (`muestras.rs`).
    let tally = |which: u32| format!("crate::render::fast::compare::muestras::tally({which}); ");
    patch(&tree.join("render/fast/image.rs"), &[
        ("let (mut total, mut sums) = footprint.sum(bytes, straight);", &format!("if straight {{ {} }} let (mut total, mut sums) = footprint.sum(bytes, straight);", tally(0))),
        ("(total, sums) = footprint.sum(bytes, false);", &format!("{}(total, sums) = footprint.sum(bytes, false);", tally(1))),
    ]);
    patch(&tree.join("render/fast/image_masked.rs"), &[
        ("let mut sum = accumulate(print, bytes, size, mask, straight);", &format!("if straight {{ {} }} let mut sum = accumulate(print, bytes, size, mask, straight);", tally(2))),
        ("sum = accumulate(print, bytes, size, mask, false);", &format!("{}sum = accumulate(print, bytes, size, mask, false);", tally(3))),
        ("let mask = levels::level(", &format!("{}let mask = levels::level(", tally(4))),
        ("return sample_points(inv", &format!("{}return sample_points(inv", tally(5))),
    ]);
    // Las cortadas: por dónde se rescatan.
    patch(&stream, &[
        ("    let Some(bytes) = salvaged else {\n", "    let Some(bytes) = salvaged else {\n        crate::render::fast::compare::mark(\"cortada-reducida-gris\");\n"),
        ("    feed_salvaged(&reducer, &bytes, expected_bytes);\n", "    crate::render::fast::compare::mark(\"cortada-reducida\");\n    feed_salvaged(&reducer, &bytes, expected_bytes);\n"),
        ("    Ok(salvaged.map(|mut bytes| {\n", "    crate::render::fast::compare::mark(if salvaged.is_some() { \"cortada-memoria\" } else { \"cortada-memoria-gris\" });\n    Ok(salvaged.map(|mut bytes| {\n"),
        ("over_budget::load(image, plan.shrink(index)).ok()", "over_budget::load(image, plan.shrink(index)).inspect_err(|_| crate::render::fast::compare::mark(\"cortada-sin-sitio\")).ok()"),
    ]);
    // `layers` apunta qué rama toma cada caso.
    patch(&tree.join("render/fast/layers.rs"), &[
        ("return form::render(scene, &inner, ops);", "mark(\"form\"); return form::render(scene, &inner, ops);"),
        ("|| root.ops.len() < 2\n    {\n", "|| root.ops.len() < 2\n    {\n        mark(\"puerta\");\n"),
        ("                return Ok(Some(image));\n            }\n", "                mark(&format!(\"partido-{under}-{over}\"));\n                return Ok(Some(image));\n            }\n"),
        ("return Ok(Some(Core::Density(density)));", "mark(\"nucleo-density\"); return Ok(Some(Core::Density(density)));"),
        ("return Ok(Some(Core::Oracle(params)));", "mark(\"nucleo-oracle\"); return Ok(Some(Core::Oracle(params)));"),
        ("return Ok(Some(Core::Shrink(shrink)));", "mark(\"nucleo-shrink\"); return Ok(Some(Core::Shrink(shrink)));"),
        ("return Ok(Some(Core::Hatch(hatch)));", "mark(\"nucleo-hatch\"); return Ok(Some(Core::Hatch(hatch)));"),
        ("return Ok(Some(Core::Mesh(mesh)));", "mark(\"nucleo-mesh\"); return Ok(Some(Core::Mesh(mesh)));"),
        ("Some(found) => (found, Some(rect)),", "Some(found) => { mark(\"recorte-comun\"); (found, Some(rect)) }"),
        ("let Some(below) = draw_below(scene, view, under)? else {\n", "let Some(below) = draw_below(scene, view, under)? else {\n        mark(\"bajo-no-se-copia\");\n"),
        ("    // Lo de debajo, descrito por las operaciones", "    mark(match &below { None => \"papel-nada\", Some(i) if uniform_color(&i.rgb).is_some() => \"papel-liso\", Some(_) => \"papel-dibujo\" });\n    // Lo de debajo, descrito por las operaciones"),
        ("mesh.render(scene, view, under)?", "{ mark(match &under { mesh::Under::Clear => \"malla-clear\", mesh::Under::Solid(..) => \"malla-solid\", mesh::Under::Tone(..) => \"malla-tone\", mesh::Under::Over(..) => \"malla-over\" }); mesh.render(scene, view, under)? }"),
        ("let Some(mut image) = found.render(scene, view, below.as_ref(), flat, tone)? else {\n", "let Some(mut image) = found.render(scene, view, below.as_ref(), flat, tone)? else {\n        mark(\"nucleo-no-compone\");\n"),
        ("    if let Some(rects) = rects {\n", "    if let Some(rects) = rects {\n        mark(\"compone-rectangulos\");\n"),
        ("let Some(piece) = piece_scene(scene, ops, view.page_to_pixel) else {\n", "mark(\"compone-pieza\");\n    let Some(piece) = piece_scene(scene, ops, view.page_to_pixel) else {\n        mark(\"compone-no-se-copia\");\n"),
        ("let new = self.rect_clip(rect);", "mark(\"recorte-profundo\"); let new = self.rect_clip(rect);"),
        ("            Op::Glyphs { run, state } => {\n                self.bounded = false;\n", "            Op::Glyphs { run, state } => {\n                mark(\"glifos-copiados\");\n                self.bounded = false;\n"),
        ("let Some(area) = area else {\n", "let Some(area) = area else {\n        mark(\"pieza-sin-area\");\n"),
        ("use std::collections::HashMap;", "use std::collections::HashMap;\nuse crate::render::fast::compare::mark;"),
    ]);
    patch(&tree.join("render/fast/layers/form.rs"), &[
        ("return Ok(Some(found.render()));", "crate::render::fast::compare::mark(\"form-trama-sola\"); return Ok(Some(found.render()));"),
        ("    peel(scene, view, ops)\n}", "    crate::render::fast::compare::mark(\"form-partida\");\n    peel(scene, view, ops)\n}"),
    ]);
    // Constructores de funciones que Teseo solo enseña a sus pruebas, y qué hace la tabla de color con cada píxel.
    let extended = tree.join("function/extended.rs");
    patch(&extended, &[("#[cfg(test)]\nimpl Function {\n", "impl Function {\n")]);
    let mut source = fs::read_to_string(&extended).unwrap();
    source.push_str(SAMPLED);
    fs::write(&extended, source).unwrap();
    patch(&tree.join("shading/ramp.rs"), &[
        ("        let cuts = function.cuts(low, high, FINE_STEPS)?;", "        let cuts = function.cuts(low, high, FINE_STEPS);\n        mark(if cuts.is_some() { \"tabla\" } else { \"tabla-demasiados-cortes\" });\n        let cuts = cuts?;"),
        ("            ramp = at(FINE_STEPS);", "            mark(\"tabla-de-8192\");\n            ramp = at(FINE_STEPS);"),
        ("resolved).then(|| {", "resolved).then(|| {\n            mark(\"tabla-opaca-afinada\");"),
        ("        let resolved = step", "        mark(\"tabla-opaca-corta\");\n        let resolved = step"),
        ("        ramp.average(t)", "        let one = ramp.average(t);\n        mark(if one.is_some() { \"pixel-de-un-color\" } else { \"pixel-con-muestras\" });\n        one"),
        ("        if rest.is_empty() {", "        mark(if rest.is_empty() { \"muestras-de-la-tabla\" } else { \"muestras-evaluadas\" });\n        if rest.is_empty() {"),
        ("use super::{Shading, ShadingKind};", "use super::{Shading, ShadingKind};\nuse crate::render::fast::compare::mark;"),
    ]);
    // Las páginas knockout por bandas y las que acaban en el exacto.
    patch(&tree.join("render/fast/knockout.rs"), &[
        ("        match render_pairs(scene, view) {", "        super::compare::mark(\"parejas-por-bandas\");\n        match render_pairs(scene, view) {"),
        ("            Err(Error::Unsupported(why)) if why == \"grupo knockout\" => {}", "            Err(Error::Unsupported(why)) if why == \"grupo knockout\" => super::compare::mark(\"parejas-devueltas-al-exacto\"),"),
        ("    let options = Options {", "    super::compare::mark(\"knockout-exacto\");\n    let options = Options {"),
    ]);
    // Las escenas de mallas montan almacenes compactos, y `shading` solo enseña su constructor a sus pruebas.
    let shading = tree.join("shading.rs");
    let mut source = fs::read_to_string(&shading).unwrap();
    source.push_str("pub(crate) use compact::CompactBuilder as SceneCompactBuilder;\n");
    fs::write(shading, source).unwrap();
    // Qué parte del camino memorizado dibuja la página: su plan solo se ve desde dentro.
    let memo = tree.join("render/fast/memo/mod.rs");
    let mut source = fs::read_to_string(&memo).unwrap();
    source.push_str(MEMO_KIND);
    fs::write(memo, source).unwrap();

    println!("cargo:rerun-if-changed={}/src", teseo.display());
    println!("cargo:rerun-if-env-changed=TESEO_RAIZ");
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rerun-if-changed=build.rs");
}
