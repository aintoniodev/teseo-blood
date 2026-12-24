//! Copias de las fuentes de la geometría exacta de Teseo con un volcado añadido al final, para que `stroke` llegue a lo
//! que allí es privado. No se toca el original.
use std::path::Path;

pub fn main(src: &str) {
    let render = format!("{src}/render/exact");
    let out = std::env::var("OUT_DIR").unwrap();
    let here = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    let read = |name: &str| {
        let path = format!("{render}/{name}");
        println!("cargo:rerun-if-changed={path}");
        std::fs::read_to_string(path).unwrap().replace("//!", "//")
    };
    let write = |name: &str, text: String| std::fs::write(Path::new(&out).join(name), text).unwrap();
    let swap = |text: String, from: &str, to: String| {
        assert!(text.contains(from), "no está `{from}`");
        text.replacen(from, &to, 1)
    };
    println!("cargo:rerun-if-changed=build.rs");

    let mut geometry = read("geometry.rs");
    for name in ["fill", "mesh", "path"] {
        geometry = swap(geometry, &format!("mod {name};"), format!("#[path = \"{render}/geometry/{name}.rs\"] mod {name};"));
    }
    for name in ["index", "stroke"] {
        geometry = swap(geometry, &format!("mod {name};"), format!("#[path = \"{out}/{name}.rs\"] mod {name};"));
    }
    geometry.push_str("\npub use stroke::dump as dump_stroke;\n");
    write("geometry.rs", geometry);

    let mut index = read("geometry/index.rs");
    index.push_str(&format!("\ninclude!(\"{here}/src/stroke_dump_index.in\");\n"));
    write("index.rs", index);

    let mut stroke = swap(read("geometry/stroke.rs"), "mod cut;", format!("#[path = \"{render}/geometry/stroke/cut.rs\"] mod cut;"));
    stroke.push_str(&format!("\ninclude!(\"{here}/src/stroke_dump.in\");\n"));
    write("stroke.rs", stroke);

    write(
        "exact_mirror.rs",
        format!(
            "#[path = \"{out}/geometry.rs\"] pub mod geometry;\n\
             #[path = \"{render}/hairline.rs\"] pub mod hairline;\n\
             #[path = \"{here}/src/stroke.rs\"] pub mod driver;\n"
        ),
    );
    println!("cargo:rerun-if-changed=src/stroke_dump.in");
    println!("cargo:rerun-if-changed=src/stroke_dump_index.in");
}
