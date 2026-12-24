//! `referencia-pliego` necesita llegar a lo privado del motor de Pliego: se copia `pliego/motor/src` tal cual a
//! `OUT_DIR`, con `lib.rs` como raíz y un módulo de comparación colgado de ella.
use std::fs;
use std::path::Path;

const MOTOR: &str = "/tmp/teseo-blood/rust-nuevo/pliego/motor/src";

fn main() {
    let out = std::env::var("OUT_DIR").unwrap();
    let tree = Path::new(&out).join("tree");
    let manifest = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    let _ = fs::remove_dir_all(&tree);
    fs::create_dir_all(&tree).unwrap();
    for entry in fs::read_dir(MOTOR).unwrap() {
        let entry = entry.unwrap();
        fs::copy(entry.path(), tree.join(entry.file_name())).unwrap();
    }
    let library = fs::read_to_string(tree.join("lib.rs")).unwrap();
    let mut root: String = library
        .lines()
        .filter(|line| !line.starts_with("//!") && !line.starts_with("#!"))
        .map(|line| format!("{line}\n"))
        .collect();
    root.push_str(&format!("#[path = \"{manifest}/src/compare.rs\"]\npub mod compare;\n"));
    fs::write(tree.join("root.rs"), root).unwrap();

    println!("cargo:rerun-if-changed={MOTOR}");
    println!("cargo:rerun-if-changed=src/compare.rs");
    println!("cargo:rerun-if-changed=build.rs");
}
