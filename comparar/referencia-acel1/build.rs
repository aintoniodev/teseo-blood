//! `referencia-acel1` necesita llegar a lo privado de las aceleraciones: se copia `src` tal cual a `OUT_DIR`, con `lib.rs`
//! como raíz y `src/acel1.rs` colgado de `render::fast`. Nada más se toca.
use std::fs;
use std::path::Path;

const TESEO: &str = "/tmp/teseo-blood/rust-nuevo";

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

fn append(file: &Path, more: &str) {
    let mut source = fs::read_to_string(file).unwrap();
    source.push_str(more);
    fs::write(file, source).unwrap();
}

/// Cuántas veces toma Rust cada camino nuevo de `dots` y `density`: en la copia, detrás de cada ancla (que ha de estar
/// una sola vez) se pone un contador. `acel1.py` exige que ninguno se quede a cero.
const RUTAS: &[(&str, &str, &str, &str)] = &[
    // nombre, fichero bajo render/fast, ancla, condición ("" siempre)
    ("re", "dots/shapes.rs", "runs.switch(out, Kind::Box);\n        out.boxes.push([x, y, x + w, y + h]);", ""),
    ("poligono_leido", "dots/shapes.rs", "runs.switch(out, Kind::Polygon);", ""),
    ("relleno_suelto", "dots/shapes.rs", "runs: &mut Runs,\n) -> Option<usize> {\n    shape(data, pos, out, runs, spaced)", "ANTES"),
    ("polvo", "dots/fill.rs", "pub(super) fn dust(canvas: &Canvas, layer: &Layer, clip: SampleRect, c: [f64; 2]) {", ""),
    ("caja_polvo", "dots/fill.rs", "if area.x0 >= area.x1 || area.y0 >= area.y1 {\n        dust(\n            canvas,\n            layer,\n            clip,\n            [(lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5],\n        );", ""),
    ("caja_bloque", "dots/fill.rs", "if !layer.holds(area) {", ""),
    ("caja_tope_lados", "dots/fill.rs", "if !edges_fit(canvas, clip, &corners, long) {", ""),
    ("caja_tope_area", "dots/fill.rs", "if !canvas.charge_area(area) {", ""),
    ("poligono_roto", "dots/fill.rs", "if points.len() > MAX_VERTICES || broken(long, sides * area(points).abs() / long) {", ""),
    ("figura_tope_lados", "dots/fill.rs", "if !edges_fit(canvas, clip, points, long) {", ""),
    ("figura_tope_area", "dots/fill.rs", "if within.x0 < within.x1 && within.y0 < within.y1 && !canvas.charge_area(within) {", ""),
    ("astilla_polvo", "dots/fill.rs", "if !hit && keep {", ""),
    ("area_grande", "dots/paint.rs", "let samples = samples as u64;", ""),
    ("lados_cobrados", "dots/paint.rs", "let before = self.edges.fetch_add(pixels, Ordering::Relaxed);", ""),
    ("capsula_maciza", "dots/paint.rs", "y1: bottom,\n        })\n    {", ""),
    ("extremo_plano", "dots/state.rs", "let out = if self.cap == 2 { r } else { 0.0 };", "self.cap == 0"),
    ("extremo_cuadrado", "dots/state.rs", "let [ux, uy] = [(q[0] - p[0]) / length, (q[1] - p[1]) / length];", "self.cap == 2"),
    ("linea_diminuta", "dots/state.rs", "return false;\n            }\n            if self.cap == 1 {\n                capsule(canvas, &self.layer, self.clip, p, q, self.radius);", "ANTES"),
    ("caja_girada", "dots/state.rs", "let corners = [p, self.map(x1, y0), q, self.map(x0, y1)];", ""),
    ("racha_poligonos", "dots/state.rs", "let mut at = [[0.0; 2]; MAX_VERTICES];", ""),
    ("por_operadores", "dots/state.rs", "let sub = &self.path[0].points;", ""),
    ("lado_de_recorte", "dots/state.rs", "self.clip_sides.push(side);", ""),
    ("relleno_tras_trazado", "dots/state.rs", "Kind::Box | Kind::Polygon => Err(Unsupported),", "BRAZO"),
    ("recorte_pintado", "dots/mod.rs", ".map(|side| side.seen(self.canvas, &state.layers))\n            .sum();", "clipped > 0"),
    ("ensayo_renuncia", "dots/mod.rs", "parsed.figures() >= MIN_PREFIX_SEGMENTS && state_fits(canvas, page_to_pixel, &parsed)", "ENSAYO"),
    ("diminutos", "density.rs", "self.hidden = self.hidden.saturating_add(area);", ""),
    ("diminutos_tope", "density.rs", "if hidden as f64 > MAX_HIDDEN * HIDDEN_UNIT {", ""),
    ("fuera_de_alcance", "density.rs", ".all(|p| p.x.abs() <= MAX_COORDINATE && p.y.abs() <= MAX_COORDINATE)\n        .then_some(())", "LEJOS"),
    ("pincho", "density.rs", "if cross == 0.0 && (b.x - a.x) * (c.x - b.x) + (b.y - a.y) * (c.y - b.y) < 0.0 {", ""),
    ("union_empinada", "density/union.rs", "(&mut steep, Slanted::new(v, grid.height * LINES))", "EMPINADA"),
    ("union_tumbada", "density/union.rs", "let turned = [[n[1], n[0]], [n[3], n[2]], [n[5], n[4]]];", ""),
    ("union_ancha", "density/union.rs", "} else {\n                    mark(line, left as usize, (left + span) as usize);", "ANTES"),
    ("baldosas", "density/zones.rs", "let chosen: Vec<usize> = (0..count).filter(|&t| wanted[t]).collect();", "!chosen.is_empty()"),
    ("baldosas_tope_lazos", "density/zones.rs", "if entries > MAX_ENTRIES {", ""),
    ("baldosas_tope_agujas", "density/zones.rs", "(used.into_inner() <= room).then(|| {", "SOBRAN"),
];

fn instrumentar(fast: &Path) {
    for (i, &(nombre, fichero, ancla, cuando)) in RUTAS.iter().enumerate() {
        let path = fast.join(fichero);
        let source = fs::read_to_string(&path).unwrap();
        assert_eq!(source.matches(ancla).count(), 1, "el ancla de {nombre} no está una vez en {fichero}");
        let hit = format!("crate::render::fast::probe::hit({i});");
        let new = match cuando {
            "" => format!("{ancla} {hit}"),
            "ANTES" => match ancla.rsplit_once('\n') {
                Some((head, last)) => format!("{head}\n{hit}\n{last}"),
                None => format!("{hit} {ancla}"),
            },
            "BRAZO" => ancla.replace("=> Err(Unsupported),", &format!("=> {{ {hit} Err(Unsupported) }}")),
            "ENSAYO" => format!("{{ let fits = {ancla}; if !fits && parsed.figures() >= MIN_PREFIX_SEGMENTS {{ {hit} }} fits }}"),
            "SOBRAN" => format!("{{ let used = used.into_inner(); if used > room {{ {hit} }} used <= room }}.then(|| {{"),
            "LEJOS" => ancla.replace(".then_some(())", &format!(".then_some(()).or_else(|| {{ {hit} None }})")),
            "EMPINADA" => format!("{{ {hit} {ancla} }}"),
            _ => format!("{ancla} if {cuando} {{ {hit} }}"),
        };
        fs::write(&path, source.replace(ancla, &new)).unwrap();
    }
    let names: Vec<String> = RUTAS.iter().map(|r| format!("{:?}", r.0)).collect();
    fs::write(
        fast.join("probe.rs"),
        format!(
            "use std::sync::atomic::{{AtomicU64, Ordering::Relaxed}};\n\
             const NAMES: [&str; {n}] = [{list}];\n\
             static HITS: [AtomicU64; {n}] = [const {{ AtomicU64::new(0) }}; {n}];\n\
             #[inline(never)]\npub fn hit(i: usize) {{ HITS[i].fetch_add(1, Relaxed); }}\n\
             pub fn report() -> String {{ NAMES.iter().zip(&HITS).map(|(n, h)| format!(\"{{n}}={{}}\", h.load(Relaxed))).collect::<Vec<_>>().join(\" \") }}\n",
            n = RUTAS.len(),
            list = names.join(", ")
        ),
    )
    .unwrap();
}

fn main() {
    let out = std::env::var("OUT_DIR").unwrap();
    let out = Path::new(&out);
    let manifest = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    let tree = out.join("tree");
    let _ = fs::remove_dir_all(&tree);
    copy(&Path::new(TESEO).join("src"), &tree);
    copy(&Path::new(TESEO).join("assets"), &out.join("assets"));

    let library = fs::read_to_string(tree.join("lib.rs")).unwrap();
    let mut root: String = library
        .lines()
        .filter(|line| !line.starts_with("//!") && !line.starts_with("#!"))
        .map(|line| format!("{line}\n"))
        .collect();
    root.push_str("pub fn acel1_main() {\n    render::acel1_main()\n}\n");
    fs::write(tree.join("root.rs"), root).unwrap();

    let top = if tree.join("render/mod.rs").exists() { tree.join("render/mod.rs") } else { tree.join("render.rs") };
    append(&top, "pub(crate) fn acel1_main() {\n    fast::acel1_compare::main()\n}\n");
    // `Builder` lo importa `content.rs` sin publicarlo.
    let content = tree.join("content.rs");
    let source = fs::read_to_string(&content).unwrap().replace("\nuse builder::Builder;", "\npub(crate) use builder::Builder;");
    fs::write(&content, source).unwrap();

    instrumentar(&tree.join("render/fast"));
    let fast = tree.join("render/fast.rs");
    let dump = format!("{manifest}/../referencia/src/dump.rs");
    append(
        &fast,
        &format!("#[path = \"{manifest}/src/acel1.rs\"]\npub(crate) mod acel1_compare;\n#[path = \"{dump}\"]\npub(crate) mod acel1_dump;\npub(crate) mod probe;\n"),
    );

    println!("cargo:rerun-if-changed={TESEO}/src");
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rerun-if-changed={dump}");
    println!("cargo:rerun-if-changed=build.rs");
}
